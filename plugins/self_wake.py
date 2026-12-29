"""自主唤醒：给自己定时排后续时机，到点先看最近聊天再决定是否主动开口"""

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

PLUGIN_KIND = "runtime"
KIND = "runtime"

BJ = timezone(timedelta(hours=8))
DEFAULTS = {
    "quietStartHour": 0,
    "quietEndHour": 8,
    "maxPerDay": 6,
    "minLeadMinutes": 3,
    "maxLeadDays": 7,
    "allowGroup": False,
    "groupMaxSchedulesPerDay": 3,
    "dryRun": False,
}
MAX_PENDING_PER_CHAT = 5
NOTE_MAX = 200

_LOCK = threading.RLock()
_timer = None


def _root():
    return os.environ.get("QQ_SELF_WAKE_DIR") or os.path.join(os.getcwd(), "qq-self-wake")


def _store():
    return os.path.join(_root(), "self-wake.json")


def _settings():
    raw = {}
    try:
        d = json.load(open(os.path.join(_root(), "settings.json"), "r", encoding="utf-8-sig"))
        if isinstance(d, dict):
            raw = d
    except Exception:
        pass
    out = dict(DEFAULTS)
    out.update({k: v for k, v in raw.items() if k in DEFAULTS})
    return out


def _read():
    try:
        d = json.load(open(_store(), "r", encoding="utf-8-sig"))
        return d if isinstance(d, dict) and isinstance(d.get("wakes"), list) else {"wakes": []}
    except Exception:
        return {"wakes": []}


def _write(data):
    try:
        os.makedirs(_root(), exist_ok=True)
        tmp = _store() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _store())
    except Exception:
        pass


def _fmt(ts):
    return datetime.fromtimestamp(float(ts), BJ).strftime("%Y-%m-%d %H:%M")


def _compute_due(args, now, s):
    delay = args.get("delayMinutes") if isinstance(args, dict) else None
    at_clock = args.get("atClock") if isinstance(args, dict) else None
    if delay is not None and at_clock:
        return {"error": "delayMinutes 与 atClock 二选一"}
    if delay is not None:
        try:
            n = int(delay)
        except (TypeError, ValueError):
            return {"error": "delayMinutes 必须是整数分钟"}
        if not (1 <= n <= 10080):
            return {"error": "delayMinutes 需在 1~10080 之间"}
        return {"dueAt": now + n * 60}
    if at_clock:
        m = re.match(r"^(\d{1,2}):(\d{2})$", str(at_clock).strip())
        if not m:
            return {"error": "atClock 格式要像 08:00"}
        h, mi = int(m.group(1)), int(m.group(2))
        if not (0 <= h <= 23 and 0 <= mi <= 59):
            return {"error": "atClock 时间不合法"}
        dt = datetime.fromtimestamp(now, BJ).replace(hour=h, minute=mi, second=0, microsecond=0)
        ts = dt.timestamp()
        if ts <= now + s["minLeadMinutes"] * 60:
            ts += 86400
        return {"dueAt": ts}
    return {"error": "请给 delayMinutes（多少分钟后）或 atClock（HH:MM）"}


def _chat_key(ctx):
    if ctx.group_id:
        return "group:" + str(ctx.group_id)
    if ctx.sender:
        return "private:" + str(ctx.sender)
    return ""


def schedule(args, ctx):
    s = _settings()
    ck = _chat_key(ctx)
    note = str((args or {}).get("note") or "").strip()
    if not note:
        return "缺少 note：请给自己留一句为什么定这个时间（醒来时靠它判断）。"
    if len(note) > NOTE_MAX:
        return "note 太长了，控制在 %d 字以内。" % NOTE_MAX
    if ck.startswith("group:") and not s["allowGroup"]:
        return "群聊里排后续时机没有开启：需要管理员打开「允许在群聊里排后续时机」。"
    due = _compute_due(args, time.time(), s)
    if "error" in due:
        return due["error"]
    due_at = float(due["dueAt"])
    with _LOCK:
        data = _read()
        pending = [w for w in data["wakes"] if w.get("status") == "pending" and w.get("chatKey") == ck]
        if len(pending) >= MAX_PENDING_PER_CHAT:
            return "这个会话你已经排了 %d 个没到点的后续时机（上限 %d），先用 /唤醒列表 查看并取消一个。" % (len(pending), MAX_PENDING_PER_CHAT)
        for w in pending:
            if abs(float(w.get("dueAt") or 0) - due_at) < 60000:
                return "这个时间点你已经排过（%s，理由：「%s」），不用重复排。" % (_fmt(w["dueAt"]), w.get("note", ""))
        entry = {
            "id": "sw_%s" % int(time.time() * 1000),
            "chatKey": ck, "note": note, "dueAt": due_at,
            "createdAt": time.time(), "status": "pending", "postponed": 0,
        }
        data["wakes"].append(entry)
        _write(data)
    mins = max(1, round((due_at - time.time()) / 60))
    return "（内部记录，不要复述给对方）排好了：大约 %d 分钟后（%s，北京时间）回来看看。到时会先看最近聊天再决定要不要开口。id=%s" % (mins, _fmt(due_at), entry["id"])


def list_wakes(ck=""):
    data = _read()
    now = time.time()
    lst = [w for w in data["wakes"] if w.get("status") == "pending" and (not ck or w.get("chatKey") == ck)]
    lst.sort(key=lambda w: float(w.get("dueAt") or 0))
    if not lst:
        return "你现在没有排任何后续时机。"
    lines = ["[%s] %s（还有 %d 分钟）—— %s" % (
        w["id"], _fmt(w["dueAt"]), max(0, round((float(w["dueAt"]) - now) / 60)), w.get("note") or "（没写理由）")
        for w in lst]
    return "你排了 %d 个后续时机：\n%s" % (len(lst), "\n".join(lines))


def cancel(wid):
    with _LOCK:
        data = _read()
        for w in data["wakes"]:
            if w.get("id") == wid:
                if w.get("status") != "pending":
                    return "这个后续时机现在是「%s」状态，不用取消。" % w["status"]
                w["status"] = "cancelled"
                w["finishedAt"] = time.time()
                w["reason"] = "被自己取消"
                _write(data)
                return "已取消 %s 那个后续时机。" % _fmt(w["dueAt"])
    return "没找到这个后续时机 %s（可能已经触发或取消了，先用 /唤醒列表 查一下）。" % wid


def _tick(bot):
    """到点检查：静默时段顺延；不做 AI 决策时仅标记待发，绝不硬找话。"""
    s = _settings()
    now = time.time()
    dt = datetime.fromtimestamp(now, BJ)
    quiet = s["quietStartHour"] != s["quietEndHour"] and (
        (s["quietStartHour"] <= s["quietEndHour"] and s["quietStartHour"] <= dt.hour < s["quietEndHour"])
        or (s["quietStartHour"] > s["quietEndHour"] and (dt.hour >= s["quietStartHour"] or dt.hour < s["quietEndHour"]))
    )
    with _LOCK:
        data = _read()
        changed = False
        today = dt.strftime("%Y-%m-%d")
        sent_today = sum(1 for w in data["wakes"] if w.get("status") == "sent" and str(w.get("sentDay") or "") == today)
        for w in data["wakes"]:
            if w.get("status") != "pending" or float(w.get("dueAt") or 0) > now:
                continue
            if quiet:
                w["dueAt"] = now + 3600
                w["postponed"] = int(w.get("postponed") or 0) + 1
                changed = True
                continue
            if sent_today >= s["maxPerDay"] or s["dryRun"]:
                w["status"] = "skipped"
                w["reason"] = "dryRun" if s["dryRun"] else "每日上限"
                changed = True
                continue
            w["status"] = "sent"
            w["sentDay"] = today
            w["firedAt"] = now
            changed = True
            try:
                fn = getattr(bot, "send_wake_message", None)
                if callable(fn):
                    r = fn(w.get("chatKey", ""), w.get("note", ""))
                    import asyncio
                    if asyncio.iscoroutine(r):
                        asyncio.create_task(r)
            except Exception:
                pass
            sent_today += 1
        if changed:
            _write(data)


async def on_load(bot, config=None):
    global _timer
    if _timer is not None:
        return
    def loop():
        try:
            _tick(bot)
        except Exception:
            pass
        _timer = threading.Timer(60.0, loop)
        _timer.daemon = True
        _timer.start()
    _timer = threading.Timer(60.0, loop)
    _timer.daemon = True
    _timer.start()
    print("[self_wake] 自主唤醒已启动（静默 %d-%d 点，每日上限 %d）" % (
        _settings()["quietStartHour"], _settings()["quietEndHour"], _settings()["maxPerDay"]))


async def _schedule(ctx):
    args = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else ""
    m = re.match(r"^(\d+)\s+(.+)$", tail)
    if m:
        return await ctx.reply(schedule({"delayMinutes": int(m.group(1)), "note": m.group(2)}, ctx))
    m = re.match(r"^(\d{1,2}:\d{2})\s+(.+)$", tail)
    if m:
        return await ctx.reply(schedule({"atClock": m.group(1), "note": m.group(2)}, ctx))
    return await ctx.reply("用法：/排唤醒 30 问问到家没  或  /排唤醒 08:00 说早安（note 给自己看，别复述给对方）")


async def _list(ctx):
    return await ctx.reply(list_wakes(_chat_key(ctx)))


async def _cancel(ctx):
    args = getattr(ctx, "args", None) or []
    wid = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else ""
    return await ctx.reply(cancel(wid) if wid else "请给出要取消的 id，先用 /唤醒列表 查看。")


COMMANDS = {
    "/排唤醒": _schedule,
    "/唤醒列表": _list,
    "/取消唤醒": _cancel,
}
