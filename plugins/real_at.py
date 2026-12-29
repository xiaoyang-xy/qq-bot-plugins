"""真 @ 提醒：把群名片/昵称解析成真实 QQ 号并发送带 at 段的消息"""

import json
import os
import re
import time

CACHE_TTL_SEC = 120
MAX_CANDIDATES = 10


def _root():
    return os.environ.get("QQ_REAL_AT_DIR") or os.path.join(os.getcwd(), "qq-real-at")


def _members_file(group_id):
    return os.path.join(_root(), "members_" + re.sub(r"[^A-Za-z0-9_-]", "_", str(group_id)) + ".json")


def _load_members(group_id):
    try:
        d = json.load(open(_members_file(group_id), "r", encoding="utf-8-sig"))
        ms = d.get("members") if isinstance(d, dict) else d
        return [m for m in ms if isinstance(m, dict)] if isinstance(ms, list) else []
    except Exception:
        return []


def find_members(group_id, keyword=""):
    ms = _load_members(group_id)
    kw = str(keyword or "").strip()
    if not kw:
        return ms
    low = kw.lower()
    return [m for m in ms if low in str(m.get("name") or m.get("card") or "").lower()
            or low in str(m.get("uid") or m.get("openid") or "")]


def resolve(group_id, target):
    """返回 (ok, uid_or_candidates, note)"""
    t = str(target or "").strip().lstrip("@")
    if not t:
        return False, [], "请给出要 @ 的人（群名片、昵称或 QQ 号）"
    ms = _load_members(group_id)
    exact = [m for m in ms if str(m.get("uid") or m.get("openid") or "") == t]
    if exact:
        return True, str(exact[0].get("uid") or exact[0].get("openid")), ""
    matches = []
    for m in ms:
        nm = str(m.get("card") or m.get("name") or "").strip()
        if nm == t:
            matches.append(m)
    if not matches:
        for m in ms:
            nm = str(m.get("card") or m.get("name") or "").strip()
            if t and t in nm:
                matches.append(m)
    if len(matches) == 1:
        return True, str(matches[0].get("uid") or matches[0].get("openid") or ""), ""
    if len(matches) > 1:
        cands = [str(m.get("uid") or m.get("openid") or "") + " " + str(m.get("card") or m.get("name") or "")
                 for m in matches[:MAX_CANDIDATES]]
        return False, cands, "匹配到 %d 个人，请用 QQ 号重试：" % len(matches)
    return False, [], "没在群成员里找到「%s」。可先用 /群成员 关键词 查看真实 QQ 号，别凭记忆编。" % t


async def _send_at(ctx):
    args = getattr(ctx, "args", None) or []
    raw = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else str(args).strip()
    parts = raw.split(maxsplit=1)
    if not parts:
        return await ctx.reply("用法：/at 群名片或QQ号 要说的话")
    target, msg = parts[0], (parts[1] if len(parts) > 1 else "")
    ok, val, note = resolve(ctx.group_id, target)
    if not ok:
        return await ctx.reply(note + ("\n" + "、".join(val) if isinstance(val, list) and val else ""))
    content = "<@%s> %s" % (val, msg) if msg else "<@%s>" % val
    sender = getattr(ctx, "sender_obj", None) or getattr(ctx, "bot", None)
    sent = False
    for fn_name in ("sendSegments", "send_at", "post_group_message"):
        fn = getattr(sender, fn_name, None)
        if not callable(fn):
            continue
        try:
            import asyncio
            if fn_name == "post_group_message":
                r = fn(group_openid=ctx.group_id, msg_type=0, content=content)
            else:
                r = fn(ctx.group_id, content)
            if asyncio.iscoroutine(r):
                await r
            sent = True
            break
        except Exception:
            continue
    if sent:
        return await ctx.reply("已 @ %s" % target)
    return await ctx.reply("已解析到真实 QQ 号 %s，但当前宿主未提供 at 发送接口。" % val)


async def _members(ctx):
    args = getattr(ctx, "args", None) or []
    kw = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else str(args).strip()
    found = find_members(ctx.group_id, kw)[:MAX_CANDIDATES]
    if not found:
        return await ctx.reply("没找到匹配的群成员（可留空查看前 %d 位）。" % MAX_CANDIDATES)
    lines = ["【群成员】"]
    for m in found:
        lines.append("%s  (%s)" % (m.get("card") or m.get("name") or "?", m.get("uid") or m.get("openid") or "?"))
    return await ctx.reply("\n".join(lines))


COMMANDS = {
    "/at": _send_at,
    "/群成员": _members,
}
