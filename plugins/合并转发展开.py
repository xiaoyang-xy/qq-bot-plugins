"""合并转发展开：把 QQ 合并转发聊天记录展开成「谁: 说了什么」，可折叠连续同款消息"""

import json
import os
import re

DEFAULT_MAX_NODES = 30
DEFAULT_MAX_CHARS = 3000
MIN_MAX_CHARS = 500
HARD_MAX_CHARS = 20000
HARD_MAX_NODES = 200
FORWARD_HEAD = "[合并转发 共"

PLACEHOLDER = {
    "image": "[图片]", "face": "[表情]", "mface": "[表情]", "record": "[语音]",
    "video": "[视频]", "file": "[文件]", "json": "[卡片消息]", "forward": "[转发消息]",
    "dice": "[骰子]", "rps": "[猜拳]", "poke": "[拍一拍]", "markdown": "[卡片消息]",
}


def to_message_id(value):
    raw = str(value or "").strip().lstrip("#＃")
    if not re.match(r"^-?\d+$", raw):
        return None
    n = int(raw)
    return n


def forward_id_from_segments(segments):
    if not isinstance(segments, list):
        return ""
    for seg in segments:
        if isinstance(seg, dict) and seg.get("type") == "forward":
            fid = (seg.get("data") or {}).get("id")
            if fid:
                return str(fid)
    return ""


def clamp_int(value, fallback, min_v, max_v):
    try:
        n = int(value)
    except Exception:
        return fallback
    if n <= 0:
        return fallback
    return min(max_v, max(min_v, n))


def segments_to_line(segments):
    parts = []
    for seg in segments or []:
        if not isinstance(seg, dict):
            continue
        d = seg.get("data") or {}
        if seg.get("type") == "text":
            parts.append(str(d.get("text") or ""))
        elif seg.get("type") == "at":
            parts.append("@全体成员" if str(d.get("qq")) == "all" else ("@" + str(d.get("name") or d.get("qq") or "")))
        else:
            parts.append(PLACEHOLDER.get(seg.get("type"), "[" + str(seg.get("type")) + "]"))
    return "".join(parts).strip()


def expand_forward_nodes(nodes, max_nodes=DEFAULT_MAX_NODES, max_chars=DEFAULT_MAX_CHARS):
    """把 OneBot 转发节点数组展开成可读文本；连续同款行合并成 ×N。"""
    max_nodes = clamp_int(max_nodes, DEFAULT_MAX_NODES, 1, HARD_MAX_NODES)
    max_chars = clamp_int(max_chars, DEFAULT_MAX_CHARS, MIN_MAX_CHARS, HARD_MAX_CHARS)
    lines, media = [], []
    truncated, last_key, last_count = 0, "", 0
    total = len(nodes) if isinstance(nodes, list) else 0

    for i, node in enumerate(nodes or []):
        if len(lines) >= max_nodes:
            truncated = total - i
            break
        node = node or {}
        sender = node.get("sender") or {}
        raw_name = str(sender.get("card") or sender.get("nickname") or node.get("user_id") or "?")
        uid = str(sender.get("user_id") or node.get("user_id") or "").strip()
        name = (raw_name + "(QQ:" + uid + ")") if uid and uid != raw_name else raw_name
        content = node.get("message") if "message" in node else node.get("content")

        if isinstance(content, str):
            body = re.sub(r"\[CQ:[^\]]*\]", "", content).strip()
        elif isinstance(content, list):
            body = segments_to_line(content)
            for seg in content:
                if isinstance(seg, dict) and seg.get("type") == "image":
                    d = seg.get("data") or {}
                    media.append({"url": str(d.get("url") or ""), "file": str(d.get("file") or "")})
        else:
            body = str(content or "").strip()

        body = re.sub(r"\s+", " ", body).strip()[:200]
        if not body:
            continue
        key = name + "\0" + body
        if key == last_key:
            last_count += 1
            lines[-1] = name + ": " + body + " ×" + str(last_count)
        else:
            last_key, last_count = key, 1
            lines.append(name + ": " + body)
        if len("\n".join(lines)) > max_chars:
            truncated = total - i - 1
            break

    head = FORWARD_HEAD + str(total) + "条]"
    tail = ("\n…（还有 %d 条未展开）" % truncated) if truncated > 0 else ""
    return {"text": head + (("\n" + "\n".join(lines)) if lines else "") + tail,
            "media": media, "total": total}


def _load_cached_forward(message_id):
    """在运行环境的转发缓存目录里按消息 id 找已落盘的转发节点（若宿主支持写缓存）。"""
    root = os.environ.get("QQ_FORWARD_DIR") or os.path.join(os.getcwd(), "qq-forwards")
    if not os.path.isdir(root):
        return None
    key = str(message_id)
    candidates = [
        os.path.join(root, key + ".json"),
        os.path.join(root, "forward_" + key + ".json"),
        os.path.join(root, "msg_" + key + ".json"),
        os.path.join(root, key + ".txt"),
    ]
    for p in candidates:
        if not os.path.isfile(p):
            continue
        try:
            with open(p, "r", encoding="utf-8") as f:
                raw = f.read()
            if p.endswith(".json"):
                data = json.loads(raw)
                nodes = data.get("messages") if isinstance(data, dict) else data
                if isinstance(nodes, list):
                    return expand_forward_nodes(nodes)
                if isinstance(data, dict) and data.get("text"):
                    return {"text": str(data["text"]), "media": [], "total": int(data.get("total") or 0)}
            return {"text": raw.strip(), "media": [], "total": 0}
        except Exception:
            continue
    return None


def _parse_pasted_forward(text, max_nodes=DEFAULT_MAX_NODES, max_chars=DEFAULT_MAX_CHARS):
    """把聊天里已呈现的合并转发文本（或粘贴的转发记录）整理成统一展开格式。"""
    max_nodes = clamp_int(max_nodes, DEFAULT_MAX_NODES, 1, HARD_MAX_NODES)
    max_chars = clamp_int(max_chars, DEFAULT_MAX_CHARS, MIN_MAX_CHARS, HARD_MAX_CHARS)
    lines = [ln.strip() for ln in str(text or "").replace("\r\n", "\n").split("\n") if ln.strip()]
    if not lines:
        return None
    m = re.match(r"^\[合并转发\s*共(\d+)条\]$", lines[0])
    total = int(m.group(1)) if m else len(lines)
    body = lines[1:] if m else lines
    out, last_key, last_count = [], "", 0
    truncated = 0
    for i, ln in enumerate(body):
        if len(out) >= max_nodes:
            truncated = len(body) - i
            break
        if ln.startswith("[合并转发") or ln.startswith("[转发消息"):
            ln = "[转发消息]"
        key = ln
        if key == last_key:
            last_count += 1
            out[-1] = out[-1].split(" ×")[0] + " ×" + str(last_count)
        else:
            last_key, last_count = key, 1
            out.append(ln)
        if len("\n".join(out)) > max_chars:
            truncated = len(body) - i - 1
            break
    head = FORWARD_HEAD + str(total) + "条]"
    tail = ("\n…（还有 %d 条未展开）" % truncated) if truncated > 0 else ""
    return {"text": head + (("\n" + "\n".join(out)) if out else "") + tail, "media": [], "total": total}


async def expand_forward(ctx):
    """展开合并转发聊天记录。用法：/expand_forward #消息id 或直接粘贴转发记录。"""
    args = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in args[1:] if a) if isinstance(args, (list, tuple)) else str(args)
    tail = tail.strip()
    full_text = str(getattr(ctx, "text", "") or "")
    if not tail:
        return await ctx.reply("用法：/expand_forward #消息id；或把转发聊天记录粘贴在指令后面。")
    mid = to_message_id(tail.split()[0]) if tail else None
    if mid is not None:
        cached = _load_cached_forward(mid)
        if cached and cached.get("text"):
            return await ctx.reply(cached["text"][:DEFAULT_MAX_CHARS])
        return await ctx.reply(
            "本地没有找到消息 #%d 的转发缓存。可把转发内容粘贴到指令后面（/expand_forward 粘贴内容），"
            "或让宿主把转发节点写入 QQ_FORWARD_DIR/%d.json 后再试。" % (mid, mid)
        )
    pasted = tail if FORWARD_HEAD not in full_text else full_text
    res = _parse_pasted_forward(pasted)
    if not res or not res["text"]:
        return await ctx.reply("没有识别到可展开的转发记录。")
    return await ctx.reply(res["text"][:DEFAULT_MAX_CHARS])


COMMANDS = {
    "/expand_forward": expand_forward,
    "/展开转发": expand_forward,
}
