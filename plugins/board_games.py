"""群友棋局：五子棋 / 井字棋 / 四子棋 / 黑白棋 / 中国象棋 / 斗兽棋，支持人机与群友对战，每步发文字棋盘"""

import json
import os
import random
import re
import time

PLUGIN_NAME = "board_games"

GAME_DEFS = {
    "gomoku":   {"name": "五子棋", "help": "H8（列 A-O，行 1-15）"},
    "ttt":      {"name": "井字棋", "help": "A1（列 A-C，行 1-3）"},
    "connect4": {"name": "四子棋", "help": "D（列 A-G，棋子落到该列最底下）"},
    "reversi":  {"name": "黑白棋", "help": "D3（列 A-H，行 1-8）"},
    "xiangqi":  {"name": "中国象棋", "help": "A1A3（起点→终点，列 A-I，行 1-10）"},
    "jungle":   {"name": "斗兽棋", "help": "A1A3（起点→终点，列 A-G，行 1-9）"},
}

TRIGGER_WORDS = ("下棋", "来一盘", "来下棋", "对弈", "下盘棋", "棋局")
JOIN_RE = re.compile(r"(加入|报名|我来|加我|参战|算我|带我|\+1|＋1)")
CONTROL_RE = re.compile(r"^(认输|投降|结束|取消|退出|不玩了|重开|帮助|规则|怎么下|状态|棋局)(吧|了)?[。！!？?]?$")

_LOCK = None
_DATA_DIR = None
_STATE_FILE = None
_GAMES = None


def _init():
    global _LOCK, _DATA_DIR, _STATE_FILE, _GAMES
    if _LOCK is not None:
        return
    import threading
    _LOCK = threading.RLock()
    _DATA_DIR = os.environ.get("BOARD_GAMES_DATA_DIR") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd(),
        "board_games_data",
    )
    _STATE_FILE = os.path.join(_DATA_DIR, "games.json")
    _GAMES = {}
    try:
        if os.path.isfile(_STATE_FILE):
            with open(_STATE_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                g = raw.get("games")
                if isinstance(g, dict):
                    _GAMES = g
    except Exception:
        pass


def _save():
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        tmp = _STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"games": _GAMES, "savedAt": time.time()}, f, ensure_ascii=False)
        os.replace(tmp, _STATE_FILE)
    except Exception:
        pass


def _chat_key(ctx):
    return str(getattr(ctx, "group_id", "") or getattr(ctx, "sender", "") or "default")


def _sender(ctx):
    return str(getattr(ctx, "sender", "") or "群友")


def col_letter(c):
    return chr(ord("A") + c)


def coord_str(row, col):
    return "%s%d" % (col_letter(col), row + 1)


# ───────────────────────────── 各棋种规则 ─────────────────────────────

def new_board(kind):
    if kind == "gomoku":
        return [0] * 225
    if kind == "ttt":
        return [0] * 9
    if kind == "connect4":
        return [0] * 42
    if kind == "reversi":
        b = [0] * 64
        b[3 + 3 * 8] = 2; b[4 + 4 * 8] = 2
        b[4 + 3 * 8] = 1; b[3 + 4 * 8] = 1
        return b
    if kind == "xiangqi":
        # 0 空；黑方(上方,row0..4)用负数，红方(下方,row5..9)用正数
        # 1帅/将 2仕/士 3相/象 4马 5车 6炮 7兵/卒
        row0 = [-5, -4, -3, -2, -1, -2, -3, -4, -5]
        row2 = [0, -6, 0, 0, 0, 0, 0, -6, 0]
        row3 = [-7, 0, -7, 0, -7, 0, -7, 0, -7]
        row6 = [7, 0, 7, 0, 7, 0, 7, 0, 7]
        row7 = [0, 6, 0, 0, 0, 0, 0, 6, 0]
        row9 = [5, 4, 3, 2, 1, 2, 3, 4, 5]
        b = [0] * 90
        for i, v in enumerate(row0): b[i] = v
        for i, v in enumerate(row2): b[16 + i] = v
        for i, v in enumerate(row3): b[24 + i] = v
        for i, v in enumerate(row6): b[54 + i] = v
        for i, v in enumerate(row7): b[56 + i] = v
        for i, v in enumerate(row9): b[81 + i] = v
        return b
    if kind == "jungle":
        # 7列×9行；鼠1 猫2 狗3 狼4 豹5 虎6 狮7 象8；正数=红方(下)，负数=黑方(上)
        top = [-7, -6, -5, -4, -3, -2, -1]
        bot = [1, 2, 3, 4, 5, 6, 7]
        b = [0] * 63
        for i, v in enumerate(top): b[i] = v
        b[1 * 7 + 1] = -8
        b[7 * 7 + 5] = 8
        for i, v in enumerate(bot): b[8 * 7 + i] = v
        return b
    raise ValueError("未知棋种")


def dims(kind):
    return {
        "gomoku": (15, 15), "ttt": (3, 3), "connect4": (6, 7),
        "reversi": (8, 8), "xiangqi": (10, 9), "jungle": (9, 7),
    }[kind]


def _lines(board, rows, cols):
    for r in range(rows):
        yield [(r, c) for c in range(cols)]
    for c in range(cols):
        yield [(r, c) for r in range(rows)]
    for r in range(rows):
        for c in range(cols):
            if r + 4 < rows and c + 4 < cols:
                yield [(r + i, c + i) for i in range(5)]
            if r + 4 < rows and c - 4 >= 0:
                yield [(r + i, c - i) for i in range(5)]


def check_win(board, kind, side):
    rows, cols = dims(kind)
    if kind == "gomoku":
        length = 5
        dirs = [(0, 1), (1, 0), (1, 1), (1, -1)]
        for r in range(rows):
            for c in range(cols):
                if board[r * cols + c] != side:
                    continue
                for dr, dc in dirs:
                    n = 1
                    rr, cc = r + dr, c + dc
                    while 0 <= rr < rows and 0 <= cc < cols and board[rr * cols + cc] == side:
                        n += 1; rr += dr; cc += dc
                    if n >= length:
                        return True
        return False
    if kind in ("ttt", "connect4"):
        length = 3 if kind == "ttt" else 4
        dirs = [(0, 1), (1, 0), (1, 1), (1, -1)]
        for r in range(rows):
            for c in range(cols):
                if board[r * cols + c] != side:
                    continue
                for dr, dc in dirs:
                    n = 0
                    rr, cc = r, c
                    while 0 <= rr < rows and 0 <= cc < cols and board[rr * cols + cc] == side:
                        n += 1; rr += dr; cc += dc
                    if n >= length:
                        return True
        return False
    if kind == "reversi":
        return sum(1 for x in board if x == side) > sum(1 for x in board if x == 3 - side)
    if kind == "xiangqi":
        return not any(x == (1 if side == -1 else -1) for x in board)
    if kind == "jungle":
        return not any(x == (-side) for x in board)
    return False


def legal_moves(board, kind, side):
    rows, cols = dims(kind)
    out = []
    if kind == "gomoku" or kind == "ttt":
        out = [(r, c) for r in range(rows) for c in range(cols) if board[r * cols + c] == 0]
    elif kind == "connect4":
        out = [(r, c) for c in range(cols) for r in range(rows - 1, -1, -1) if board[r * cols + c] == 0]
    elif kind == "reversi":
        dirs = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
        opp = 3 - side
        for r in range(rows):
            for c in range(cols):
                if board[r * cols + c] != 0:
                    continue
                ok = False
                for dr, dc in dirs:
                    rr, cc, cnt = r + dr, c + dc, 0
                    while 0 <= rr < rows and 0 <= cc < cols and board[rr * cols + cc] == opp:
                        cnt += 1; rr += dr; cc += dc
                    if cnt and 0 <= rr < rows and 0 <= cc < cols and board[rr * cols + cc] == side:
                        ok = True; break
                if ok:
                    out.append((r, c))
    elif kind == "xiangqi":
        out = _xiangqi_moves(board, side)
    elif kind == "jungle":
        out = _jungle_moves(board, side)
    return out


def _xq_pos(board, side):
    rows, cols = dims("xiangqi")
    king = 1 if side > 0 else -1
    for r in range(rows):
        for c in range(cols):
            if board[r * cols + c] == king:
                return (r, c)
    return None


def _xiangqi_piece_moves(board, r, c, side):
    rows, cols = dims("xiangqi")
    v = board[r * cols + c]
    p = abs(v)
    own = (v > 0) == (side > 0)
    res = []
    enemy_sign = -1 if side > 0 else 1

    def add(rr, cc):
        if 0 <= rr < rows and 0 <= cc < cols:
            tv = board[rr * cols + cc]
            if tv == 0 or (tv > 0) == (enemy_sign > 0):
                res.append((rr, cc))

    if p == 1:  # 帅/将 九宫
        lo, hi = (7, 9) if side > 0 else (0, 2)
        for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            rr, cc = r + dr, c + dc
            if lo <= rr <= hi and 3 <= cc <= 5:
                add(rr, cc)
    elif p == 2:  # 仕/士 斜一步
        lo, hi = (7, 9) if side > 0 else (0, 2)
        for dr, dc in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            rr, cc = r + dr, c + dc
            if lo <= rr <= hi and 3 <= cc <= 5:
                add(rr, cc)
    elif p == 3:  # 相/象 田字，不过河
        lo, hi = (5, 9) if side > 0 else (0, 4)
        for dr, dc in ((2, 2), (2, -2), (-2, 2), (-2, -2)):
            rr, cc = r + dr, c + dc
            er, ec = r + dr // 2, c + dc // 2
            if lo <= rr <= hi and 0 <= cc < cols and board[er * cols + ec] == 0:
                add(rr, cc)
    elif p == 4:  # 马 日字，蹩马腿
        steps = [(2, 1, 1, 0), (2, -1, 1, 0), (-2, 1, -1, 0), (-2, -1, -1, 0),
                 (1, 2, 0, 1), (-1, 2, 0, 1), (1, -2, 0, -1), (-1, -2, 0, -1)]
        for dr, dc, br, bc in steps:
            rr, cc = r + dr, c + dc
            if 0 <= rr < rows and 0 <= cc < cols and board[(r + br) * cols + (c + bc)] == 0:
                add(rr, cc)
    elif p == 5:  # 车
        for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            rr, cc = r + dr, c + dc
            while 0 <= rr < rows and 0 <= cc < cols:
                tv = board[rr * cols + cc]
                if tv != 0:
                    if (tv > 0) != own:
                        res.append((rr, cc))
                    break
                res.append((rr, cc))
                rr += dr; cc += dc
    elif p == 6:  # 炮
        for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            rr, cc, screen = r + dr, c + dc, False
            while 0 <= rr < rows and 0 <= cc < cols:
                tv = board[rr * cols + cc]
                if screen:
                    if tv != 0:
                        if (tv > 0) != own:
                            res.append((rr, cc))
                        break
                elif tv != 0:
                    screen = True
                else:
                    res.append((rr, cc))
                rr += dr; cc += dc
    elif p == 7:  # 兵/卒
        fwd = 1 if side > 0 else -1
        rr = r + fwd
        if 0 <= rr < rows:
            add(rr, c)
        crossed = (r >= 5) if side > 0 else (r <= 4)
        if crossed:
            for dc in (-1, 1):
                add(r, c + dc)
    return res


def _xiangqi_moves(board, side):
    rows, cols = dims("xiangqi")
    out = []
    for r in range(rows):
        for c in range(cols):
            v = board[r * cols + c]
            if v == 0 or (v > 0) != (side > 0):
                continue
            for (rr, cc) in _xiangqi_piece_moves(board, r, c, side):
                if (rr, cc) == _xq_pos(board, -side):
                    continue  # 不能直接吃将/帅，以困毙判胜
                nb = list(board)
                nb[r * cols + c] = 0
                nb[rr * cols + cc] = v
                if _xq_pos(nb, side) is None:
                    continue  # 送将不允许
                out.append((r * cols + c, rr * cols + cc))
    return out


def _jungle_pos(board, side):
    for i, v in enumerate(board):
        if v == (7 if side > 0 else -7):
            return i
    return -1


def _jungle_water(r, c):
    return (r, c) in ((3, 1), (3, 2), (3, 4), (3, 5), (4, 1), (4, 2), (4, 4), (4, 5),
                      (5, 1), (5, 2), (5, 4), (5, 5))


def _jungle_moves(board, side):
    rows, cols = dims("jungle")
    out = []
    enemy_den = _jungle_pos(board, -side)
    for r in range(rows):
        for c in range(cols):
            v = board[r * cols + c]
            if v == 0 or (v > 0) != (side > 0):
                continue
            p = abs(v)
            fr = r * cols + c
            for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                rr, cc = r + dr, c + dc
                if not (0 <= rr < rows and 0 <= cc < cols):
                    continue
                tr = rr * cols + cc
                if tr == enemy_den:
                    out.append((fr, tr)); continue
                if _jungle_water(r, c):
                    # 在水里只能往岸上走
                    if _jungle_water(rr, cc):
                        continue
                tv = board[tr]
                if tv != 0 and (tv > 0) == (side > 0):
                    continue
                if tv != 0:
                    ep = abs(tv)
                    if p == 1 and ep == 8:
                        pass  # 鼠吃象
                    elif ep == 1 and p == 8:
                        continue  # 象不能吃鼠
                    elif p < ep:
                        continue
                out.append((fr, tr))
            # 狮虎跳河（仅陆地上、沿直线跨过整片水域）
            if p in (6, 7) and not _jungle_water(r, c):
                for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                    rr, cc, jumped = r, c, False
                    while 0 <= rr < rows and 0 <= cc < cols:
                        rr += dr; cc += dc
                        if not (0 <= rr < rows and 0 <= cc < cols):
                            break
                        if _jungle_water(rr, cc):
                            jumped = True
                            continue
                        if jumped:
                            tr = rr * cols + cc
                            tv = board[tr]
                            if tv == 0 or (tv > 0) != (side > 0):
                                if tv == 0 or abs(tv) <= p:
                                    out.append((fr, tr))
                            break
    return out


# ───────────────────────────── 落子与走子 ─────────────────────────────

def apply_move(game, side, move):
    """move: (r,c) 或 (from_idx,to_idx)；返回 (ok, note, winner_or_None)"""
    kind = game["type"]
    board = game["board"]
    rows, cols = dims(kind)
    if game["turn"] != side:
        return False, "还没轮到你", None

    if kind in ("gomoku", "ttt"):
        r, c = move
        if not (0 <= r < rows and 0 <= c < cols) or board[r * cols + c] != 0:
            return False, "这个位置不能落子", None
        board[r * cols + c] = side
        note = "落子 %s" % coord_str(r, c)
    elif kind == "connect4":
        r, c = move
        if not (0 <= c < cols):
            return False, "列号要在 A~G 之间", None
        dest = None
        for rr in range(rows - 1, -1, -1):
            if board[rr * cols + c] == 0:
                dest = rr; break
        if dest is None:
            return False, "这一列满了，换一列", None
        board[dest * cols + c] = side
        note = "落到 %s" % coord_str(dest, c)
    elif kind == "reversi":
        r, c = move
        if (r, c) not in legal_moves(board, kind, side):
            return False, "这里不能下（黑白棋必须能夹住对方棋子）", None
        dirs = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
        opp = 3 - side
        board[r * cols + c] = side
        flips = 0
        for dr, dc in dirs:
            path = []
            rr, cc = r + dr, c + dc
            while 0 <= rr < rows and 0 <= cc < cols and board[rr * cols + cc] == opp:
                path.append(rr * cols + cc); rr += dr; cc += dc
            if path and 0 <= rr < rows and 0 <= cc < cols and board[rr * cols + cc] == side:
                for idx in path:
                    board[idx] = side
                flips += len(path)
        note = "落子 %s，翻转 %d 子" % (coord_str(r, c), flips)
    elif kind in ("xiangqi", "jungle"):
        fr, tr = move
        if (fr, tr) not in legal_moves(board, kind, side):
            return False, "这步不合法（或会造成自己被将军）", None
        moving = board[fr]
        captured = board[tr]
        board[tr] = moving
        board[fr] = 0
        src = "%s%d" % (col_letter(fr % cols), fr // cols + 1)
        dst = "%s%d" % (col_letter(tr % cols), tr // cols + 1)
        note = "%s→%s" % (src, dst)
        if captured:
            note += "，吃掉对方棋子"

    game["ply"] = int(game.get("ply") or 0) + 1
    game["turn"] = 3 - side if kind in ("gomoku", "ttt", "connect4", "reversi") else -side
    game["last"] = note

    # 黑白棋：对方无合法位置时连续 PASS；双方都无则终局
    if kind == "reversi":
        if not legal_moves(board, kind, game["turn"]):
            if not legal_moves(board, kind, side):
                game["winner"] = "draw" if sum(1 for x in board if x == 1) == sum(1 for x in board if x == 2) else (1 if sum(1 for x in board if x == 1) > sum(1 for x in board if x == 2) else 2)
                game["phase"] = "finished"
                return True, note + "（双方无处可下，终局）", game["winner"]
            game["turn"] = side
            note += "（对方无处可下，连走一步）"

    if check_win(board, kind, side):
        game["winner"] = side
        game["phase"] = "finished"
        return True, note, side
    if not legal_moves(board, kind, game["turn"]):
        game["winner"] = "draw"
        game["phase"] = "finished"
        return True, note + "（无处可走，和棋）", "draw"
    if game["ply"] >= 400:
        game["winner"] = "draw"
        game["phase"] = "finished"
        return True, note + "（步数上限，和棋）", "draw"
    return True, note, None


def parse_move(game, text):
    """把用户输入的坐标转成 move，失败返回 (None, 原因)"""
    kind = game["type"]
    rows, cols = dims(kind)
    t = str(text or "").strip().upper().replace(" ", "").replace(",", "")
    m = re.match(r"^([A-Z])(\d{1,2})$", t)
    if kind in ("gomoku", "ttt", "connect4", "reversi"):
        if kind == "connect4" and re.match(r"^[A-G]$", t):
            return (0, ord(t) - 65), ""
        if not m:
            return None, "坐标格式不对，例如 %s" % GAME_DEFS[kind]["help"]
        c, r = ord(m.group(1)) - 65, int(m.group(2)) - 1
        if not (0 <= r < rows and 0 <= c < cols):
            return None, "坐标超出棋盘范围（A-%s，1-%d）" % (col_letter(cols - 1), rows)
        return (r, c), ""
    m = re.match(r"^([A-Z])(\d{1,2})([A-Z])(\d{1,2})$", t)
    if not m:
        return None, "请按「起点+终点」输入，例如 %s" % GAME_DEFS[kind]["help"]
    c1, r1, c2, r2 = ord(m.group(1)) - 65, int(m.group(2)) - 1, ord(m.group(3)) - 65, int(m.group(4)) - 1
    if not (0 <= r1 < rows and 0 <= c1 < cols and 0 <= r2 < rows and 0 <= c2 < cols):
        return None, "坐标超出棋盘范围"
    return (r1 * cols + c1, r2 * cols + c2), ""


# ───────────────────────────── 机器人走子 ─────────────────────────────

def choose_bot_move(game, side):
    kind = game["type"]
    board = game["board"]
    rows, cols = dims(kind)
    moves = legal_moves(board, kind, side)
    if not moves:
        return None

    if kind in ("gomoku", "ttt"):
        length = 5 if kind == "gomoku" else 3
        opp = 3 - side

        def line_score(r, c, who):
            total = 0
            for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
                cnt, open_ends = 1, 0
                for sgn in (-1, 1):
                    rr, cc = r + dr * sgn, c + dc * sgn
                    k = 0
                    while 0 <= rr < rows and 0 <= cc < cols and board[rr * cols + cc] == who:
                        k += 1; rr += dr * sgn; cc += dc * sgn
                    cnt += k
                    if 0 <= rr < rows and 0 <= cc < cols and board[rr * cols + cc] == 0:
                        open_ends += 1
                if cnt >= length:
                    total += 1000000
                elif open_ends == 2:
                    total += (10 ** max(1, cnt))
                elif open_ends == 1:
                    total += (10 ** max(1, cnt)) // 3
            return total

        best, best_s = None, -1
        for (r, c) in moves:
            s = line_score(r, c, side) * 1.1 + line_score(r, c, opp)
            if abs(r - rows // 2) + abs(c - cols // 2) <= 2:
                s += 3
            s += random.random() * 0.5
            if s > best_s:
                best, best_s = (r, c), s
        return best

    if kind == "connect4":
        # 优先能直接连四 / 堵对方连四，再居中
        opp = 3 - side
        for who in (side, opp):
            for (r, c) in moves:
                nb = list(board); nb[r * cols + c] = who
                if check_win(nb, kind, who):
                    return (r, c)
        return min(moves, key=lambda mv: abs(mv[1] - cols // 2) + random.random() * 0.1)

    if kind == "reversi":
        # 贪心翻转数 + 角落加权
        def flip_count(mv):
            r, c = mv
            opp = 3 - side
            cnt = 0
            for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                rr, cc, k = r + dr, c + dc, 0
                while 0 <= rr < rows and 0 <= cc < cols and board[rr * cols + cc] == opp:
                    k += 1; rr += dr; cc += dc
                if k and 0 <= rr < rows and 0 <= cc < cols and board[rr * cols + cc] == side:
                    cnt += k
            return cnt
        return max(moves, key=lambda mv: flip_count(mv) + (12 if mv in ((0, 0), (0, 7), (7, 0), (7, 7)) else 0) + random.random())

    # 象棋 / 斗兽棋：吃子加分 + 中心靠近 + 随机
    val = {1: 10000, 2: 220, 3: 220, 4: 450, 5: 1000, 6: 500, 7: 100, 8: 900}

    def score(mv):
        fr, tr = mv
        gain = val.get(abs(board[tr]), 0) * 2
        sgn = 1 if side > 0 else -1
        tr_r, tr_c = tr // cols, tr % cols
        center = -(abs(tr_r - rows / 2) + abs(tr_c - cols / 2)) * 2
        return gain + center + random.random() * 25 + (sgn * tr_r * 0.1)

    best, bs = None, -1e18
    for mv in moves:
        s = score(mv)
        if s > bs:
            best, bs = mv, s
    return best


# ───────────────────────────── 棋盘文本渲染 ─────────────────────────────

def render_board(game):
    kind = game["type"]
    board = game["board"]
    rows, cols = dims(kind)
    title = "%s · 第 %d 手" % (GAME_DEFS[kind]["name"], int(game.get("ply") or 0))
    head = ["    " + " ".join(col_letter(c) for c in range(cols))]

    if kind == "connect4":
        sym = {0: "·", 1: "●", 2: "○"}
        body = []
        for r in range(rows):
            body.append("%2d  " % (r + 1) + " ".join(sym.get(board[r * cols + c], "?") for c in range(cols)))
        return "\n".join([title] + head + body + ["红● / 黄○，报列字母落子"])

    if kind == "gomoku" or kind == "ttt":
        sym = {0: "·", 1: "●", 2: "○"}
        body = []
        for r in range(rows):
            body.append("%2d  " % (r + 1) + " ".join(sym.get(board[r * cols + c], "?") for c in range(cols)))
        return "\n".join([title] + head + body)

    if kind == "reversi":
        sym = {0: "·", 1: "●", 2: "○"}
        body = []
        for r in range(rows):
            body.append("%2d  " % (r + 1) + " ".join(sym.get(board[r * cols + c], "?") for c in range(cols)))
        n1 = sum(1 for x in board if x == 1); n2 = sum(1 for x in board if x == 2)
        return "\n".join([title] + head + body + ["● %d : ○ %d（%s）" % (n1, n2, GAME_DEFS[kind]["help"])])

    if kind == "xiangqi":
        names = {1: "帅", 2: "仕", 3: "相", 4: "马", 5: "车", 6: "炮", 7: "兵",
                 -1: "将", -2: "士", -3: "象", -4: "马", -5: "车", -6: "炮", -7: "卒"}
        body = []
        for r in range(rows):
            body.append("%2d  " % (r + 1) + " ".join(names.get(board[r * cols + c], "·") for c in range(cols)))
        return "\n".join([title] + head + body + ["红方先行，报「起点+终点」如 A1A3"])

    if kind == "jungle":
        names = {1: "鼠", 2: "猫", 3: "狗", 4: "狼", 5: "豹", 6: "虎", 7: "狮", 8: "象",
                 -1: "鼠", -2: "猫", -3: "狗", -4: "狼", -5: "豹", -6: "虎", -7: "狮", -8: "象"}
        body = []
        for r in range(rows):
            line = []
            for c in range(cols):
                v = board[r * cols + c]
                if v == 0:
                    line.append("≈" if _jungle_water(r, c) else "·")
                else:
                    line.append(names.get(v, "?"))
            body.append("%2d  " % (r + 1) + " ".join(line))
        return "\n".join([title] + head + body + ["鼠吃象、象不吃鼠；≈ 为河；报「起点+终点」如 A1A3"])

    return title


def _side_name(game, side):
    if game.get("mode") == "bot":
        return "机器人" if side == game["bot_side"] else game.get("initiator_name", "发起人")
    return game.get("players", {}).get(str(side), "群友")


def _status_text(game):
    kind = game["type"]
    if game.get("phase") == "finished":
        w = game.get("winner")
        if w == "draw":
            return "本局和棋。"
        return "本局结束，%s 获胜！" % _side_name(game, w)
    cur = game["turn"]
    return "轮到 %s（%s）走子。%s" % (_side_name(game, cur),
                                   "红/先手" if (cur == 1 or cur == -1) else "黑/后手",
                                   GAME_DEFS[kind]["help"])


def _start_game(chat_key, kind, mode, initiator, opponent=None):
    _init()
    side = 1 if kind in ("gomoku", "ttt", "connect4", "reversi") else -1
    other = 3 - side if kind in ("gomoku", "ttt", "connect4", "reversi") else 1
    first = random.choice([side, other])
    g = {
        "type": kind, "mode": mode, "phase": "playing",
        "board": new_board(kind), "turn": first, "ply": 0,
        "initiator": initiator, "initiator_name": initiator,
        "players": {str(side): initiator, str(other): opponent or "机器人"},
        "bot_side": other if mode == "bot" else None,
        "winner": None, "last": "", "updatedAt": time.time(),
    }
    with _LOCK:
        _GAMES[chat_key] = g
        _save()
    return g


def _bot_turn(chat_key):
    """若当前轮到机器人，自动走子并返回追加文本；最多连走 3 步防死循环。"""
    _init()
    extra = []
    for _ in range(3):
        with _LOCK:
            g = _GAMES.get(chat_key)
            if not g or g.get("phase") != "playing" or g.get("mode") != "bot":
                break
            if g["turn"] != g["bot_side"]:
                break
            mv = choose_bot_move(g, g["bot_side"])
            if mv is None:
                break
            ok, note, win = apply_move(g, g["bot_side"], mv)
            g["updatedAt"] = time.time()
            _save()
        if not ok:
            break
        extra.append("机器人 %s" % note)
        if win is not None:
            break
    return extra


async def _handle(ctx):
    _init()
    raw = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in raw[1:] if a) if isinstance(raw, (list, tuple)) else str(raw)
    tail = tail.strip()
    text = str(getattr(ctx, "text", "") or "").strip()
    if not tail and text:
        for w in TRIGGER_WORDS:
            if text.startswith(w):
                tail = text[len(w):].strip()
                break
    ck = _chat_key(ctx)
    uid = _sender(ctx)

    # 清理过期棋局（默认 30 分钟）
    with _LOCK:
        expired = [k for k, g in _GAMES.items() if time.time() - float(g.get("updatedAt") or 0) > 1800]
        for k in expired:
            _GAMES.pop(k, None)
        if expired:
            _save()
        game = _GAMES.get(ck)

    if tail in ("帮助", "规则", "怎么下"):
        return await ctx.reply(
            "【群友棋局】支持：五子棋 / 井字棋 / 四子棋 / 黑白棋 / 中国象棋 / 斗兽棋\n"
            "开局：/下棋 棋种（人机）或 /下棋 棋种 双人\n"
            "走子：/落子 坐标；加入：/加入；认输：/认输；查看：/棋局\n"
            "坐标例：五子棋 H8、四子棋 D、中国象棋 A1A3、斗兽棋 A1A3"
        )

    if tail in ("状态", "棋局", "棋盘") or not tail:
        if not game:
            return await ctx.reply("当前没有进行中的棋局。发「/下棋 五子棋」开局，发「/下棋 帮助」看全部棋种。")
        return await ctx.reply(render_board(game) + "\n" + _status_text(game))

    # 开局：/下棋 棋种 [双人|人机]
    m = re.match(r"^(?:(\d+)\s*)?([^\s]+)\s*(双人|群友|人机|机器人)?$", tail)
    if m and (game is None or tail.startswith(("下棋", "来一盘", "来下棋", "对弈", "下盘棋", "重开", "新一局")) or str(raw[0] or "").startswith("/下棋")):
        choice = (m.group(2) or "").strip().lower()
        aliases = {
            "1": "gomoku", "五子棋": "gomoku", "gomoku": "gomoku",
            "2": "ttt", "井字棋": "ttt", "ttt": "ttt",
            "3": "connect4", "四子棋": "connect4", "connect4": "connect4",
            "4": "reversi", "黑白棋": "reversi", "reversi": "reversi",
            "5": "xiangqi", "中国象棋": "xiangqi", "象棋": "xiangqi", "xiangqi": "xiangqi",
            "6": "jungle", "斗兽棋": "jungle", "jungle": "jungle",
        }
        kind = aliases.get(choice)
        if not kind:
            lines = ["请选择棋种（发编号或名字）："] + [
                "%d. %s" % (i + 1, GAME_DEFS[k]["name"]) for i, k in enumerate(GAME_DEFS)
            ]
            lines.append("例：/下棋 五子棋 人机  或  /下棋 5 双人")
            return await ctx.reply("\n".join(lines))
        mode = "human" if (m.group(3) or "") in ("双人", "群友") else "bot"
        g = _start_game(ck, kind, mode, uid)
        out = [render_board(g), _status_text(g), "玩法：%s" % GAME_DEFS[kind]["help"]]
        if mode == "human":
            out.append("另一位群友发「/加入」即可参战。")
        extra = _bot_turn(ck)
        if extra:
            out.extend(extra)
            with _LOCK:
                g = _GAMES.get(ck)
            if g:
                out.append(render_board(g)); out.append(_status_text(g))
        return await ctx.reply("\n".join(out))

    if not game:
        return await ctx.reply("还没有棋局。发「/下棋 五子棋」开局，或「/下棋 帮助」看玩法。")

    # 加入双人对战
    if JOIN_RE.search(tail):
        if game.get("mode") != "human":
            return await ctx.reply("当前是人机局。发「/下棋 %s 双人」可开群友对战。" % game["type"])
        for side, who in game.get("players", {}).items():
            if who == uid:
                return await ctx.reply("你已经在棋局里了。")
            if who == "机器人" or not who:
                game["players"][str(side)] = uid
                with _LOCK:
                    _save()
                return await ctx.reply("%s 已加入，执%s。%s" % (uid, "先手" if int(side) in (1, -1) else "后手", _status_text(game)))
        return await ctx.reply("这局已有两位玩家，等这局结束后再开新局吧。")

    if tail in ("认输", "投降", "我认输"):
        mine = None
        for side, who in game.get("players", {}).items():
            if who == uid:
                mine = int(side); break
        if mine is None:
            return await ctx.reply("你不是这局的玩家。")
        with _LOCK:
            game["winner"] = -mine
            game["phase"] = "finished"
            _save()
        return await ctx.reply("%s 认输，本局结束。" % uid)

    if tail in ("结束", "取消", "退出", "不玩了"):
        with _LOCK:
            _GAMES.pop(ck, None); _save()
        return await ctx.reply("已结束当前棋局。")

    # 走子
    mine = None
    for side, who in game.get("players", {}).items():
        if who == uid:
            mine = int(side); break
    if mine is None:
        if game.get("mode") == "human":
            return await ctx.reply("这局是 %s 和 %s 对战，发「/加入」才能参战。" % (
                game["players"].get(str(1 if game["type"] in ("gomoku", "ttt", "connect4", "reversi") else -1), "?") ,
                game["players"].get(str(2 if game["type"] in ("gomoku", "ttt", "connect4", "reversi") else 1), "?")))
        return await ctx.reply("这局是 %s 和机器人对战，发起人才能走子。" % game.get("initiator_name", "?"))

    mv, err = parse_move(game, tail)
    if err:
        return await ctx.reply(err)
    with _LOCK:
        ok, note, win = apply_move(game, mine, mv)
        if ok:
            game["updatedAt"] = time.time()
            _save()
    if not ok:
        return await ctx.reply(note)
    out = ["%s %s" % (uid, note)]
    if win is not None:
        out.append(render_board(game)); out.append(_status_text(game))
        return await ctx.reply("\n".join(out))
    if game.get("mode") == "bot":
        extra = _bot_turn(ck)
        out.extend(extra)
    with _LOCK:
        g = _GAMES.get(ck)
    if g:
        out.append(render_board(g)); out.append(_status_text(g))
    return await ctx.reply("\n".join(out))


COMMANDS = {
    "/下棋": _handle,
    "/落子": _handle,
    "/加入": _handle,
    "/认输": _handle,
    "/棋局": _handle,
    "/棋局帮助": _handle,
}
