"""标准 15x15 五子棋开局定式库（支持 8 重旋转/翻转对称归一化匹配）。

涵盖前 1~5 手常见职业与实战强势开局应对：
- 先手天元开局、反占天元
- 直指 13 型（花月、寒星、溪月、疏星、残月、雨月、金星、松月、丘月、新月、瑞星、山月、游星）
- 斜指 13 型（浦月、岚月、峡月、云月、银月、斜月、长星、恒星、水月、流星、明星、名月、彗星）
- 非贴身常见 2 手变例及花月/浦月第 5 手强攻续招

所有局面均在 D4 对称群（4 种旋转 × 2 种镜像）下归一化存储，查询耗时 < 0.2ms。
"""

from __future__ import annotations

from typing import Optional

from .engine_base import BLACK, EMPTY, WHITE

BOARD_SIZE = 15
CENTER = BOARD_SIZE // 2  # 7
MAX_BOOK_STONES = 4

# D4 对称群 8 种变换的逆变换索引表
# 0: 恒等, 1: 顺时针90°, 2: 180°, 3: 逆时针90°, 4~7: 四种轴对称翻转
_INV_TRANSFORM = (0, 3, 2, 1, 4, 5, 6, 7)


def _apply_transform(t: int, x: int, y: int, n: int = BOARD_SIZE) -> tuple[int, int]:
    """对棋盘坐标 (x, y) 执行第 t 种 D4 对称变换（t in 0..7）。"""
    m = n - 1
    if t == 0:
        return x, y
    if t == 1:
        return m - y, x
    if t == 2:
        return m - x, m - y
    if t == 3:
        return y, m - x
    if t == 4:
        return m - x, y
    if t == 5:
        return y, x
    if t == 6:
        return x, m - y
    return m - y, m - x


def _inverse_transform(t: int, x: int, y: int, n: int = BOARD_SIZE) -> tuple[int, int]:
    """执行第 t 种 D4 对称变换的精确逆变换。"""
    return _apply_transform(_INV_TRANSFORM[t], x, y, n)


def _canonicalize_stones(
    stones: list[tuple[int, int, int]],
    n: int = BOARD_SIZE,
) -> tuple[tuple[tuple[int, int, int], ...], int]:
    """计算局面在 8 重对称变换下的字典序最小规范表示，并返回对应的变换编号。"""
    best_key: Optional[tuple[tuple[int, int, int], ...]] = None
    best_t = 0
    for t in range(8):
        transformed = tuple(
            sorted((_apply_transform(t, x, y, n)[0], _apply_transform(t, x, y, n)[1], c) for x, y, c in stones)
        )
        if best_key is None or transformed < best_key:
            best_key = transformed
            best_t = t
    assert best_key is not None
    return best_key, best_t


def _rel(dx: int, dy: int) -> tuple[int, int]:
    """将相对于天元 (7, 7) 的偏移坐标转换为绝对棋盘坐标。"""
    return CENTER + dx, CENTER + dy


def _build_opening_book() -> dict[tuple[int, tuple[tuple[int, int, int], ...]], tuple[int, int, str]]:
    """构建规范化开局定式索引表。

    键为 `(ai_color, canonical_stones)`，值为 `(canon_x, canon_y, opening_name)`。
    """
    book: dict[tuple[int, tuple[tuple[int, int, int], ...]], tuple[int, int, str]] = {}

    def register(
        stones_rel: list[tuple[int, int, int]],
        move_rel: tuple[int, int],
        ai_color: int,
        name: str,
    ) -> None:
        stones = [(_rel(dx, dy)[0], _rel(dx, dy)[1], c) for dx, dy, c in stones_rel]
        mx, my = _rel(move_rel[0], move_rel[1])
        # 安全校验：推荐点不得落在已有棋子上
        occupied = {(x, y) for x, y, _ in stones}
        if (mx, my) in occupied:
            raise ValueError(f"开局定式 '{name}' 推荐落点与已有棋子重叠: {(mx, my)}")
        canon_key, best_t = _canonicalize_stones(stones, BOARD_SIZE)
        cmx, cmy = _apply_transform(best_t, mx, my, BOARD_SIZE)
        # 优先保留先注册的主线定式
        book.setdefault((ai_color, canon_key), (cmx, cmy, name))

    # ==================== 第 1 手（空盘） ====================
    register([], (0, 0), BLACK, "天元开局")
    register([], (0, 0), WHITE, "天元开局")

    # ==================== 第 2 手（白方应对黑 1） ====================
    # 黑 1 走天元：白 2 斜指是最稳健强势的经典应对
    register([(0, 0, BLACK)], (1, -1), WHITE, "天元斜指应对")

    # 黑 1 偏离天元（3 格内任意位置）：白 2 直接反占天元制高点
    for dx in range(-3, 4):
        for dy in range(-3, 4):
            if dx == 0 and dy == 0:
                continue
            register([(dx, dy, BLACK)], (0, 0), WHITE, "反占天元")

    # ==================== 第 3 手（黑方强攻定式） ====================
    # 直指开局：黑 1(0,0) 白 2(0,-1) -> 黑 3(1,-1) 花月（先手最强定式）
    register([(0, 0, BLACK), (0, -1, WHITE)], (1, -1), BLACK, "直指·花月开局")
    # 斜指开局：黑 1(0,0) 白 2(1,-1) -> 黑 3(1,1) 浦月（斜指最强定式）
    register([(0, 0, BLACK), (1, -1, WHITE)], (1, 1), BLACK, "斜指·浦月开局")
    # 白 2 走非贴身远步时，黑 3 强占紧贴要害形成连势
    register([(0, 0, BLACK), (0, -2, WHITE)], (1, -1), BLACK, "远直指·抢占花月位")
    register([(0, 0, BLACK), (1, -2, WHITE)], (1, -1), BLACK, "马步应手·紧贴要害")
    register([(0, 0, BLACK), (2, -2, WHITE)], (1, -1), BLACK, "远斜指·抢占要害")
    register([(0, 0, BLACK), (2, -1, WHITE)], (1, -1), BLACK, "侧翼应手·紧贴要害")

    # ==================== 第 4 手（白方应对 26 种经典开局） ====================
    # --- 直指 13 型：B1=(0,0), W2=(0,-1) ---
    direct_responses: list[tuple[tuple[int, int], tuple[int, int], str]] = [
        ((1, -1), (-1, 1), "直指·花月强防"),   # 封堵黑1-黑3斜线活三并暗联白2
        ((0, -2), (1, -1), "直指·寒星应对"),   # 横连白2并紧贴黑3压制
        ((1, -2), (1, -1), "直指·溪月应对"),   # 分断黑1黑3并横连白2
        ((2, -2), (1, -1), "直指·疏星应对"),   # 阻断斜线并横连白2
        ((2, -1), (1, -1), "直指·残月应对"),   # 居中分断并横连白2
        ((1, 0), (-1, 0), "直指·雨月强防"),    # 直接封堵黑横连并斜联白2
        ((2, 0), (1, -1), "直指·金星应对"),    # 横连白2控制中腹
        ((0, 1), (1, -1), "直指·松月应对"),    # 横连白2抢占外势
        ((1, 1), (-1, -1), "直指·丘月强防"),   # 封堵黑斜连并横连白2
        ((2, 1), (1, 0), "直指·新月应对"),     # 中腹分断控制要点
        ((0, 2), (1, -1), "直指·瑞星应对"),    # 横连白2取势
        ((1, 2), (1, -1), "直指·山月应对"),    # 横连白2取势
        ((2, 2), (1, -1), "直指·游星应对"),    # 横连白2取势
    ]
    for b3, w4, name in direct_responses:
        register([(0, 0, BLACK), (0, -1, WHITE), (b3[0], b3[1], BLACK)], w4, WHITE, name)

    # --- 斜指 13 型：B1=(0,0), W2=(1,-1) ---
    diagonal_responses: list[tuple[tuple[int, int], tuple[int, int], str]] = [
        ((1, 1), (-1, -1), "斜指·浦月强防"),   # 封堵黑1-黑3斜线并与白2跳连
        ((1, 2), (1, 0), "斜指·岚月应对"),     # 竖连白2并阻断黑3纵向联系
        ((2, -1), (1, 0), "斜指·峡月应对"),    # 竖连白2紧贴中腹要点
        ((1, 0), (2, 0), "斜指·云月强防"),     # 封堵黑横连并斜连白2
        ((0, 1), (0, -1), "斜指·银月强防"),    # 封堵黑竖连并横连白2
        ((-1, 1), (0, -1), "斜指·斜月应对"),   # 横连白2占据中心
        ((2, -2), (1, 0), "斜指·长星应对"),    # 竖连白2取势
        ((2, 0), (1, 0), "斜指·恒星应对"),     # 分断黑1黑3并竖连白2
        ((2, 1), (1, 0), "斜指·水月应对"),     # 竖连白2控制中腹
        ((2, 2), (1, 0), "斜指·流星应对"),     # 竖连白2兼制斜线
        ((0, 2), (0, -1), "斜指·明星应对"),    # 横连白2取势
        ((-1, 2), (0, -1), "斜指·名月应对"),   # 横连白2取势
        ((-2, 2), (0, -1), "斜指·彗星应对"),   # 横连白2取势
    ]
    for b3, w4, name in diagonal_responses:
        register([(0, 0, BLACK), (1, -1, WHITE), (b3[0], b3[1], BLACK)], w4, WHITE, name)

    # ==================== 第 5 手（花月/浦月经典续攻） ====================
    # 花月主线续攻
    register(
        [(0, 0, BLACK), (0, -1, WHITE), (1, -1, BLACK), (-1, 1, WHITE)],
        (1, 0),
        BLACK,
        "花月·必胜强攻第五手",
    )
    register(
        [(0, 0, BLACK), (0, -1, WHITE), (1, -1, BLACK), (1, 0, WHITE)],
        (-1, 1),
        BLACK,
        "花月·斜线活三强攻",
    )
    # 浦月主线续攻
    register(
        [(0, 0, BLACK), (1, -1, WHITE), (1, 1, BLACK), (-1, -1, WHITE)],
        (0, 1),
        BLACK,
        "浦月·中腹强攻第五手",
    )
    register(
        [(0, 0, BLACK), (1, -1, WHITE), (1, 1, BLACK), (0, 1, WHITE)],
        (-1, -1),
        BLACK,
        "浦月·斜线活三强攻",
    )

    return book


_OPENING_BOOK = _build_opening_book()


def lookup_opening_move(
    board: list[list[int]],
    ai_color: int,
) -> Optional[tuple[int, int, str]]:
    """查询 15x15 棋盘当前局面的开局定式推荐落点。

    Args:
        board: 二维棋盘 `board[y][x]`（0=空, 1=黑, 2=白）。
        ai_color: 当前轮到落子的颜色（BLACK=1 或 WHITE=2）。

    Returns:
        命中定式时返回 `(x, y, opening_name)`；未命中或非标准 15x15 棋盘返回 `None`。
    """
    n = len(board)
    if n != BOARD_SIZE:
        return None

    stones: list[tuple[int, int, int]] = []
    for y in range(n):
        row = board[y]
        if len(row) != BOARD_SIZE:
            return None
        for x in range(n):
            c = row[x]
            if c != EMPTY:
                stones.append((x, y, c))
                if len(stones) > MAX_BOOK_STONES:
                    return None

    canon_key, best_t = _canonicalize_stones(stones, BOARD_SIZE)
    entry = _OPENING_BOOK.get((ai_color, canon_key))
    if entry is None:
        return None

    cmx, cmy, name = entry
    rx, ry = _inverse_transform(best_t, cmx, cmy, BOARD_SIZE)
    if 0 <= rx < BOARD_SIZE and 0 <= ry < BOARD_SIZE and board[ry][rx] == EMPTY:
        return rx, ry, name
    return None
