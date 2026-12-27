"""好感度系统：按人跨群/私聊共享的六级好感度，随等级调整语气与边界（运行插件，一直后台运行）"""

import hashlib
import json
import math
import os
import re
import threading
import time

PLUGIN_KIND = "runtime"
KIND = "runtime"

SCORE_MAX = 260
LEVELS = [
    (0, "陌生", 0),
    (1, "面熟", 20),
    (2, "熟络", 50),
    (3, "亲近", 90),
    (4, "交心", 140),
    (5, "挚友", 200),
]
ATTITUDES = {
    0: "礼貌、简短、有距离但不冷；几乎不主动；不接玩笑；私人问题直接模糊带过",
    1: "稍放松、多给半句；极少主动；可接一句玩笑不追；私人问题仍然绕开",
    2: "自然友好、接得住话；偶尔主动但话说一半；顺手逗一下；允许绕着说",
    3: "明显放松有温度但不黏；会主动发消息但频率低；偶尔泄露一点真实情绪",
    4: "亲近、自然，偶尔有短暂柔软；会记挂你；做具体的事而不只是说",
    5: "真实坦率不端着；可以沉默也可以忽然说一句重的；主动稀有但真诚",
}
BOUNDARY_BY_LEVEL = {
    0: ("保持礼貌距离、不打听私事", "问私事 / 套近乎 / 追问身份或水妖 / 提售票"),
    1: ("保持礼貌距离，不愿说的不追", "私人问题、过度亲近"),
    2: ("绕着打听时见好就收", "继续追问核心隐私"),
    3: ("一般私人话题自然聊、不硬挖", "追问呼啸社 / 逼她解释留下的理由"),
    4: ("触及秘密边缘但忍住不追问", "情感怠慢：敷衍她唱歌 / 倒情绪垃圾 / 身份玩笑过火"),
    5: ("可以问别人不能问的（可能不答，但不当冒犯）", "辜负信任：泄密 / 强行定义关系 / 不尊重奥黛塔"),
}
SPECIAL_BONUS = {
    "invite_song": (2, "邀她唱一段/合唱"),
    "gift": (3, "送礼/打赏"),
    "festival": (2, "节日/生日问候"),
    "defend": (3, "替她解围"),
}
SPECIALS = [
    "apology", "sick_on", "sick_off", "perf_after", "exposed_on", "exposed_off"
] + list(SPECIAL_BONUS.keys())

OBSERVE_MS = 24 * 3600 * 1000
WEEK_MS = 7 * 86400 * 1000
BONUS_MS = 24 * 3600 * 1000
SICK_MS = 48 * 3600 * 1000
EXPOSED_MS = 6 * 3600 * 1000
BJ_OFFSET_MS = 8 * 3600 * 1000
STRENGTH_LABELS = {1: "轻", 2: "中", 3: "重"}

_LOCK = threading.RLock()
_STATE = None
_STATE_FILE = None
_CONFIG = {}

UP_WORDS = (
    "谢谢", "辛苦", "好听", "唱得好", "喜欢", "夸", "厉害", "抱抱", "辛苦了",
    "你真好", "做得好", "谢谢你", "晚安", "早上好", "节日快乐", "生日快乐",
)
DOWN_WORDS = (
    "滚", "闭嘴", "烦死", "无聊", "蠢", "讨厌", "骗子", "别烦我", "去死",
)


def _data_dir():
    env = os.environ.get("AFFINITY_DATA_DIR")
    if env:
        return env
    try:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "affinity_data")
    except NameError:
        return os.path.join(os.getcwd(), "affinity_data")


def _state_path():
    global _STATE_FILE
    if _STATE_FILE is None:
        _STATE_FILE = os.path.join(_data_dir(), "affinity.json")
    return _STATE_FILE


def new_state():
    return {"version": 2, "savedAt": 0, "users": {}, "chats": {}, "recent": {}}


def new_user():
    return {
        "score": 0, "level": 0, "updatedAt": 0, "lastInteractionAt": 0,
        "lastLevelUpAt": 0, "lastDeductAt": 0, "lastDeductUntil": 0,
        "lastDeductForApology": 0, "apologyRestoredAt": 0, "lastIdleDeductAt": 0,
        "behaviorDay": "", "behaviorCounts": {}, "gainDay": "", "gainUsed": 0,
        "deductCooldowns": {}, "specialCooldowns": {},
        "flags": {"secretEdge": False}, "sheInitBonusDay": "",
        "sickUntil": 0, "perfAfterUntil": 0, "exposedUntil": 0, "history": [],
    }


def load_state():
    global _STATE
    with _LOCK:
        if _STATE is not None:
            return _STATE
        raw = None
        try:
            with open(_state_path(), "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            pass
        if not isinstance(raw, dict):
            raw = {}
        users = raw.get("users") if isinstance(raw.get("users"), dict) else {}
        state = new_state()
        for uid, uv in users.items():
            if isinstance(uv, dict):
                u = new_user()
                u.update(uv)
                u["score"] = clamp_score(u["score"])
                u["level"] = level_of(u["score"]) if u.get("level") is None else max(0, min(5, int(u["level"] or 0)))
                for k in ("behaviorCounts", "deductCooldowns", "specialCooldowns", "flags"):
                    if not isinstance(u.get(k), dict):
                        u[k] = new_user()[k]
                if not isinstance(u.get("history"), list):
                    u["history"] = []
                state["users"][str(uid)] = u
        chats = raw.get("chats") if isinstance(raw.get("chats"), dict) else {}
        for ck, cv in chats.items():
            members = cv.get("members") if isinstance(cv, dict) else None
            if isinstance(members, dict):
                state["chats"][str(ck)] = {"members": {str(k): 1 for k in members}}
        recent = raw.get("recent") if isinstance(raw.get("recent"), dict) else {}
        if isinstance(recent, dict):
            state["recent"] = {str(k): v for k, v in recent.items()}
        _STATE = state
        return state


def save_state(state):
    path = _state_path()
    try:
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        state["savedAt"] = int(time.time() * 1000)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def clamp_score(n):
    try:
        v = int(round(float(n)))
    except Exception:
        v = 0
    return max(0, min(SCORE_MAX, v))


def clamp_strength(s):
    try:
        v = int(round(float(s)))
    except Exception:
        v = 1
    return max(1, min(3, v))


def level_of(score):
    s = float(score or 0)
    lv = 0
    for level, _, minimum in LEVELS:
        if s >= minimum:
            lv = level
    return lv


def level_info(level):
    lv = max(0, min(5, int(level or 0)))
    cur = LEVELS[lv]
    nxt = LEVELS[lv + 1] if lv < 5 else None
    return {
        "level": lv, "name": cur[1], "min": cur[2],
        "max": (nxt[2] - 1) if nxt else SCORE_MAX,
        "nextMin": nxt[2] if nxt else None,
    }


def day_key(ts=None):
    t = (time.time() if ts is None else ts) + BJ_OFFSET_MS / 1000.0
    d = time.gmtime(t)
    return "%04d-%02d-%02d" % (d.tm_year, d.tm_mon, d.tm_mday)


def end_of_bj_day(ts=None):
    t = (time.time() if ts is None else ts) + BJ_OFFSET_MS / 1000.0
    d = time.gmtime(t)
    end_utc = (
        time.mktime((d.tm_year, d.tm_mon, d.tm_mday, 23, 59, 59, 0, 0, -1))
        - BJ_OFFSET_MS / 1000.0
    )
    return end_utc * 1000


def gain_value(level, strength):
    s = clamp_strength(strength)
    lv = max(0, min(5, int(level or 0)))
    table = [2, 3, 5] if lv <= 1 else ([1, 2, 3] if lv <= 3 else [1, 1, 2])
    return table[s - 1]


def deduct_value(level, strength, trust=False):
    s = clamp_strength(strength)
    if trust:
        return s
    lv = max(0, min(5, int(level or 0)))
    if lv <= 3:
        return s
    return [1, 1, 2][s - 1] if lv == 4 else [0, 1, 1][s - 1]


def daily_gain_cap(level):
    lv = max(0, min(5, int(level or 0)))
    return 8 if lv <= 1 else (6 if lv <= 3 else 4)


def deduct_cooldown_ms(level):
    return (72 if int(level or 0) >= 4 else 48) * 3600 * 1000


def diminishing_factor(count):
    if count <= 0:
        return 1
    if count <= 2:
        return 0.5
    return 0


def _roll_day(user, now_ms):
    day = day_key(now_ms / 1000.0)
    if user.get("behaviorDay") != day:
        user["behaviorDay"] = day
        user["behaviorCounts"] = {}
    if user.get("gainDay") != day:
        user["gainDay"] = day
        user["gainUsed"] = 0


def _push_history(user, entry):
    h = user.setdefault("history", [])
    h.append(entry)
    if len(h) > 50:
        user["history"] = h[-50:]


def _finish(user, now_ms):
    before = int(user.get("level") or 0)
    after = level_of(user.get("score") or 0)
    user["level"] = after
    if after > before:
        user["lastLevelUpAt"] = now_ms
    return {"score": user["score"], "level": after, "upgraded": after > before, "downgraded": after < before}


def ensure_user(state, chat_key, uid):
    uid = str(uid or "").strip()
    if not uid:
        return None
    users = state.setdefault("users", {})
    if uid not in users or not isinstance(users[uid], dict):
        users[uid] = new_user()
    ck = str(chat_key or "")
    if ck:
        chats = state.setdefault("chats", {})
        chats.setdefault(ck, {"members": {}})["members"][uid] = 1
    return users[uid]


def apply_idle_rules(user, now_ms):
    notes = []
    changed = False
    last = float(user.get("lastInteractionAt") or 0)
    idle_last = float(user.get("lastIdleDeductAt") or 0)
    if last > 0 and now_ms - last >= WEEK_MS and (not idle_last or now_ms - idle_last >= WEEK_MS):
        user["score"] = clamp_score(int(user.get("score") or 0) - 2)
        user["lastIdleDeductAt"] = now_ms
        user["updatedAt"] = now_ms
        notes.append("连续 7 天未互动：-2（按规则暂不降级）")
        _push_history(user, {"at": now_ms, "event": "idle_7d", "label": "连续7天未互动", "delta": -2, "score": user["score"]})
        changed = True
    return {"changed": changed, "notes": notes}


def touch_interaction(user, now_ms):
    user["lastInteractionAt"] = now_ms
    user["updatedAt"] = now_ms


def apply_impression(user, direction, strength, tag="general", trust=False, now_ms=None):
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    s = clamp_strength(strength)
    key = str(tag or "general")[:40] or "general"
    _roll_day(user, now_ms)
    reasons = []
    if direction == "down":
        last = float(user.get("deductCooldowns", {}).get(key) or 0)
        window = deduct_cooldown_ms(user.get("level"))
        if last and now_ms - last < window:
            left = int((window - (now_ms - last)) / 3600000) + 1
            return {"applied": False, "delta": 0, "reasons": ["冷却期未过：同类行为约 %d 小时后才能再扣" % left], **_finish(user, now_ms)}
        base = deduct_value(user.get("level"), s, trust)
        if base <= 0:
            return {"applied": False, "delta": 0, "reasons": ["当前好感阶段，这种程度的冒犯不扣分"], **_finish(user, now_ms)}
        before = int(user.get("score") or 0)
        user["score"] = clamp_score(before - base)
        applied = min(base, max(0, before))
        user.setdefault("deductCooldowns", {})[key] = now_ms
        user["lastDeductAt"] = now_ms
        user["lastDeductUntil"] = now_ms + window
        user["lastDeductForApology"] = base
        user["apologyRestoredAt"] = 0
        user["updatedAt"] = now_ms
        _push_history(user, {
            "at": now_ms, "event": "down", "tag": key, "strength": s, "trust": trust,
            "label": "好感-%d（%s%s·%s）" % (base, STRENGTH_LABELS[s], "·辜负信任" if trust else "", key),
            "delta": -applied, "score": user["score"],
        })
        reasons.append("进入冷却期（%d 小时内同类不再扣，期间加分减半）" % int(window / 3600000))
        if trust:
            reasons.append("属于辜负信任，不受高好感衰减")
        return {"applied": True, "delta": -applied, "reasons": reasons, **_finish(user, now_ms)}

    cap = daily_gain_cap(user.get("level"))
    counts = user.setdefault("behaviorCounts", {})
    count = int(counts.get(key) or 0)
    counts[key] = count + 1
    value = gain_value(user.get("level"), s)
    if value <= 0:
        return {"applied": False, "delta": 0, "reasons": ["当前好感阶段，这种程度的互动不再加分"], **_finish(user, now_ms)}
    if int(user.get("level") or 0) >= 2:
        value = int(math.ceil(value * diminishing_factor(count)))
    halved = False
    if now_ms < float(user.get("lastDeductUntil") or 0):
        halved = True
        reasons.append("冷却期内·加分减半")
    if float(user.get("lastLevelUpAt") or 0) > 0 and now_ms - float(user["lastLevelUpAt"]) < OBSERVE_MS:
        halved = True
        reasons.append("升级观察期内·加分减半")
    if halved:
        value = int(math.ceil(value / 2))
    if value > 0 and now_ms < float(user.get("perfAfterUntil") or 0):
        value += 1
        reasons.append("演出后当天·+1")
    if value > 0:
        remaining = max(0, cap - int(user.get("gainUsed") or 0))
        if remaining <= 0:
            value = 0
            reasons.append("当日加分已达上限 +%d" % cap)
        elif value > remaining:
            value = remaining
            reasons.append("当日加分接近上限，本次只 +%d" % remaining)
    applied = value > 0
    if applied:
        user["score"] = clamp_score(int(user.get("score") or 0) + value)
        user["gainUsed"] = min(cap, int(user.get("gainUsed") or 0) + value)
        user["updatedAt"] = now_ms
        _push_history(user, {
            "at": now_ms, "event": "up", "tag": key, "strength": s,
            "label": "好感+%d（%s·%s）" % (value, STRENGTH_LABELS[s], key),
            "delta": value, "score": user["score"],
        })
    return {"applied": applied, "delta": value, "reasons": reasons, **_finish(user, now_ms)}


def apply_special(user, action, now_ms=None, note=""):
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    base = {"applied": False, "delta": 0, "reasons": []}
    if action in SPECIAL_BONUS:
        value, label = SPECIAL_BONUS[action]
        last = float(user.get("specialCooldowns", {}).get(action) or 0)
        if last and now_ms - last < BONUS_MS:
            left = int((BONUS_MS - (now_ms - last)) / 3600000) + 1
            return {**base, "reasons": ["%s：每 24 小时只能记一次（约 %d 小时后可再记）" % (label, left)]}
        cap = daily_gain_cap(user.get("level"))
        remaining = max(0, cap - int(user.get("gainUsed") or 0))
        if remaining <= 0:
            return {**base, "reasons": ["当日加分已达上限 +%d，%s未记入" % (cap, label)]}
        value = min(value, remaining)
        user.setdefault("specialCooldowns", {})[action] = now_ms
        user["score"] = clamp_score(int(user.get("score") or 0) + value)
        user["gainUsed"] = min(cap, int(user.get("gainUsed") or 0) + value)
        user["updatedAt"] = now_ms
        _push_history(user, {"at": now_ms, "event": "special_bonus", "tag": action, "label": "%s·+%d" % (label, value), "delta": value, "score": user["score"]})
        return {"applied": True, "delta": value, "reasons": ["%s +%d" % (label, value)], **_finish(user, now_ms)}
    if action == "apology":
        restore_for = int(user.get("lastDeductForApology") or 0)
        if not restore_for or float(user.get("apologyRestoredAt") or 0) >= float(user.get("lastDeductAt") or 0):
            return {**base, "reasons": ["没有可恢复的扣分（还没踩过界，或这次已经恢复过）"]}
        restore = int(math.ceil(restore_for / 2))
        user["score"] = clamp_score(int(user.get("score") or 0) + restore)
        user["apologyRestoredAt"] = now_ms
        user["updatedAt"] = now_ms
        _push_history(user, {"at": now_ms, "event": "apology", "label": "道歉·恢复", "delta": restore, "score": user["score"]})
        return {"applied": True, "delta": restore, "reasons": ["道歉恢复被扣分的 50%"], **_finish(user, now_ms)}
    if action == "sick_on":
        user["sickUntil"] = now_ms + SICK_MS
        return {"applied": True, "delta": 0, "reasons": ["已进入生病状态（临时 +5 表现，48 小时内自动恢复）"]}
    if action == "sick_off":
        user["sickUntil"] = 0
        return {"applied": True, "delta": 0, "reasons": ["生病状态已结束"]}
    if action == "perf_after":
        user["perfAfterUntil"] = end_of_bj_day(now_ms / 1000.0)
        return {"applied": True, "delta": 0, "reasons": ["演出后状态已记录：今天内每次加分额外 +1"]}
    if action == "exposed_on":
        user["exposedUntil"] = now_ms + EXPOSED_MS
        return {"applied": True, "delta": 0, "reasons": ["已标记：短暂被戳穿状态（仅 3 级及以上能察觉）"]}
    if action == "exposed_off":
        user["exposedUntil"] = 0
        return {"applied": True, "delta": 0, "reasons": ["被戳穿状态已结束"]}
    return {**base, "reasons": ["未知特殊动作：%s" % action]}


def summarize(user, now_ms=None):
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    _roll_day(user, now_ms)
    lv = int(user.get("level") or 0)
    info = level_info(lv)
    eff = clamp_score(int(user.get("score") or 0) + (5 if now_ms < float(user.get("sickUntil") or 0) else 0))
    return {
        "uid": "", "level": lv, "name": info["name"], "score": user["score"],
        "effectiveScore": eff, "min": info["min"], "max": info["max"],
        "toNext": (info["nextMin"] - eff) if info["nextMin"] is not None else None,
        "gainUsed": user["gainUsed"], "gainCap": daily_gain_cap(lv),
        "inCooldown": now_ms < float(user.get("lastDeductUntil") or 0),
        "sick": now_ms < float(user.get("sickUntil") or 0),
        "perfAfter": now_ms < float(user.get("perfAfterUntil") or 0),
        "exposed": now_ms < float(user.get("exposedUntil") or 0),
        "history": list(user.get("history") or [])[-5:],
    }


def prompt_section(uid):
    """返回给机器人提示词用的当前等级语气与边界说明（绝不要在回复里提分数/等级/系统）。"""
    state = load_state()
    with _LOCK:
        user = state["users"].get(str(uid or ""))
        if not user:
            return ""
        s = summarize(user)
        lv = s["level"]
        respect, breach = BOUNDARY_BY_LEVEL.get(lv, BOUNDARY_BY_LEVEL[0])
        extra = []
        if s["sick"]:
            extra.append("生病中：距离感下降、会黏人")
        if s["perfAfter"]:
            extra.append("刚演出完：对观众温柔")
        if s["exposed"]:
            extra.append("刚被戳穿：短暂破防（3 级以上才看得出）")
        return (
            "【好感度·按此自然调整亲疏（绝不要在回复里提分数/等级/系统）】\n"
            "语气与主动程度：%s\n"
            "当前等级下值得加分的是「%s」；可能越界的是「%s」。%s"
            % (ATTITUDES.get(lv, ATTITUDES[0]), respect, breach,
               ("\n［%s］" % "；".join(extra)) if extra else "")
        )


def get_status(uid, chat_key=""):
    """给控制台/其它插件查询某人好感度摘要。"""
    state = load_state()
    with _LOCK:
        user = ensure_user(state, chat_key, uid)
        if not user:
            return None
        s = summarize(user)
        s["uid"] = str(uid)
        return s


def apply_manual(uid, chat_key="", delta=None, score=None, level=None):
    """手动调整好感度（加减分 / 设分 / 设等级，优先级 level > score > delta）。"""
    state = load_state()
    with _LOCK:
        user = ensure_user(state, chat_key, uid)
        if not user:
            return {"ok": False, "error": "缺少 uid"}
        now_ms = int(time.time() * 1000)
        before = int(user.get("score") or 0)
        if level is not None and level != "":
            lv = max(0, min(5, int(level)))
            user["score"] = LEVELS[lv][2]
            user["level"] = lv
            mode = "设为 Lv%d %s（分数=%d）" % (lv, LEVELS[lv][1], user["score"])
        elif score is not None and score != "":
            user["score"] = clamp_score(score)
            user["level"] = level_of(user["score"])
            mode = "设分为 %d" % user["score"]
        elif delta is not None and delta != "":
            user["score"] = clamp_score(before + int(delta))
            user["level"] = level_of(user["score"])
            mode = "手动 %+d" % int(delta)
        else:
            return {"ok": False, "error": "需要 delta / score / level 之一"}
        user["updatedAt"] = now_ms
        _push_history(user, {"at": now_ms, "event": "manual", "label": "手动调整（%s）" % mode,
                             "delta": user["score"] - before, "score": user["score"]})
        save_state(state)
        return {"ok": True, "mode": mode, "user": summarize(user)}


def _detect_signal(text):
    t = str(text or "")
    if not t or t.startswith("/") or "[文件" in t or "[合并转发" in t:
        return None
    up = [w for w in UP_WORDS if w in t]
    if up:
        return ("up", 1, "chat", "自然善意互动")
    down = [w for w in DOWN_WORDS if w in t]
    if down:
        return ("down", 1, "dismiss", "敷衍/冒犯")
    return None


def on_load(bot, config=None):
    """运行插件加载入口：初始化存档目录，不联网、不卡主流程。"""
    global _CONFIG
    _CONFIG = dict(config or {})
    try:
        d = _data_dir()
        os.makedirs(d, exist_ok=True)
        state = load_state()
        save_state(state)
    except Exception:
        pass


async def on_message(message, text, group_id, sender, is_group):
    """每条消息都调用，不阻断主流程：维护按人全局好感度、惰性 7 天规则与轻量互动信号。"""
    uid = str(sender or "").strip()
    if not uid or not uid.isdigit():
        return
    try:
        now_ms = int(time.time() * 1000)
        state = load_state()
        with _LOCK:
            user = ensure_user(state, group_id or ("private:" + uid), uid)
            if user is None:
                return
            idle = apply_idle_rules(user, now_ms)
            touch_interaction(user, now_ms)
            sig = _detect_signal(text)
            res = None
            if sig:
                fingerprint = hashlib.sha1(("%s|%s|%s" % (uid, str(text or "")[:80], day_key(now_ms / 1000.0))).encode("utf-8")).hexdigest()
                recent = state.setdefault("recent", {})
                if recent.get(fingerprint, 0) < now_ms - 60000:
                    res = apply_impression(user, sig[0], sig[1], sig[2], now_ms=now_ms)
                    if res.get("applied"):
                        _push_history(user, {"at": now_ms, "event": "passive", "label": sig[3],
                                             "delta": res["delta"], "score": user["score"]})
                    recent[fingerprint] = now_ms
                    if len(recent) > 300:
                        for k in list(recent.keys())[:100]:
                            recent.pop(k, None)
            save_state(state)
    except Exception:
        pass
