"""内置纯 Python 强力五子棋 AI 引擎（开局库 + VCF 杀棋搜索 + 增量评估 + Alpha-Beta PV 剪枝）。

无需外接 Rapfi/Yixin 即可开箱即用；整合：
1. 15x15 标准开局定式库（8 重对称归一化，<1ms 秒出招）
2. 急迫战术优先判定（一步成五 / 冲四活四必防 / 己方活四双冲四 / 轻量 VCF 连续冲四杀 / 双活三必杀）
3. 增量维护活跃候选区 + 4 线增量缓存局面评估 + 置换表 PV 优先排序 + 杀手启发 + 严格超时控制
"""

from __future__ import annotations

import random
import time
from typing import Optional

from .engine_base import BLACK, EMPTY, WHITE, BaseEngine, EngineMove
from .opening_book import lookup_opening_move

# 棋型分值（攻防兼备）
SCORE_FIVE = 10_000_000
SCORE_LIVE_FOUR = 1_000_000
SCORE_RUSH_FOUR = 120_000
SCORE_LIVE_THREE = 80_000
SCORE_SLEEP_THREE = 8_000
SCORE_LIVE_TWO = 4_000
SCORE_SLEEP_TWO = 400
SCORE_ONE = 30

DIRECTIONS = ((1, 0), (0, 1), (1, 1), (1, -1))

# 单线 bitmask 评分缓存（键为 (length << 32) | mask，值为 (black_score, white_score)）
_LINE_SCORE_CACHE: dict[int, tuple[int, int]] = {}
_LINE_CACHE_MAX = 120_000


class _VcfTimeout(Exception):
    """VCF 内部时间/节点配额耗尽信号。"""


def _evaluate_line_pattern(count: int, open_ends: int, broken: bool = False) -> int:
    """根据连续子数与两端封堵情况返回棋型得分。"""
    if count >= 5:
        return SCORE_FIVE if not broken else SCORE_RUSH_FOUR
    if count == 4:
        if open_ends == 2:
            return SCORE_LIVE_FOUR if not broken else SCORE_RUSH_FOUR
        if open_ends == 1:
            return SCORE_RUSH_FOUR
        return 0
    if count == 3:
        if open_ends == 2:
            return int(SCORE_LIVE_THREE * (0.85 if broken else 1.0))
        if open_ends == 1:
            return SCORE_SLEEP_THREE
        return 0
    if count == 2:
        if open_ends == 2:
            return int(SCORE_LIVE_TWO * (0.8 if broken else 1.0))
        if open_ends == 1:
            return SCORE_SLEEP_TWO
        return 0
    if count == 1 and open_ends == 2:
        return SCORE_ONE
    return 0


def _eval_color_on_line(cells: list[int], length: int, color: int) -> int:
    """精确评估整条线上 color 方的棋型总分（含有效空间 >=5 判定与单空跳棋型）。"""
    opp = WHITE if color == BLACK else BLACK
    total = 0
    i = 0

    while i < length:
        if cells[i] == opp:
            i += 1
            continue
        seg_start = i
        while i < length and cells[i] != opp:
            i += 1
        seg_end = i
        seg_len = seg_end - seg_start
        if seg_len < 5:
            continue

        # 提取该无阻挡区段内的连续同色子段
        runs: list[tuple[int, int, int]] = []  # (start, end, base_score)
        j = seg_start
        while j < seg_end:
            if cells[j] != color:
                j += 1
                continue
            r_start = j
            while j < seg_end and cells[j] == color:
                j += 1
            r_end = j
            cnt = r_end - r_start
            if cnt >= 5:
                return SCORE_FIVE
            open_l = 1 if r_start > seg_start else 0
            open_r = 1 if r_end < seg_end else 0
            open_ends = open_l + open_r

            if cnt == 4:
                s = SCORE_LIVE_FOUR if open_ends == 2 else SCORE_RUSH_FOUR
            elif cnt == 3:
                s = SCORE_LIVE_THREE if (open_ends == 2 and seg_len >= 6) else SCORE_SLEEP_THREE
            elif cnt == 2:
                s = SCORE_LIVE_TWO if (open_ends == 2 and seg_len >= 6) else SCORE_SLEEP_TWO
            else:
                s = SCORE_ONE if (open_ends == 2 and seg_len >= 6) else 0

            runs.append((r_start, r_end, s))
            total += s

        # 检查仅隔 1 个空位的跳棋型（如 X_XXX, XX_XX, X_XX, X_X）
        num_runs = len(runs)
        if num_runs >= 2:
            for k in range(num_runs - 1):
                s1, e1, sc1 = runs[k]
                s2, e2, sc2 = runs[k + 1]
                if s2 == e1 + 1:
                    combined = (e1 - s1) + (e2 - s2)
                    open_l = 1 if s1 > seg_start else 0
                    open_r = 1 if e2 < seg_end else 0
                    if combined >= 4:
                        jump_sc = SCORE_RUSH_FOUR
                    elif combined == 3:
                        jump_sc = int(SCORE_LIVE_THREE * 0.85) if (open_l and open_r) else SCORE_SLEEP_THREE
                    elif combined == 2:
                        jump_sc = (
                            int(SCORE_LIVE_TWO * 0.8)
                            if (open_l and open_r and seg_len >= 6)
                            else SCORE_SLEEP_TWO
                        )
                    else:
                        jump_sc = 0
                    bonus = jump_sc - sc1 - sc2
                    if bonus > 0:
                        total += bonus

    return total


def _eval_line_mask(length: int, mask: int) -> tuple[int, int]:
    """根据整条线的 2-bit 位掩码返回 (黑方得分, 白方得分)，带全局缓存。"""
    if mask == 0:
        return 0, 0
    key = (length << 32) | mask
    cached = _LINE_SCORE_CACHE.get(key)
    if cached is not None:
        return cached

    cells = [(mask >> (idx * 2)) & 3 for idx in range(length)]
    b_sc = _eval_color_on_line(cells, length, BLACK)
    w_sc = _eval_color_on_line(cells, length, WHITE)
    res = (b_sc, w_sc)
    if len(_LINE_SCORE_CACHE) >= _LINE_CACHE_MAX:
        _LINE_SCORE_CACHE.clear()
    _LINE_SCORE_CACHE[key] = res
    return res


def _score_point_direction(
    board: list[list[int]],
    n: int,
    x: int,
    y: int,
    dx: int,
    dy: int,
    color: int,
) -> int:
    """评估在 (x, y) 落 color 子后，在 (dx, dy) 方向上的棋型分（含单空跳棋型）。"""
    cnt_pos = 0
    empty_pos = 0
    jump_pos = 0
    nx, ny = x + dx, y + dy
    while 0 <= nx < n and 0 <= ny < n and board[ny][nx] == color:
        cnt_pos += 1
        nx += dx
        ny += dy
    if 0 <= nx < n and 0 <= ny < n and board[ny][nx] == EMPTY:
        empty_pos = 1
        jx, jy = nx + dx, ny + dy
        while 0 <= jx < n and 0 <= jy < n and board[jy][jx] == color:
            jump_pos += 1
            jx += dx
            jy += dy
        jump_pos_open = 1 if (0 <= jx < n and 0 <= jy < n and board[jy][jx] == EMPTY) else 0
    else:
        jump_pos_open = 0

    cnt_neg = 0
    empty_neg = 0
    jump_neg = 0
    nx, ny = x - dx, y - dy
    while 0 <= nx < n and 0 <= ny < n and board[ny][nx] == color:
        cnt_neg += 1
        nx -= dx
        ny -= dy
    if 0 <= nx < n and 0 <= ny < n and board[ny][nx] == EMPTY:
        empty_neg = 1
        jx, jy = nx - dx, ny - dy
        while 0 <= jx < n and 0 <= jy < n and board[jy][jx] == color:
            jump_neg += 1
            jx -= dx
            jy -= dy
        jump_neg_open = 1 if (0 <= jx < n and 0 <= jy < n and board[jy][jx] == EMPTY) else 0
    else:
        jump_neg_open = 0

    base_cnt = 1 + cnt_pos + cnt_neg
    open_ends = empty_pos + empty_neg
    best = _evaluate_line_pattern(base_cnt, open_ends, broken=False)

    if jump_pos > 0:
        j_cnt = base_cnt + jump_pos
        j_open = empty_neg + jump_pos_open
        best = max(best, _evaluate_line_pattern(j_cnt, j_open, broken=True))
    if jump_neg > 0:
        j_cnt = base_cnt + jump_neg
        j_open = empty_pos + jump_neg_open
        best = max(best, _evaluate_line_pattern(j_cnt, j_open, broken=True))

    return best


def evaluate_move_heuristic(board: list[list[int]], x: int, y: int, color: int) -> int:
    """快速评估在 (x, y) 落子的单点攻防价值（保留外部兼容接口）。"""
    n = len(board)
    opp = WHITE if color == BLACK else BLACK
    atk = 0
    dfn = 0
    atk_fours = 0
    atk_threes = 0
    dfn_fours = 0
    dfn_threes = 0

    for dx, dy in DIRECTIONS:
        s_atk = _score_point_direction(board, n, x, y, dx, dy, color)
        s_dfn = _score_point_direction(board, n, x, y, dx, dy, opp)
        atk += s_atk
        dfn += s_dfn
        if s_atk >= SCORE_RUSH_FOUR:
            atk_fours += 1
        elif s_atk >= SCORE_LIVE_THREE * 0.8:
            atk_threes += 1
        if s_dfn >= SCORE_RUSH_FOUR:
            dfn_fours += 1
        elif s_dfn >= SCORE_LIVE_THREE * 0.8:
            dfn_threes += 1

    if atk_fours >= 2 or (atk_fours >= 1 and atk_threes >= 1):
        atk += SCORE_LIVE_FOUR
    elif atk_threes >= 2:
        atk += SCORE_LIVE_FOUR // 2

    if dfn_fours >= 2 or (dfn_fours >= 1 and dfn_threes >= 1):
        dfn += int(SCORE_LIVE_FOUR * 0.9)
    elif dfn_threes >= 2:
        dfn += SCORE_LIVE_FOUR // 3

    center = n // 2
    center_bonus = (center * 2 - abs(x - center) - abs(y - center)) * 4
    return int(atk * 1.12 + dfn + center_bonus)


def evaluate_board(board: list[list[int]], ai_color: int) -> int:
    """全盘静态局面评估（从 ai_color 视角，正数有利；保留外部兼容接口）。"""
    n = len(board)
    b_total = 0
    w_total = 0

    for r in range(n):
        row = board[r]
        b_total += _eval_color_on_line(row, n, BLACK)
        w_total += _eval_color_on_line(row, n, WHITE)

    for c in range(n):
        col = [board[r][c] for r in range(n)]
        b_total += _eval_color_on_line(col, n, BLACK)
        w_total += _eval_color_on_line(col, n, WHITE)

    for k in range(-(n - 5), n - 4):
        diag = [board[r][r - k] for r in range(max(0, k), min(n, n + k))]
        L = len(diag)
        b_total += _eval_color_on_line(diag, L, BLACK)
        w_total += _eval_color_on_line(diag, L, WHITE)

    for k in range(4, 2 * n - 5):
        diag = [board[r][k - r] for r in range(max(0, k - n + 1), min(n, k + 1))]
        L = len(diag)
        b_total += _eval_color_on_line(diag, L, BLACK)
        w_total += _eval_color_on_line(diag, L, WHITE)

    if ai_color == BLACK:
        return b_total - int(w_total * 1.15)
    return w_total - int(b_total * 1.15)


def _score_dir_flat(
    b: list[int],
    n: int,
    x: int,
    y: int,
    dx: int,
    dy: int,
    color: int,
) -> int:
    """扁平棋盘单方向快速棋型评分（供搜索内部排序使用）。"""
    cnt_pos = 0
    empty_pos = 0
    jump_pos = 0
    jump_pos_open = 0
    nx, ny = x + dx, y + dy
    while 0 <= nx < n and 0 <= ny < n and b[ny * n + nx] == color:
        cnt_pos += 1
        nx += dx
        ny += dy
    if 0 <= nx < n and 0 <= ny < n and b[ny * n + nx] == EMPTY:
        empty_pos = 1
        jx, jy = nx + dx, ny + dy
        while 0 <= jx < n and 0 <= jy < n and b[jy * n + jx] == color:
            jump_pos += 1
            jx += dx
            jy += dy
        if 0 <= jx < n and 0 <= jy < n and b[jy * n + jx] == EMPTY:
            jump_pos_open = 1

    cnt_neg = 0
    empty_neg = 0
    jump_neg = 0
    jump_neg_open = 0
    nx, ny = x - dx, y - dy
    while 0 <= nx < n and 0 <= ny < n and b[ny * n + nx] == color:
        cnt_neg += 1
        nx -= dx
        ny -= dy
    if 0 <= nx < n and 0 <= ny < n and b[ny * n + nx] == EMPTY:
        empty_neg = 1
        jx, jy = nx - dx, ny - dy
        while 0 <= jx < n and 0 <= jy < n and b[jy * n + jx] == color:
            jump_neg += 1
            jx -= dx
            jy -= dy
        if 0 <= jx < n and 0 <= jy < n and b[jy * n + jx] == EMPTY:
            jump_neg_open = 1

    base_cnt = 1 + cnt_pos + cnt_neg
    if base_cnt >= 5:
        return SCORE_FIVE

    open_ends = empty_pos + empty_neg
    if base_cnt == 4:
        best = SCORE_LIVE_FOUR if open_ends == 2 else (SCORE_RUSH_FOUR if open_ends == 1 else 0)
    elif base_cnt == 3:
        best = SCORE_LIVE_THREE if open_ends == 2 else (SCORE_SLEEP_THREE if open_ends == 1 else 0)
    elif base_cnt == 2:
        best = SCORE_LIVE_TWO if open_ends == 2 else (SCORE_SLEEP_TWO if open_ends == 1 else 0)
    else:
        best = SCORE_ONE if open_ends == 2 else 0

    if jump_pos > 0:
        j_cnt = base_cnt + jump_pos
        j_open = empty_neg + jump_pos_open
        if j_cnt >= 4:
            sc = SCORE_RUSH_FOUR
        elif j_cnt == 3:
            sc = 68_000 if j_open == 2 else (SCORE_SLEEP_THREE if j_open == 1 else 0)
        elif j_cnt == 2:
            sc = 3_200 if j_open == 2 else (SCORE_SLEEP_TWO if j_open == 1 else 0)
        else:
            sc = 0
        if sc > best:
            best = sc

    if jump_neg > 0:
        j_cnt = base_cnt + jump_neg
        j_open = empty_pos + jump_neg_open
        if j_cnt >= 4:
            sc = SCORE_RUSH_FOUR
        elif j_cnt == 3:
            sc = 68_000 if j_open == 2 else (SCORE_SLEEP_THREE if j_open == 1 else 0)
        elif j_cnt == 2:
            sc = 3_200 if j_open == 2 else (SCORE_SLEEP_TWO if j_open == 1 else 0)
        else:
            sc = 0
        if sc > best:
            best = sc

    return best


def _find_dir_four_wins_flat(
    b: list[int],
    n: int,
    x: int,
    y: int,
    dx: int,
    dy: int,
    color: int,
) -> tuple[bool, set[int]]:
    """基于 5 格滑动窗口，精确检测已落子 (x, y) 在单方向上是否成五或制造冲四/活四胜点。"""
    vals: list[int] = []
    idxs: list[int] = []
    for k in range(-4, 5):
        nx = x + dx * k
        ny = y + dy * k
        if 0 <= nx < n and 0 <= ny < n:
            idx = ny * n + nx
            vals.append(b[idx])
            idxs.append(idx)

    L = len(vals)
    if L < 5:
        return False, set()

    wins: set[int] = set()
    for start in range(L - 4):
        c_cnt = 0
        empty_idx = -1
        blocked = False
        for j in range(start, start + 5):
            v = vals[j]
            if v == color:
                c_cnt += 1
            elif v == EMPTY:
                if empty_idx == -1:
                    empty_idx = idxs[j]
                else:
                    # 超过 1 个空位，不可能构成 4 冲或 5 连
                    blocked = True
                    break
            else:
                blocked = True
                break
        if blocked:
            continue
        if c_cnt == 5:
            return True, set()
        if c_cnt == 4 and empty_idx != -1:
            wins.add(empty_idx)
    return False, wins


def _analyze_placed_four_wins_flat(
    b: list[int],
    n: int,
    x: int,
    y: int,
    color: int,
) -> tuple[bool, set[int]]:
    """检测已落子 (x, y) 在全部 4 个方向上是否成五，以及制造出的全部一步必胜点集合。"""
    all_wins: set[int] = set()
    for dx, dy in DIRECTIONS:
        is_five, w = _find_dir_four_wins_flat(b, n, x, y, dx, dy, color)
        if is_five:
            return True, set()
        if w:
            all_wins.update(w)
    return False, all_wins


def _count_true_live_threes_flat(
    b: list[int],
    n: int,
    x: int,
    y: int,
    color: int,
) -> int:
    """精确统计已落子 (x, y) 制造的真活三数量（下步可成双胜点活四的方向数）。"""
    live_three_dirs = 0
    for dx, dy in DIRECTIONS:
        is_five, existing_wins = _find_dir_four_wins_flat(b, n, x, y, dx, dy, color)
        if is_five or existing_wins:
            continue
        # 检查该方向距离 <=3 内的空位，若补一子能在同方向制造 >=2 个胜点，即为真活三
        found_l3 = False
        for k in (-3, -2, -1, 1, 2, 3):
            nx = x + dx * k
            ny = y + dy * k
            if 0 <= nx < n and 0 <= ny < n:
                eidx = ny * n + nx
                if b[eidx] == EMPTY:
                    b[eidx] = color
                    e_five, e_wins = _find_dir_four_wins_flat(b, n, nx, ny, dx, dy, color)
                    b[eidx] = EMPTY
                    if not e_five and len(e_wins) >= 2:
                        found_l3 = True
                        break
        if found_l3:
            live_three_dirs += 1
    return live_three_dirs


class BuiltinGomokuEngine(BaseEngine):
    """内置纯 Python 强力五子棋 AI（无需外接 exe，开箱即用）。"""

    def __init__(self, board_size: int = 15, max_depth: int = 4):
        super().__init__(board_size)
        self.max_depth = max(2, min(6, max_depth))
        self._stop_flag = False
        self._deadline = 0.0
        self._nodes = 0

        n = board_size
        total_cells = n * n
        self._idx_xy = tuple((i % n, i // n) for i in range(total_cells))

        # 中心偏好加权表
        center = n // 2
        self._center_bonus = tuple(
            (center * 2 - abs((i % n) - center) - abs((i // n) - center)) * 4
            for i in range(total_cells)
        )

        # 预计算距离 <=2 邻居索引表（用于增量维护活跃候选区）
        neighbors_r2: list[tuple[int, ...]] = []
        for idx in range(total_cells):
            x, y = idx % n, idx // n
            nbs: list[int] = []
            for dy in range(-2, 3):
                ny = y + dy
                if 0 <= ny < n:
                    row_off = ny * n
                    for dx in range(-2, 3):
                        if dx == 0 and dy == 0:
                            continue
                        nx = x + dx
                        if 0 <= nx < n:
                            nbs.append(row_off + nx)
            neighbors_r2.append(tuple(nbs))
        self._neighbors_r2 = tuple(neighbors_r2)

        # 预计算全盘所有长度 >=5 的直线与每格关联的 (line_id, bit_shift)
        lines: list[tuple[int, ...]] = []
        # 行
        for r in range(n):
            lines.append(tuple(r * n + c for c in range(n)))
        # 列
        for c in range(n):
            lines.append(tuple(r * n + c for r in range(n)))
        # 主对角线 (\)
        for k in range(-(n - 5), n - 4):
            lines.append(tuple(r * n + (r - k) for r in range(max(0, k), min(n, n + k))))
        # 副对角线 (/)
        for k in range(4, 2 * n - 5):
            lines.append(tuple(r * n + (k - r) for r in range(max(0, k - n + 1), min(n, k + 1))))

        self._lines = tuple(lines)
        self._line_lens = tuple(len(line) for line in lines)
        cell_lines_tmp: list[list[tuple[int, int]]] = [[] for _ in range(total_cells)]
        for lid, line in enumerate(lines):
            for pos, cidx in enumerate(line):
                cell_lines_tmp[cidx].append((lid, pos * 2))
        self._cell_lines = tuple(tuple(entries) for entries in cell_lines_tmp)

        # Zobrist 哈希表与置换表
        rng = random.Random(20260505)
        self._zobrist = tuple(
            tuple(rng.getrandbits(64) for _ in range(3)) for _ in range(total_cells)
        )
        self._side_hash = (0, rng.getrandbits(64), rng.getrandbits(64))
        self._tt: dict[int, tuple[int, int, int, Optional[int]]] = {}
        self._killers: list[list[int]] = [[-1, -1] for _ in range(16)]

    @property
    def name(self) -> str:
        return f"内置 AI 引擎 (深度 {self.max_depth})"

    def stop(self) -> None:
        self._stop_flag = True

    def _check_immediate_win_flat(self, b: list[int], idx: int, color: int) -> bool:
        n = self.board_size
        x, y = self._idx_xy[idx]
        for dx, dy in DIRECTIONS:
            cnt = 1
            nx, ny = x + dx, y + dy
            while 0 <= nx < n and 0 <= ny < n and b[ny * n + nx] == color:
                cnt += 1
                nx += dx
                ny += dy
            nx, ny = x - dx, y - dy
            while 0 <= nx < n and 0 <= ny < n and b[ny * n + nx] == color:
                cnt += 1
                nx -= dx
                ny -= dy
            if cnt >= 5:
                return True
        return False

    def _init_search_state(
        self, board: list[list[int]]
    ) -> tuple[list[int], list[int], set[int], int, list[int], list[int], list[int], int, int]:
        """初始化扁平棋盘、活跃候选区、Zobrist 哈希与 4 线增量评分状态。"""
        n = self.board_size
        total_cells = n * n
        b = [EMPTY] * total_cells
        near_count = [0] * total_cells
        active_cells: set[int] = set()
        board_hash = 0
        line_masks = [0] * len(self._lines)

        for y in range(n):
            row = board[y]
            row_off = y * n
            for x in range(n):
                c = row[x]
                if c != EMPTY:
                    idx = row_off + x
                    b[idx] = c
                    board_hash ^= self._zobrist[idx][c]
                    for nb in self._neighbors_r2[idx]:
                        near_count[nb] += 1
                    for lid, shift in self._cell_lines[idx]:
                        line_masks[lid] |= c << shift

        for idx in range(total_cells):
            if b[idx] == EMPTY and near_count[idx] > 0:
                active_cells.add(idx)

        line_b = [0] * len(self._lines)
        line_w = [0] * len(self._lines)
        total_b = 0
        total_w = 0
        for lid, mask in enumerate(line_masks):
            if mask:
                bs, ws = _eval_line_mask(self._line_lens[lid], mask)
                line_b[lid] = bs
                line_w[lid] = ws
                total_b += bs
                total_w += ws

        return b, near_count, active_cells, board_hash, line_masks, line_b, line_w, total_b, total_w

    def _score_candidate_flat(
        self,
        b: list[int],
        idx: int,
        color: int,
        opp: int,
    ) -> tuple[int, int, int]:
        """快速评估候选点 idx，返回 (综合排序分, 己方最大单线分, 对手最大单线分)。"""
        n = self.board_size
        x, y = self._idx_xy[idx]
        atk = 0
        dfn = 0
        max_atk = 0
        max_dfn = 0
        atk_fours = 0
        atk_threes = 0
        dfn_fours = 0
        dfn_threes = 0

        for dx, dy in DIRECTIONS:
            s_atk = _score_dir_flat(b, n, x, y, dx, dy, color)
            s_dfn = _score_dir_flat(b, n, x, y, dx, dy, opp)
            atk += s_atk
            dfn += s_dfn
            if s_atk > max_atk:
                max_atk = s_atk
            if s_dfn > max_dfn:
                max_dfn = s_dfn
            if s_atk >= SCORE_RUSH_FOUR:
                atk_fours += 1
            elif s_atk >= 64_000:
                atk_threes += 1
            if s_dfn >= SCORE_RUSH_FOUR:
                dfn_fours += 1
            elif s_dfn >= 64_000:
                dfn_threes += 1

        if atk_fours >= 2 or (atk_fours >= 1 and atk_threes >= 1):
            atk += SCORE_LIVE_FOUR
        elif atk_threes >= 2:
            atk += SCORE_LIVE_FOUR // 2

        if dfn_fours >= 2 or (dfn_fours >= 1 and dfn_threes >= 1):
            dfn += int(SCORE_LIVE_FOUR * 0.9)
        elif dfn_threes >= 2:
            dfn += SCORE_LIVE_FOUR // 3

        score = int(atk * 1.12) + dfn + self._center_bonus[idx]
        return score, max_atk, max_dfn

    def _vcf_search(
        self,
        b: list[int],
        near_count: list[int],
        active_cells: set[int],
        board_hash: int,
        attacker: int,
        max_attacker_moves: int,
        vcf_deadline: float,
        max_nodes: int = 1800,
    ) -> Optional[int]:
        """轻量级 VCF（连续冲四杀棋搜索），返回必胜第一步的扁平索引，无解返回 None。"""
        n = self.board_size
        defender = WHITE if attacker == BLACK else BLACK
        visited: set[int] = set()
        nodes = 0
        neighbors_r2 = self._neighbors_r2
        zobrist = self._zobrist
        idx_xy = self._idx_xy

        def make_stone(idx: int, color: int) -> tuple[bool, list[int]]:
            b[idx] = color
            was_active = idx in active_cells
            if was_active:
                active_cells.remove(idx)
            added: list[int] = []
            for nb in neighbors_r2[idx]:
                if near_count[nb] == 0 and b[nb] == EMPTY:
                    active_cells.add(nb)
                    added.append(nb)
                near_count[nb] += 1
            return was_active, added

        def unmake_stone(idx: int, was_active: bool, added: list[int]) -> None:
            b[idx] = EMPTY
            for nb in neighbors_r2[idx]:
                near_count[nb] -= 1
            for nb in added:
                active_cells.discard(nb)
            if was_active:
                active_cells.add(idx)

        def dfs(depth_left: int, cur_hash: int) -> Optional[int]:
            nonlocal nodes
            nodes += 1
            if self._stop_flag or nodes >= max_nodes or (nodes & 31 == 0 and time.perf_counter() > vcf_deadline):
                raise _VcfTimeout()

            if cur_hash in visited:
                return None
            visited.add(cur_hash)

            # 收集进攻方所有冲四/活四/成五候选点
            rush_fours: list[tuple[int, int, int]] = []  # (priority, atk_idx, def_idx)
            snapshot = tuple(active_cells)
            for idx in snapshot:
                if b[idx] != EMPTY:
                    continue
                x, y = idx_xy[idx]
                b[idx] = attacker
                is_five, wins = _analyze_placed_four_wins_flat(b, n, x, y, attacker)
                b[idx] = EMPTY
                if is_five:
                    return idx
                w_len = len(wins)
                if w_len >= 2:
                    # 活四或双冲四：由于防守方当前无一步成五，必胜！
                    return idx
                if w_len == 1 and depth_left > 1:
                    def_idx = next(iter(wins))
                    # 优先尝试同时具备活三/中腹潜力的冲四点
                    prio, _, _ = self._score_candidate_flat(b, idx, attacker, defender)
                    rush_fours.append((prio, idx, def_idx))

            if not rush_fours or depth_left <= 1:
                return None

            rush_fours.sort(key=lambda item: item[0], reverse=True)
            if len(rush_fours) > 10:
                rush_fours = rush_fours[:10]

            for _, atk_idx, def_idx in rush_fours:
                # 1. 进攻方冲四
                a_was, a_added = make_stone(atk_idx, attacker)
                h1 = cur_hash ^ zobrist[atk_idx][attacker]
                try:
                    # 若防守方被迫堵点恰好反成五，此路不通
                    if self._check_immediate_win_flat(b, def_idx, defender):
                        continue

                    # 2. 防守方唯一必应堵四
                    d_was, d_added = make_stone(def_idx, defender)
                    h2 = h1 ^ zobrist[def_idx][defender]
                    try:
                        # 检查防守方堵四后是否反手形成冲四/活四（反杀打断连续冲四）
                        dx_c, dy_c = idx_xy[def_idx]
                        d_five, d_wins = _analyze_placed_four_wins_flat(b, n, dx_c, dy_c, defender)
                        if d_five or d_wins:
                            continue

                        res = dfs(depth_left - 1, h2)
                        if res is not None:
                            return atk_idx
                    finally:
                        unmake_stone(def_idx, d_was, d_added)
                finally:
                    unmake_stone(atk_idx, a_was, a_added)

            return None

        try:
            return dfs(max_attacker_moves, board_hash)
        except _VcfTimeout:
            return None

    def _find_live_four_moves(self, b: list[int], active_cells: set[int], color: int) -> list[int]:
        """找出 color 方落子后可一步形成活四或双冲四（>=2 胜点）的全部空位。"""
        n = self.board_size
        idx_xy = self._idx_xy
        res: list[int] = []
        for idx in active_cells:
            if b[idx] != EMPTY:
                continue
            x, y = idx_xy[idx]
            b[idx] = color
            is_five, wins = _analyze_placed_four_wins_flat(b, n, x, y, color)
            b[idx] = EMPTY
            if not is_five and len(wins) >= 2:
                res.append(idx)
        return res

    def _filter_defenses_against_live_four(
        self,
        b: list[int],
        active_cells: set[int],
        ai_color: int,
        opp: int,
        opp_live4_moves: list[int],
    ) -> list[int]:
        """当对手存在一步活四/双冲四威胁时，筛选出所有有效防守点（含反冲四牵制）。"""
        n = self.board_size
        idx_xy = self._idx_xy
        valid: list[int] = []

        # 重点检查活跃区中能阻断对手活四点或制造反冲四的候选点
        for idx in active_cells:
            if b[idx] != EMPTY:
                continue
            x, y = idx_xy[idx]
            b[idx] = ai_color
            # 1. 若我方此手形成反冲四（先手牵制），保留给搜索评估
            is_five, my_wins = _analyze_placed_four_wins_flat(b, n, x, y, ai_color)
            if is_five or my_wins:
                valid.append(idx)
                b[idx] = EMPTY
                continue

            # 2. 否则验证是否彻底消除了对手原有的活四/双冲四点
            still_threat = False
            for oidx in opp_live4_moves:
                if b[oidx] != EMPTY:
                    continue
                ox, oy = idx_xy[oidx]
                b[oidx] = opp
                _, o_wins = _analyze_placed_four_wins_flat(b, n, ox, oy, opp)
                b[oidx] = EMPTY
                if len(o_wins) >= 2:
                    still_threat = True
                    break
            b[idx] = EMPTY

            if not still_threat:
                valid.append(idx)

        return valid

    def _get_ordered_candidates(
        self,
        b: list[int],
        active_cells: set[int],
        current_color: int,
        limit: int,
        tt_move: Optional[int],
        ply: int,
        allowed_root_moves: Optional[list[int]] = None,
    ) -> tuple[Optional[int], list[int]]:
        """生成并排序当前节点的候选走法。

        Returns:
            (immediate_win_idx, ordered_moves): 若存在一步成五，immediate_win_idx 非 None。
        """
        opp = WHITE if current_color == BLACK else BLACK
        pool = allowed_root_moves if allowed_root_moves is not None else active_cells

        opp_win_blocks: list[tuple[int, int]] = []
        scored: list[tuple[int, int]] = []
        k1, k2 = self._killers[ply] if ply < len(self._killers) else (-1, -1)

        for idx in pool:
            if b[idx] != EMPTY:
                continue
            sc, max_atk, max_dfn = self._score_candidate_flat(b, idx, current_color, opp)
            if max_atk >= SCORE_FIVE:
                return idx, [idx]
            if max_dfn >= SCORE_FIVE:
                opp_win_blocks.append((sc, idx))
                continue
            # 置换表 PV 走法与杀手走法优先排位
            if idx == tt_move:
                sc += 50_000_000
            elif idx == k1:
                sc += 60_000
            elif idx == k2:
                sc += 30_000
            scored.append((sc, idx))

        # 若对手下一步能成五，必须只搜索防守点（强制收敛分支因子）
        if opp_win_blocks:
            opp_win_blocks.sort(key=lambda item: item[0], reverse=True)
            return None, [idx for _, idx in opp_win_blocks]

        scored.sort(key=lambda item: item[0], reverse=True)
        return None, [idx for _, idx in scored[:limit]]

    def get_best_move(
        self,
        board: list[list[int]],
        ai_color: int,
        timeout_ms: int = 1200,
    ) -> EngineMove:
        start_t = time.perf_counter()
        self._stop_flag = False
        self._nodes = 0

        # 留出安全余量，确保绝不超时卡死
        if timeout_ms >= 80:
            budget_s = max(0.02, (timeout_ms - 35) / 1000.0)
        else:
            budget_s = max(0.01, (timeout_ms * 0.8) / 1000.0)
        self._deadline = start_t + budget_s
        self._tt.clear()
        for row_k in self._killers:
            row_k[0] = -1
            row_k[1] = -1

        work_board = [row[:] for row in board]
        n = self.board_size
        opp = WHITE if ai_color == BLACK else BLACK

        # 1. 开局定式库匹配（15x15 标准盘前 1~5 手 <1ms 秒出）
        opening_hit = lookup_opening_move(work_board, ai_color)
        if opening_hit is not None:
            ox, oy, opening_name = opening_hit
            elapsed = int((time.perf_counter() - start_t) * 1000)
            return EngineMove(
                x=ox,
                y=oy,
                score=0,
                depth=1,
                elapsed_ms=elapsed,
                info=f"开局定式: {opening_name}",
            )

        # 2. 初始化增量搜索状态（空盘兜底直接走天元）
        (
            b,
            near_count,
            active_cells,
            board_hash,
            line_masks,
            line_b,
            line_w,
            total_b,
            total_w,
        ) = self._init_search_state(work_board)

        if not active_cells:
            mid = n // 2
            if work_board[mid][mid] == EMPTY:
                return EngineMove(x=mid, y=mid, score=0, depth=1, elapsed_ms=1, info="开局天元")
            # 极端兜底：找任意空位
            for idx, v in enumerate(b):
                if v == EMPTY:
                    rx, ry = self._idx_xy[idx]
                    return EngineMove(x=rx, y=ry, score=0, depth=1, elapsed_ms=1, info="残局唯一空位")
            return EngineMove(x=0, y=0, score=0, depth=0, elapsed_ms=1, info="棋盘已满")

        # 3. 急迫战术判定 1：己方一步成五必胜
        for idx in active_cells:
            if self._check_immediate_win_flat(b, idx, ai_color):
                rx, ry = self._idx_xy[idx]
                elapsed = int((time.perf_counter() - start_t) * 1000)
                return EngineMove(x=rx, y=ry, score=SCORE_FIVE, depth=1, elapsed_ms=elapsed, info="一步成五必胜")

        # 4. 急迫战术判定 2：对手冲四/活四一步必防
        opp_win_cells = [idx for idx in active_cells if self._check_immediate_win_flat(b, idx, opp)]
        if opp_win_cells:
            best_block = max(
                opp_win_cells,
                key=lambda idx: self._score_candidate_flat(b, idx, ai_color, opp)[0],
            )
            rx, ry = self._idx_xy[best_block]
            elapsed = int((time.perf_counter() - start_t) * 1000)
            return EngineMove(
                x=rx,
                y=ry,
                score=-SCORE_LIVE_FOUR,
                depth=1,
                elapsed_ms=elapsed,
                info="紧急防守对手冲四/活四",
            )

        # 5. 急迫战术判定 3：己方一步活四或双冲四必杀（此时对手无一步成五，不可阻挡）
        own_live4_moves = self._find_live_four_moves(b, active_cells, ai_color)
        if own_live4_moves:
            best_l4 = max(
                own_live4_moves,
                key=lambda idx: self._score_candidate_flat(b, idx, ai_color, opp)[0],
            )
            rx, ry = self._idx_xy[best_l4]
            elapsed = int((time.perf_counter() - start_t) * 1000)
            return EngineMove(
                x=rx,
                y=ry,
                score=SCORE_FIVE - 10_000,
                depth=2,
                elapsed_ms=elapsed,
                info="活四/双冲四必杀",
            )

        # 6. 急迫战术判定 4：轻量 VCF 连续冲四杀棋搜索（自动覆盖冲四活三与多步连冲杀）
        vcf_budget = min(0.22, budget_s * 0.25)
        vcf_deadline = min(self._deadline, time.perf_counter() + vcf_budget)
        if time.perf_counter() < vcf_deadline:
            vcf_move = self._vcf_search(
                b,
                near_count,
                active_cells,
                board_hash,
                attacker=ai_color,
                max_attacker_moves=6,
                vcf_deadline=vcf_deadline,
                max_nodes=1800,
            )
            if vcf_move is not None:
                rx, ry = self._idx_xy[vcf_move]
                elapsed = int((time.perf_counter() - start_t) * 1000)
                return EngineMove(
                    x=rx,
                    y=ry,
                    score=SCORE_FIVE - 50_000,
                    depth=self.max_depth,
                    elapsed_ms=elapsed,
                    info="VCF 连续冲四必杀",
                )

        # 7. 急迫战术判定 5：对手下一步活四/双冲四威胁必防
        root_allowed_moves: Optional[list[int]] = None
        opp_live4_moves = self._find_live_four_moves(b, active_cells, opp)
        if opp_live4_moves:
            defenses = self._filter_defenses_against_live_four(
                b, active_cells, ai_color, opp, opp_live4_moves
            )
            if len(defenses) == 1:
                rx, ry = self._idx_xy[defenses[0]]
                elapsed = int((time.perf_counter() - start_t) * 1000)
                return EngineMove(
                    x=rx,
                    y=ry,
                    score=-SCORE_LIVE_THREE,
                    depth=2,
                    elapsed_ms=elapsed,
                    info="唯一防守对手活三威胁",
                )
            if defenses:
                root_allowed_moves = defenses

        # 8. 急迫战术判定 6：对手无活四威胁时，检测己方双活三必杀
        if not opp_live4_moves:
            double_three_candidates: list[tuple[int, int]] = []
            for idx in active_cells:
                x, y = self._idx_xy[idx]
                b[idx] = ai_color
                l3_cnt = _count_true_live_threes_flat(b, n, x, y, ai_color)
                b[idx] = EMPTY
                if l3_cnt >= 2:
                    sc, _, _ = self._score_candidate_flat(b, idx, ai_color, opp)
                    double_three_candidates.append((sc, idx))

            if double_three_candidates:
                double_three_candidates.sort(key=lambda item: item[0], reverse=True)
                best_d3 = double_three_candidates[0][1]
                # 快速确认我方走出双活三后对手无反手 VCF 杀棋
                b[best_d3] = ai_color
                d3_was = best_d3 in active_cells
                if d3_was:
                    active_cells.remove(best_d3)
                d3_added: list[int] = []
                for nb in self._neighbors_r2[best_d3]:
                    if near_count[nb] == 0 and b[nb] == EMPTY:
                        active_cells.add(nb)
                        d3_added.append(nb)
                    near_count[nb] += 1
                try:
                    opp_vcf_deadline = min(self._deadline, time.perf_counter() + min(0.05, budget_s * 0.08))
                    opp_counter = self._vcf_search(
                        b,
                        near_count,
                        active_cells,
                        board_hash ^ self._zobrist[best_d3][ai_color],
                        attacker=opp,
                        max_attacker_moves=4,
                        vcf_deadline=opp_vcf_deadline,
                        max_nodes=500,
                    )
                finally:
                    b[best_d3] = EMPTY
                    for nb in self._neighbors_r2[best_d3]:
                        near_count[nb] -= 1
                    for nb in d3_added:
                        active_cells.discard(nb)
                    if d3_was:
                        active_cells.add(best_d3)

                if opp_counter is None:
                    rx, ry = self._idx_xy[best_d3]
                    elapsed = int((time.perf_counter() - start_t) * 1000)
                    return EngineMove(
                        x=rx,
                        y=ry,
                        score=SCORE_LIVE_FOUR * 2,
                        depth=3,
                        elapsed_ms=elapsed,
                        info="双活三必杀",
                    )

        # 9. 迭代加深 Alpha-Beta 搜索（增量活跃区 + 4 线缓存评估 + TT PV 排序）
        neighbors_r2 = self._neighbors_r2
        cell_lines = self._cell_lines
        line_lens = self._line_lens
        zobrist = self._zobrist
        side_hash = self._side_hash
        tt = self._tt
        killers = self._killers

        def make_move_inc(idx: int, color: int) -> tuple[bool, list[int], list[tuple[int, int, int, int]]]:
            nonlocal total_b, total_w
            b[idx] = color
            was_active = idx in active_cells
            if was_active:
                active_cells.remove(idx)
            added: list[int] = []
            for nb in neighbors_r2[idx]:
                if near_count[nb] == 0 and b[nb] == EMPTY:
                    active_cells.add(nb)
                    added.append(nb)
                near_count[nb] += 1

            saved_lines: list[tuple[int, int, int, int]] = []
            for lid, shift in cell_lines[idx]:
                old_mask = line_masks[lid]
                old_b = line_b[lid]
                old_w = line_w[lid]
                saved_lines.append((lid, old_mask, old_b, old_w))
                new_mask = old_mask | (color << shift)
                line_masks[lid] = new_mask
                nb_sc, nw_sc = _eval_line_mask(line_lens[lid], new_mask)
                line_b[lid] = nb_sc
                line_w[lid] = nw_sc
                total_b += nb_sc - old_b
                total_w += nw_sc - old_w
            return was_active, added, saved_lines

        def unmake_move_inc(
            idx: int,
            was_active: bool,
            added: list[int],
            saved_lines: list[tuple[int, int, int, int]],
        ) -> None:
            nonlocal total_b, total_w
            b[idx] = EMPTY
            for nb in neighbors_r2[idx]:
                near_count[nb] -= 1
            for nb in added:
                active_cells.discard(nb)
            if was_active:
                active_cells.add(idx)

            for lid, old_mask, old_b, old_w in saved_lines:
                total_b += old_b - line_b[lid]
                total_w += old_w - line_w[lid]
                line_masks[lid] = old_mask
                line_b[lid] = old_b
                line_w[lid] = old_w

        def eval_leaf(current_color: int) -> int:
            ai_eval = (total_b - int(total_w * 1.15)) if ai_color == BLACK else (total_w - int(total_b * 1.15))
            return ai_eval if current_color == ai_color else -ai_eval

        def negamax(
            depth: int,
            alpha: int,
            beta: int,
            current_color: int,
            cur_hash: int,
            ply: int,
            allowed_moves: Optional[list[int]] = None,
        ) -> tuple[int, Optional[int]]:
            self._nodes += 1
            if self._stop_flag or (self._nodes & 63 == 0 and time.perf_counter() > self._deadline):
                raise TimeoutError()

            tt_key = cur_hash ^ side_hash[current_color]
            tt_entry = tt.get(tt_key)
            tt_move: Optional[int] = None
            if tt_entry is not None:
                tt_depth, tt_flag, tt_val, tt_move = tt_entry
                if tt_depth >= depth and allowed_moves is None:
                    if tt_flag == 0:
                        return tt_val, tt_move
                    if tt_flag == 1 and tt_val >= beta:
                        return tt_val, tt_move
                    if tt_flag == 2 and tt_val <= alpha:
                        return tt_val, tt_move

            if depth == 0:
                return eval_leaf(current_color), None

            limit = 14 if ply == 0 else (11 if depth >= 3 else 9)
            win_idx, moves = self._get_ordered_candidates(
                b, active_cells, current_color, limit, tt_move, ply, allowed_moves
            )
            if win_idx is not None:
                return SCORE_FIVE + depth * 1000, win_idx
            if not moves:
                return 0, None

            next_color = WHITE if current_color == BLACK else BLACK
            orig_alpha = alpha
            best_val = -10**12
            best_idx = moves[0]

            for idx in moves:
                was_active, added, saved_lines = make_move_inc(idx, current_color)
                try:
                    val, _ = negamax(
                        depth - 1,
                        -beta,
                        -alpha,
                        next_color,
                        cur_hash ^ zobrist[idx][current_color],
                        ply + 1,
                    )
                    val = -val
                finally:
                    unmake_move_inc(idx, was_active, added, saved_lines)

                if val > best_val:
                    best_val = val
                    best_idx = idx
                if best_val > alpha:
                    alpha = best_val
                if alpha >= beta:
                    if ply < len(killers) and killers[ply][0] != idx:
                        killers[ply][1] = killers[ply][0]
                        killers[ply][0] = idx
                    break

            if allowed_moves is None and len(tt) < 250_000:
                if best_val <= orig_alpha:
                    flag = 2  # UPPERBOUND
                elif best_val >= beta:
                    flag = 1  # LOWERBOUND
                else:
                    flag = 0  # EXACT
                tt[tt_key] = (depth, flag, best_val, best_idx)

            return best_val, best_idx

        # 兜底初始候选（防止极短超时下无着可下）
        _, init_moves = self._get_ordered_candidates(
            b, active_cells, ai_color, 14, None, 0, root_allowed_moves
        )
        best_idx = init_moves[0] if init_moves else next(iter(active_cells))
        best_score = 0
        reached_depth = 1

        for depth in range(2, self.max_depth + 1):
            if self._stop_flag or time.perf_counter() >= self._deadline:
                break
            try:
                val, move_idx = negamax(
                    depth,
                    -10**12,
                    10**12,
                    ai_color,
                    board_hash,
                    0,
                    root_allowed_moves,
                )
                if move_idx is not None:
                    best_idx = move_idx
                    best_score = val
                    reached_depth = depth
                if abs(best_score) >= SCORE_FIVE - 100_000:
                    break
            except TimeoutError:
                break

        best_x, best_y = self._idx_xy[best_idx]
        elapsed = int((time.perf_counter() - start_t) * 1000)
        suffix = " | 必防收窄" if root_allowed_moves is not None else ""
        return EngineMove(
            x=best_x,
            y=best_y,
            score=best_score,
            depth=reached_depth,
            elapsed_ms=elapsed,
            info=f"节点 {self._nodes} | 深度 {reached_depth}{suffix}",
        )
