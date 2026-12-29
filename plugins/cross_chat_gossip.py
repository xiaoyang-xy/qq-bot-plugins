"""跨会话聊资：只读最近其他会话的公开闲话作谈资，自动过滤私事，不落盘"""

import json
import os
import re
import time

PLUGIN_KIND = "runtime"
KIND = "runtime"

HEADING = "【别的窗口】"
PRIVATE_RE = re.compile(
    r"(密码|验证码|身份证|银行卡|卡号|转账|付款|收款|借钱|还钱|欠款|工资|薪水|奖金|发红包|"
    r"手机号|电话号|住址|地址|门牌|快递单|医院|挂号|病历|手术|体检报告|怀孕|例假|分手|"
    r"离婚|吵架|闹翻|抑郁|自杀|遗书|裸照|开房|出轨|偷情|举报|投诉|网贷|贷款|征信|欠债|赌博|"
    r"[0-9]{6,})"
)
MEDIA_ONLY = re.compile(r"^\[(图片|表情|贴图|语音|视频|文件|链接|音乐|小程序|合并转发|引用|撤回|QQ红包|戳一戳)\]\s*$")
EXTRA_BLOCK_RE = re.compile(r"[\n,，;；、]+")

CACHE_TTL_SEC = 60
_cache = {"at": 0, "rows": []}


def _data_dir():
    return os.environ.get("QQ_CROSS_CHAT_MSG_DIR") or os.path.join(os.getcwd(), "qq-cross-chat")


def _settings():
    raw = {}
    p = os.path.join(_data_dir(), "settings.json")
    try:
        if os.path.isfile(p):
            raw = json.load(open(p, "r", encoding="utf-8"))
    except Exception:
        pass
    num = lambda v, d, lo, hi: max(lo, min(hi, int(v))) if str(v).lstrip("-").isdigit() else d
    return {
        "enabled": raw.get("enabled", True) is not False,
        "autoInject": raw.get("autoInject", True) is not False,
        "windowMinutes": num(raw.get("windowMinutes"), 60, 1, 1440),
        "maxChats": num(raw.get("maxChats"), 2, 1, 6),
        "maxChars": num(raw.get("maxChars"), 220, 60, 800),
        "perChatMessages": num(raw.get("perChatMessages"), 4, 1, 10),
        "includeGroups": raw.get("includeGroups", True) is not False,
        "includePrivate": raw.get("includePrivate", False) is True,
        "blockWords": str(raw.get("blockWords") or ""),
    }


def _extra_words(text):
    return [x.strip() for x in EXTRA_BLOCK_RE.split(str(text or "")) if len(x.strip()) >= 1][:60]


def _usable(m, blocked):
    t = str(m.get("text") or "").strip()
    if not t or MEDIA_ONLY.match(t) or PRIVATE_RE.search(t):
        return False
    return not any(w in t for w in blocked)


def _clip(s, n):
    s = str(s or "").strip()
    return s if len(s) <= n else s[:n] + "…"


def _load_rows(settings, current_key):
    now = time.time()
    if now - _cache["at"] < CACHE_TTL_SEC:
        return _cache["rows"]
    cutoff = now - settings["windowMinutes"] * 60
    root = _data_dir()
    rows = []
    try:
        names = os.listdir(root)
    except Exception:
        names = []
    for fn in names:
        if not fn.endswith(".json") or fn in ("settings.json", "index.txt"):
            continue
        stem = fn[:-5]
        if "_" in stem:
            kind, sep, ident = stem.partition("_")
            chat_key = kind + ":" + ident
        else:
            chat_key = stem
        kind, sep, _ = chat_key.partition(":")
        if not sep:
            continue
        if kind == "private" and not settings["includePrivate"]:
            continue
        if kind != "group" and kind != "private":
            continue
        if chat_key == current_key:
            continue
        try:
            data = json.load(open(os.path.join(root, fn), "r", encoding="utf-8-sig"))
        except Exception:
            continue
        msgs = data.get("messages") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        if not isinstance(msgs, list):
            continue
        recent = [m for m in msgs if isinstance(m, dict) and float(m.get("ts") or 0) >= cutoff]
        if len(recent) < 3:
            continue
        rows.append({"chatKey": chat_key, "messages": msgs, "recent": recent,
                     "lastAt": max(float(m.get("ts") or 0) for m in recent)})
    rows.sort(key=lambda r: r["lastAt"], reverse=True)
    out = rows[:settings["maxChats"]]
    _cache["at"] = now
    _cache["rows"] = out
    return out


def build_fragment(settings=None, current_key=""):
    s = settings or _settings()
    if not s["enabled"]:
        return ""
    blocked = _extra_words(s["blockWords"])
    parts = []
    for row in _load_rows(s, current_key):
        usable = [m for m in row["recent"] if not m.get("self") and _usable(m, blocked)]
        if len(usable) < 2:
            continue
        last = usable[-s["perChatMessages"]:]
        names = list(dict.fromkeys(str(m.get("senderName") or "").strip() for m in last))[:2]
        talk = [_clip(str(m.get("text") or ""), 46) for m in last if str(m.get("text") or "").strip()]
        if not talk:
            continue
        label = row["chatKey"].replace(":", "·", 1)
        who = ("、".join(names) + "在聊") if names else "有人在聊"
        line = "·%s：%s「%s」" % (label, who, talk[-1])
        if len(talk) > 1:
            line += "，之前提到「%s」" % talk[-2]
        parts.append(_clip(line, 110))
    if not parts:
        return ""
    body = _clip("\n".join(parts), s["maxChars"])
    return HEADING + "你不在的时候，别的会话里刚有人聊（当路过的闲话，能接就接一句，别说“系统记录”这种话；私事一个字都别提）：\n" + body


async def on_load(bot, config=None):
    s = _settings()
    print("[cross_chat_gossip] 跨会话聊资已就绪（自动注入=%s，私聊=%s）" % (s["autoInject"], s["includePrivate"]))


async def on_message(message, text, group_id, sender, is_group):
    s = _settings()
    if not s["enabled"] or not s["autoInject"]:
        return
    cur = ("group:" if is_group else "private:") + str(group_id or sender or "")
    frag = build_fragment(s, cur)
    if frag:
        try:
            setattr(message, "cross_chat_fragment", frag)
        except Exception:
            pass


async def _peek(ctx):
    s = _settings()
    if not s["enabled"]:
        return await ctx.reply("跨会话聊资已关闭。")
    cur = ("group:" if ctx.group_id else "private:") + str(ctx.group_id or ctx.sender or "")
    frag = build_fragment(s, cur)
    return await ctx.reply(frag or "最近别的会话没什么新动静（私事已过滤）。")


COMMANDS = {
    "/别处聊什么": _peek,
    "/看看别处": _peek,
}
