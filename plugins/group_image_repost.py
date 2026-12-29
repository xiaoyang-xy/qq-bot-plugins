"""群图转发：列出最近群友发过的图片消息，按 #消息号原样再发一次"""

import json
import os
import re
import time

DEFAULT_MAX_LOOKBACK = 60
DEFAULT_MAX_ITEMS = 12
DEFAULT_MAX_AGE_MIN = 60

DATA_DIR_ENV = "QQ_GROUP_IMAGE_MSG_DIR"


def _msg_root():
    return os.environ.get(DATA_DIR_ENV) or os.path.join(os.getcwd(), "qq-group-images")


def _settings():
    p = os.path.join(_msg_root(), "settings.json")
    raw = {}
    try:
        if os.path.isfile(p):
            raw = json.load(open(p, "r", encoding="utf-8"))
    except Exception:
        pass
    num = lambda v, d, lo, hi: max(lo, min(hi, int(v))) if str(v).lstrip("-").isdigit() else d
    return {
        "enabled": raw.get("enabled", True) is not False,
        "maxLookback": num(raw.get("maxLookback"), DEFAULT_MAX_LOOKBACK, 10, 300),
        "maxItems": num(raw.get("maxItems"), DEFAULT_MAX_ITEMS, 1, 40),
        "includeSelf": raw.get("includeSelf", False) is True,
        "maxAgeMin": num(raw.get("maxAgeMin"), DEFAULT_MAX_AGE_MIN, 0, 1440),
        "defaultReply": raw.get("defaultReply", False) is True,
    }


def _load_messages(group_id):
    root = _msg_root()
    files = []
    try:
        for fn in os.listdir(root):
            if fn.startswith("group_" + str(group_id) + "_") and fn.endswith(".json"):
                files.append(os.path.join(root, fn))
    except Exception:
        pass
    out = []
    for f in sorted(files, reverse=True)[:5]:
        try:
            d = json.load(open(f, "r", encoding="utf-8-sig"))
            msgs = d.get("messages") if isinstance(d, dict) else d
            if isinstance(msgs, list):
                out.extend(m for m in msgs if isinstance(m, dict))
        except Exception:
            continue
    return out[-300:]


def _image_url(m):
    for key in ("imageUrl", "image", "url", "picUrl", "file"):
        v = m.get(key)
        if isinstance(v, str) and v.startswith(("http://", "https://")):
            return v
    med = m.get("media") or m.get("images")
    if isinstance(med, list) and med:
        first = med[0]
        if isinstance(first, str) and first.startswith(("http://", "https://")):
            return first
        if isinstance(first, dict):
            for key in ("url", "imageUrl", "file"):
                v = first.get(key)
                if isinstance(v, str) and v.startswith(("http://", "https://")):
                    return v
    return ""


def list_group_images(group_id, max_n=None, offset=0):
    s = _settings()
    if not s["enabled"]:
        return [], "群图转发已关闭"
    msgs = _load_messages(group_id)[-s["maxLookback"]:]
    cutoff = time.time() - s["maxAgeMin"] * 60 if s["maxAgeMin"] > 0 else 0
    items = []
    for m in msgs:
        u = _image_url(m)
        if not u:
            continue
        if m.get("self") and not s["includeSelf"]:
            continue
        if float(m.get("ts") or 0) < cutoff:
            continue
        items.append({
            "messageId": m.get("messageId") or m.get("id") or "",
            "sender": str(m.get("senderName") or m.get("sender") or "群友"),
            "url": u,
            "ts": float(m.get("ts") or 0),
        })
    limit = max(1, min(40, int(max_n or s["maxItems"])))
    start = max(0, int(offset or 0))
    return items[start:start + limit], ""


def find_by_mid(group_id, mid):
    items, _ = list_group_images(group_id, max_n=300)
    target = str(mid).lstrip("#")
    for it in items:
        if str(it["messageId"]) == target:
            return it
    return None


async def _list(ctx):
    args = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in args[1:]) if isinstance(args, (list, tuple)) else str(args)
    items, err = list_group_images(ctx.group_id)
    if err:
        return await ctx.reply(err)
    if not items:
        return await ctx.reply("最近没有可转发的群友图片（仅列出 %d 分钟内的新鲜图）。" % _settings()["maxAgeMin"])
    lines = ["【最近群图】发 /转图 消息号 即可原样转发（隐私图请先征得本人同意）："]
    for it in items:
        lines.append("#%s %s：[图片]" % (it["messageId"], it["sender"]))
    return await ctx.reply("\n".join(lines))


async def _repost(ctx):
    args = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else str(args).strip()
    mid = tail.split()[0] if tail else ""
    if not mid:
        return await ctx.reply("请给出要转发的 #消息号，例如 /转图 318；先用 /群图 查看可转发的图片。")
    it = find_by_mid(ctx.group_id, mid)
    if not it:
        return await ctx.reply("找不到 #%s 这张可转发的图片（可能已超过 %d 分钟或不是图片消息）。" % (
            mid, _settings()["maxAgeMin"]))
    # 通过宿主 API 发出原图（若宿主支持 send_image / sendMedia）
    sender = getattr(ctx, "sender_obj", None) or getattr(ctx, "bot", None)
    sent = False
    for fn_name in ("send_image", "sendMedia", "post_group_message"):
        fn = getattr(sender, fn_name, None)
        if not callable(fn):
            continue
        try:
            import asyncio
            payload = [ctx.group_id, it["url"]] if fn_name != "post_group_message" else [ctx.group_id, 2, it["url"]]
            r = fn(*payload)
            if asyncio.iscoroutine(r):
                await r
            sent = True
            break
        except Exception:
            continue
    if sent:
        return await ctx.reply("已转发 #%s（%s）的图。" % (mid, it["sender"]))
    return await ctx.reply("已找到 #%s 的图片地址，但当前宿主未提供图片转发接口：%s" % (mid, it["url"]))


COMMANDS = {
    "/群图": _list,
    "/转图": _repost,
}
