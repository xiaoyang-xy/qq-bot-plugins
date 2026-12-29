"""记忆宫殿：分层长期记忆的保存、检索、自评门禁、事实链、复习排期、画像与导出（本地 JSON 存储）"""

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

PLUGIN_KIND = "runtime"
KIND = "runtime"

BJ = timezone(timedelta(hours=8))
KINDS = ("fact", "preference", "decision", "episode", "skill")
_LOCK = threading.RLock()
_last_batch = {}


def _root():
    return os.environ.get("QQ_PALACE_DIR") or os.path.join(os.getcwd(), "qq-palace")


def _db():
    return os.path.join(_root(), "palace.json")


def _read():
    try:
        d = json.load(open(_db(), "r", encoding="utf-8-sig"))
        if isinstance(d, dict):
            d.setdefault("memories", [])
            d.setdefault("facts", [])
            d.setdefault("profile", {"version": 0, "text": ""})
            return d
    except Exception:
        pass
    return {"memories": [], "facts": [], "profile": {"version": 0, "text": ""}}


def _write(d):
    try:
        os.makedirs(_root(), exist_ok=True)
        tmp = _db() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _db())
    except Exception:
        pass


def _now():
    return time.time()


def _save(text, kind="fact", placard="", entities=None, chat_key=""):
    t = str(text or "").strip()
    if not t:
        return None, "内容不能为空"
    if kind not in KINDS:
        kind = "fact"
    with _LOCK:
        d = _read()
        # 同一句话重复说：并进旧条目，不手搓重复
        for m in d["memories"]:
            if m.get("status") != "active":
                continue
            if m.get("text", "").strip() == t:
                m["hits"] = int(m.get("hits") or 0) + 1
                m["updatedAt"] = _now()
                _write(d)
                return m, None
        m = {
            "id": "mem_%s" % int(_now() * 1000),
            "text": t, "kind": kind, "placard": str(placard or "").strip(),
            "entities": [str(x).strip() for x in (entities or []) if str(x).strip()],
            "chatKey": str(chat_key or ""), "createdAt": _now(), "updatedAt": _now(),
            "hits": 1, "status": "active", "reviewAt": _now() + 86400,
        }
        d["memories"].append(m)
        _write(d)
        return m, None


def _keywords(text):
    t = str(text or "").lower()
    parts = set(re.findall(r"[\u4e00-\u9fff]{2,4}|[a-z0-9_]{2,}", t))
    # 中文长词补滑窗
    for run in re.findall(r"[\u4e00-\u9fff]{3,}", t):
        for i in range(len(run) - 1):
            parts.add(run[i:i + 2])
    return [p for p in parts if p]


def _search(query, limit=5, kind=None):
    kws = _keywords(query)
    d = _read()
    scored = []
    for m in d["memories"]:
        if m.get("status") != "active":
            continue
        if kind and m.get("kind") != kind:
            continue
        hay = ("%s %s %s" % (m.get("text", ""), m.get("placard", ""), " ".join(m.get("entities") or []))).lower()
        score = sum(1 for k in kws if k in hay)
        if score:
            scored.append((score, m))
    scored.sort(key=lambda x: (x[0], float(x[1].get("updatedAt") or 0)), reverse=True)
    hits = []
    for sc, m in scored[:max(1, min(20, int(limit or 5)))]:
        hits.append({"ref": m["id"], "score": sc, "text": m["text"],
                     "kind": m.get("kind"), "placard": m.get("placard", "")})
    return hits


def _assess(refs, sufficient=True, next_strategy="answer"):
    """自评门禁：要三样齐才算充足（sufficient + 本批 ref + nextStrategy=answer）。"""
    batch_id = "batch_%s" % int(_now() * 1000)
    ok = bool(sufficient) and bool(refs) and next_strategy == "answer"
    _last_batch["id"] = batch_id
    _last_batch["refs"] = list(refs or [])
    return {"batchId": batch_id, "sufficient": ok,
            "hint": "可以作答（门禁通过）" if ok else "门禁未通过：继续检索或换关键词，不要凭猜测编造。"}


def _examine(mid):
    d = _read()
    for m in d["memories"]:
        if m.get("id") == mid:
            return m
    return None


def _forget(mid, reason="", affects="", still_useful=""):
    if not (reason and affects and still_useful):
        return "软删必须写清 reason / affects / stillUseful 三个答案，不能含糊。"
    with _LOCK:
        d = _read()
        for m in d["memories"]:
            if m.get("id") == mid:
                m["status"] = "forgotten"
                m["forgetReason"] = reason
                m["forgottenAt"] = _now()
                _write(d)
                return "已软删 %s（原因：%s）" % (mid, reason)
    return "没找到记忆 %s" % mid


def _facts(entity=None, as_of=None):
    d = _read()
    out = [f for f in d["facts"] if not entity or entity.lower() in str(f.get("entity") or "").lower()]
    if as_of:
        out = [f for f in out if float(f.get("asOf") or 0) <= float(as_of)]
    return out[-50:]


def _add_fact(entity, value, replaces=None):
    v = str(value or "").strip()
    if not (entity and v):
        return "需要 entity 和 value"
    with _LOCK:
        d = _read()
        if replaces:
            for f in d["facts"]:
                if f.get("id") == replaces:
                    f["supersededAt"] = _now()
        f = {"id": "fact_%s" % int(_now() * 1000), "entity": str(entity).strip(),
             "value": v, "asOf": _now(), "replaces": replaces or ""}
        d["facts"].append(f)
        _write(d)
        return "已记录事实：%s = %s" % (entity, v)


def _profile(action="view", text=None, expected_version=None):
    with _LOCK:
        d = _read()
        p = d["profile"]
        if action == "edit":
            if expected_version is not None and int(expected_version) != int(p.get("version") or 0):
                return "画像版本冲突（期望 %s，实际 %s），请重新读取后再改。" % (expected_version, p.get("version"))
            p["text"] = str(text or "")
            p["version"] = int(p.get("version") or 0) + 1
            p["updatedAt"] = _now()
            _write(d)
            return "画像已更新到 v%d" % p["version"]
        if action == "rollback":
            hist = p.get("history") or []
            if not hist:
                return "没有可回滚的画像历史"
            old = hist.pop()
            p["text"] = old.get("text", "")
            p["version"] = int(p.get("version") or 0) + 1
            _write(d)
            return "已回滚画像到 v%d" % p["version"]
        return "【画像 v%s】\n%s" % (p.get("version"), p.get("text") or "（空）")


def _review_queue(limit=5):
    d = _read()
    now = _now()
    due = [m for m in d["memories"] if m.get("status") == "active" and float(m.get("reviewAt") or 0) <= now]
    due.sort(key=lambda m: float(m.get("reviewAt") or 0))
    return due[:max(1, min(20, int(limit or 5)))]


def _report(mid, grade=3):
    try:
        g = max(0, min(5, int(grade)))
    except (TypeError, ValueError):
        g = 3
    # SM-2 简化版
    interval = 1 if g < 3 else (1 if g == 3 else (3 if g == 4 else 7))
    with _LOCK:
        d = _read()
        for m in d["memories"]:
            if m.get("id") == mid:
                m["reviewAt"] = _now() + interval * 86400
                m["lastGrade"] = g
                _write(d)
                return "已复习 %s（评分 %d，下次 %s）" % (mid, g, datetime.fromtimestamp(m["reviewAt"], BJ).strftime("%m-%d"))
    return "没找到记忆 %s" % mid


def _stats():
    d = _read()
    active = [m for m in d["memories"] if m.get("status") == "active"]
    return {"active": len(active), "forgotten": len(d["memories"]) - len(active),
            "facts": len(d["facts"]), "profileVersion": int(d["profile"].get("version") or 0)}


def _export():
    return json.dumps(_read(), ensure_ascii=False)


async def on_load(bot, config=None):
    st = _stats()
    print("[memory_palace] 记忆宫殿已加载：有效记忆 %d 条、事实 %d 条" % (st["active"], st["facts"]))


async def on_message(message, text, group_id, sender, is_group):
    """自动注入相关记忆线索（引用前仍应核对，不把线索当原文）。"""
    t = str(text or "")
    if not t or t.startswith("/"):
        return
    hits = _search(t, limit=5)
    if hits:
        lines = ["【相关记忆线索】"] + ["· %s" % h["text"][:120] for h in hits[:3]]
        try:
            setattr(message, "palace_hints", "\n".join(lines))
        except Exception:
            pass


async def _cmd_save(ctx):
    args = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else ""
    m = re.match(r"^(fact|preference|decision|episode|skill)\s+(.+)$", tail, re.I)
    kind, text = (m.group(1).lower(), m.group(2)) if m else ("fact", tail)
    item, err = _save(text, kind=kind, chat_key=_ck(ctx))
    return await ctx.reply(err or "已记下（%s，id=%s）：%s" % (kind, item["id"], text[:100]))


async def _cmd_search(ctx):
    args = getattr(ctx, "args", None) or []
    q = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else ""
    hits = _search(q)
    if not hits:
        return await ctx.reply("没找到相关记忆。")
    lines = ["【检索结果】"] + ["[%s] %s" % (h["ref"], h["text"]) for h in hits]
    gate = _assess([h["ref"] for h in hits])
    lines.append("门禁：%s" % gate["hint"])
    return await ctx.reply("\n".join(lines))


async def _cmd_examine(ctx):
    args = getattr(ctx, "args", None) or []
    mid = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else ""
    m = _examine(mid)
    return await ctx.reply(json.dumps(m, ensure_ascii=False) if m else "没找到 %s" % mid)


async def _cmd_forget(ctx):
    args = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else ""
    parts = tail.split(maxsplit=1)
    if len(parts) < 2:
        return await ctx.reply("用法：/忘记记忆 记忆id 原因|影响|是否还有用（三段必填）")
    mid, rest = parts[0], parts[1]
    r, a, u = (rest.split("|", 2) + ["", "", ""])[:3]
    return await ctx.reply(_forget(mid, r.strip(), a.strip(), u.strip()))


async def _cmd_facts(ctx):
    args = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else ""
    if "=" in tail:
        ent, val = tail.split("=", 1)
        return await ctx.reply(_add_fact(ent.strip(), val.strip()))
    fs = _facts(tail or None)
    if not fs:
        return await ctx.reply("没有相关事实。")
    return await ctx.reply("【事实链】\n" + "\n".join("· %s = %s" % (f["entity"], f["value"]) for f in fs[-10:]))


async def _cmd_profile(ctx):
    args = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in args[1:]).strip() if isinstance(args, (list, tuple)) else ""
    if tail:
        return await ctx.reply(_profile("edit", text=tail))
    return await ctx.reply(_profile("view"))


async def _cmd_review(ctx):
    q = _review_queue()
    if not q:
        return await ctx.reply("今天没有该复习的记忆。")
    return await ctx.reply("【今日复习】\n" + "\n".join("[%s] %s" % (m["id"], m["text"][:80]) for m in q))


async def _cmd_stats(ctx):
    return await ctx.reply("【记忆宫殿统计】" + json.dumps(_stats(), ensure_ascii=False))


def _ck(ctx):
    return ("group:" + str(ctx.group_id)) if getattr(ctx, "group_id", None) else ("private:" + str(getattr(ctx, "sender", "")))


COMMANDS = {
    "/记记忆": _cmd_save,
    "/搜记忆": _cmd_search,
    "/看记忆": _cmd_examine,
    "/忘记记忆": _cmd_forget,
    "/记事实": _cmd_facts,
    "/查事实": _cmd_facts,
    "/画像": _cmd_profile,
    "/复习记忆": _cmd_review,
    "/记忆统计": _cmd_stats,
}
