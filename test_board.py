"""五子棋连线引擎本地模拟测试棋盘（独立 Tkinter 窗口）。

用途：
- 零风险在本地端到端测试屏幕标定、视觉识别（亮度模式 / 色彩吸管模式）与自动落子。
- 支持 3 套高仿真皮肤（wood / green / dark），一键切换不丢盘面。
- 内置轻量级陪练对手（可执白或执黑），开启后可直接与连线器自动完成整局对战。

运行方式：
    python test_board.py
    python test_board.py --skin wood
    python test_board.py --skin green
    python test_board.py --skin dark --opponent white
"""

from __future__ import annotations

import argparse
import ctypes
import math
import random
import sys
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.engine_base import BLACK, EMPTY, WHITE, check_winner

BOARD_SIZE = 15
CELL_SIZE = 38
BOARD_MARGIN = 44
STONE_RADIUS = 16
CLICK_TOLERANCE = 17.0  # 交叉点点击容错半径（像素）
BOT_DELAY_MS = 320      # 陪练落子延迟（毫秒），模拟真实对手节奏
COL_LABELS = "ABCDEFGHIJKLMNO"
STAR_POINTS = ((3, 3), (11, 3), (7, 7), (3, 11), (11, 11))


def enable_dpi_awareness() -> None:
    """启用 Windows DPI 感知，防止系统缩放导致截屏/点击坐标偏移。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


@dataclass(frozen=True)
class BoardSkin:
    """棋盘与界面配色方案。"""
    key: str
    name: str
    vision_tip: str
    window_bg: str
    panel_bg: str
    panel_border: str
    text_fg: str
    muted_fg: str
    btn_bg: str
    btn_fg: str
    btn_active_bg: str
    btn_active_fg: str
    board_frame: str
    board_bg: str
    grid_line: str
    border_line: str
    star_color: str
    coord_color: str
    shadow_color: str
    black_fill: str
    black_outline: str
    black_highlight: str
    white_fill: str
    white_outline: str
    white_highlight: str
    last_dot_color: str
    last_ring_color: str
    win_line_color: str
    hover_ring_color: str


SKINS: dict[str, BoardSkin] = {
    "wood": BoardSkin(
        key="wood",
        name="经典原木",
        vision_tip="经典原木黄（推荐测试：常规亮度阈值 luma 模式）",
        window_bg="#F3EDE2",
        panel_bg="#FAF6EE",
        panel_border="#DECDB4",
        text_fg="#2F2418",
        muted_fg="#76624B",
        btn_bg="#EAE0CF",
        btn_fg="#2F2418",
        btn_active_bg="#B6772E",
        btn_active_fg="#FFFFFF",
        board_frame="#8B5E34",
        board_bg="#CC9A52",
        grid_line="#4A341A",
        border_line="#362410",
        star_color="#543A1C",
        coord_color="#4E381E",
        shadow_color="#8C6530",
        black_fill="#18181C",
        black_outline="#0B0B0D",
        black_highlight="#4E4E58",
        white_fill="#F5F5F0",
        white_outline="#ACA495",
        white_highlight="#FFFFFF",
        last_dot_color="#E53935",
        last_ring_color="#FF5252",
        win_line_color="#E11D48",
        hover_ring_color="#6B4423",
    ),
    "green": BoardSkin(
        key="green",
        name="护眼墨绿",
        vision_tip="护眼墨绿棋盘（推荐测试：RGB 色彩 color 模式）",
        window_bg="#E8F1EC",
        panel_bg="#F2F8F5",
        panel_border="#C1D9CC",
        text_fg="#183326",
        muted_fg="#4A6E5C",
        btn_bg="#D6E8DF",
        btn_fg="#183326",
        btn_active_bg="#1F7A52",
        btn_active_fg="#FFFFFF",
        board_frame="#183B2A",
        board_bg="#2D684B",
        grid_line="#173A28",
        border_line="#0E291B",
        star_color="#143323",
        coord_color="#CFE5D8",
        shadow_color="#1D4732",
        black_fill="#16181A",
        black_outline="#090A0B",
        black_highlight="#494E54",
        white_fill="#F4F7F5",
        white_outline="#93ABA0",
        white_highlight="#FFFFFF",
        last_dot_color="#EF4444",
        last_ring_color="#FF6B6B",
        win_line_color="#FACC15",
        hover_ring_color="#BCE3CE",
    ),
    "dark": BoardSkin(
        key="dark",
        name="暗黑皮肤",
        vision_tip="暗黑主题棋盘（推荐测试：高难度吸管校准 color 模式）",
        window_bg="#181D26",
        panel_bg="#222936",
        panel_border="#343E52",
        text_fg="#E6EDF7",
        muted_fg="#94A3B8",
        btn_bg="#2E3748",
        btn_fg="#E2E8F0",
        btn_active_bg="#3B82F6",
        btn_active_fg="#FFFFFF",
        board_frame="#1E2532",
        board_bg="#343D4D",
        grid_line="#64748B",
        border_line="#8294AC",
        star_color="#8294AC",
        coord_color="#A8B6C8",
        shadow_color="#212733",
        black_fill="#111317",
        black_outline="#2E3644",
        black_highlight="#3E4656",
        white_fill="#EFF2F7",
        white_outline="#95A2B4",
        white_highlight="#FFFFFF",
        last_dot_color="#F43F5E",
        last_ring_color="#FB7185",
        win_line_color="#F59E0B",
        hover_ring_color="#93C5FD",
    ),
}


def find_winning_line(board: list[list[int]]) -> Optional[list[tuple[int, int]]]:
    """查找并返回首个五连（或更长连珠）的所有棋子坐标列表 [(x, y), ...]。"""
    n = len(board)
    directions = ((1, 0), (0, 1), (1, 1), (1, -1))
    for y in range(n):
        for x in range(n):
            color = board[y][x]
            if color == EMPTY:
                continue
            for dx, dy in directions:
                px, py = x - dx, y - dy
                if 0 <= px < n and 0 <= py < n and board[py][px] == color:
                    continue
                line = [(x, y)]
                nx, ny = x + dx, y + dy
                while 0 <= nx < n and 0 <= ny < n and board[ny][nx] == color:
                    line.append((nx, ny))
                    nx += dx
                    ny += dy
                if len(line) >= 5:
                    return line
    return None


class SimpleSparringBot:
    """内置轻量级陪练对手：优先必胜/必防，其次在局部热点附近带随机性落子。"""

    def __init__(self, seed: Optional[int] = None):
        self._rng = random.Random(seed)

    def choose_move(
        self,
        board: list[list[int]],
        color: int,
    ) -> Optional[tuple[int, int]]:
        n = len(board)
        occupied: list[tuple[int, int]] = []
        empties: list[tuple[int, int]] = []
        for y in range(n):
            for x in range(n):
                if board[y][x] == EMPTY:
                    empties.append((x, y))
                else:
                    occupied.append((x, y))

        if not empties:
            return None

        center = n // 2
        if not occupied:
            if self._rng.random() < 0.7:
                return (center, center)
            offsets = [
                (center + dx, center + dy)
                for dx in (-1, 0, 1)
                for dy in (-1, 0, 1)
                if 0 <= center + dx < n and 0 <= center + dy < n
            ]
            return self._rng.choice(offsets)

        candidates_set: set[tuple[int, int]] = set()
        for ox, oy in occupied:
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    nx, ny = ox + dx, oy + dy
                    if 0 <= nx < n and 0 <= ny < n and board[ny][nx] == EMPTY:
                        candidates_set.add((nx, ny))
        candidates = list(candidates_set) if candidates_set else empties

        opp = WHITE if color == BLACK else BLACK

        # 1. 一步成五直接取胜
        for x, y in candidates:
            board[y][x] = color
            won = check_winner(board) == color
            board[y][x] = EMPTY
            if won:
                return (x, y)

        # 2. 阻止对手一步成五
        urgent_blocks: list[tuple[int, int]] = []
        for x, y in candidates:
            board[y][x] = opp
            opp_won = check_winner(board) == opp
            board[y][x] = EMPTY
            if opp_won:
                urgent_blocks.append((x, y))
        if urgent_blocks:
            return self._rng.choice(urgent_blocks)

        # 3. 轻量局部启发式评分 + 适度随机性（让每局对局有变化）
        scored: list[tuple[float, tuple[int, int]]] = []
        for x, y in candidates:
            atk = self._evaluate_point(board, x, y, color)
            dfn = self._evaluate_point(board, x, y, opp)
            center_bias = max(0.0, 10.0 - (abs(x - center) + abs(y - center)))
            jitter = self._rng.uniform(0.0, 18.0)
            total = atk * 1.1 + dfn * 1.0 + center_bias + jitter
            scored.append((total, (x, y)))

        scored.sort(key=lambda item: item[0], reverse=True)
        top_k = scored[: min(3, len(scored))]
        weights = [max(1.0, len(top_k) - idx) for idx in range(len(top_k))]
        chosen = self._rng.choices(top_k, weights=weights, k=1)[0]
        return chosen[1]

    @staticmethod
    def _evaluate_point(
        board: list[list[int]],
        x: int,
        y: int,
        color: int,
    ) -> float:
        n = len(board)
        score = 0.0
        for dx, dy in ((1, 0), (0, 1), (1, 1), (1, -1)):
            count = 1
            open_ends = 0

            nx, ny = x + dx, y + dy
            while 0 <= nx < n and 0 <= ny < n and board[ny][nx] == color:
                count += 1
                nx += dx
                ny += dy
            if 0 <= nx < n and 0 <= ny < n and board[ny][nx] == EMPTY:
                open_ends += 1

            nx, ny = x - dx, y - dy
            while 0 <= nx < n and 0 <= ny < n and board[ny][nx] == color:
                count += 1
                nx -= dx
                ny -= dy
            if 0 <= nx < n and 0 <= ny < n and board[ny][nx] == EMPTY:
                open_ends += 1

            if count >= 5:
                score += 100000.0
            elif count == 4:
                score += 8000.0 if open_ends == 2 else (1200.0 if open_ends == 1 else 0.0)
            elif count == 3:
                score += 900.0 if open_ends == 2 else (150.0 if open_ends == 1 else 0.0)
            elif count == 2:
                score += 120.0 if open_ends == 2 else (25.0 if open_ends == 1 else 0.0)
            elif open_ends == 2:
                score += 8.0
        return score


class GomokuTestBoardApp:
    """高仿真本地五子棋模拟测试窗口。"""

    def __init__(
        self,
        root: tk.Tk,
        skin: str = "wood",
        opponent: str = "off",
        board_size: int = BOARD_SIZE,
    ):
        self.root = root
        self.board_size = board_size
        self.skin_key = skin if skin in SKINS else "wood"
        self.skin = SKINS[self.skin_key]

        self.cell_size = CELL_SIZE
        self.margin = BOARD_MARGIN
        self.canvas_size = self.margin * 2 + (self.board_size - 1) * self.cell_size

        # 棋盘核心状态
        self.board: list[list[int]] = [[EMPTY] * self.board_size for _ in range(self.board_size)]
        self.history: list[tuple[int, int, int]] = []  # (x, y, color)
        self.current_turn: int = BLACK
        self.winner: int = EMPTY
        self.winning_line: Optional[list[tuple[int, int]]] = None
        self.is_draw: bool = False
        self.hover_pos: Optional[tuple[int, int]] = None

        # 内置陪练状态
        self.bot = SimpleSparringBot()
        self._bot_after_id: Optional[str] = None
        self.sparring_enabled_var = tk.BooleanVar(value=(opponent in ("black", "white")))
        initial_bot_color = BLACK if opponent == "black" else WHITE
        self.sparring_color_var = tk.IntVar(value=initial_bot_color)

        # 界面组件引用
        self._skin_buttons: dict[str, tk.Button] = {}
        self._themed_frames: list[tk.Widget] = []
        self._themed_labels: list[tuple[tk.Label, str]] = []  # (widget, role)

        self._setup_window()
        self._build_ui()
        self._apply_theme()
        self._redraw_board()
        self._update_status_bar()
        self._maybe_schedule_bot_move()

    @property
    def black_count(self) -> int:
        return sum(1 for _, _, c in self.history if c == BLACK)

    @property
    def white_count(self) -> int:
        return sum(1 for _, _, c in self.history if c == WHITE)

    @property
    def last_move(self) -> Optional[tuple[int, int, int]]:
        return self.history[-1] if self.history else None

    @property
    def game_over(self) -> bool:
        return self.winner != EMPTY or self.is_draw

    def _setup_window(self) -> None:
        self.root.title("五子棋本地模拟测试棋盘 (Gomoku Sandbox)")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.destroy)
        self.root.bind("<Control-z>", lambda _e: self.undo())
        self.root.bind("<Control-Z>", lambda _e: self.undo())
        self.root.bind("<Key-1>", lambda _e: self.set_skin("wood"))
        self.root.bind("<Key-2>", lambda _e: self.set_skin("green"))
        self.root.bind("<Key-3>", lambda _e: self.set_skin("dark"))

    def _build_ui(self) -> None:
        self.main_container = tk.Frame(self.root, padx=14, pady=10)
        self.main_container.pack(fill=tk.BOTH, expand=True)

        # 第一行工具栏：对局控制 + 皮肤切换
        self.toolbar_row1 = tk.Frame(self.main_container, bd=0, highlightthickness=1, padx=10, pady=8)
        self.toolbar_row1.pack(fill=tk.X, pady=(0, 6))
        self._themed_frames.append(self.toolbar_row1)

        self.btn_restart = tk.Button(
            self.toolbar_row1,
            text="重开一局",
            command=self.restart,
            font=("Microsoft YaHei UI", 9, "bold"),
            relief=tk.FLAT,
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self.btn_restart.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_undo = tk.Button(
            self.toolbar_row1,
            text="悔棋",
            command=self.undo,
            font=("Microsoft YaHei UI", 9),
            relief=tk.FLAT,
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self.btn_undo.pack(side=tk.LEFT, padx=(0, 12))

        self.lbl_skin_title = tk.Label(
            self.toolbar_row1,
            text="棋盘皮肤：",
            font=("Microsoft YaHei UI", 9),
        )
        self.lbl_skin_title.pack(side=tk.LEFT, padx=(4, 4))
        self._themed_labels.append((self.lbl_skin_title, "muted"))

        for key in ("wood", "green", "dark"):
            skin_obj = SKINS[key]
            btn = tk.Button(
                self.toolbar_row1,
                text=f"{skin_obj.name} ({key})",
                command=lambda k=key: self.set_skin(k),
                font=("Microsoft YaHei UI", 9),
                relief=tk.FLAT,
                padx=10,
                pady=4,
                cursor="hand2",
            )
            btn.pack(side=tk.LEFT, padx=3)
            self._skin_buttons[key] = btn

        # 第二行工具栏：内置陪练对手开关
        self.toolbar_row2 = tk.Frame(self.main_container, bd=0, highlightthickness=1, padx=10, pady=7)
        self.toolbar_row2.pack(fill=tk.X, pady=(0, 8))
        self._themed_frames.append(self.toolbar_row2)

        self.chk_sparring = tk.Checkbutton(
            self.toolbar_row2,
            text="开启内置陪练对手（自动应手对战）",
            variable=self.sparring_enabled_var,
            command=self._on_sparring_changed,
            font=("Microsoft YaHei UI", 9, "bold"),
            cursor="hand2",
        )
        self.chk_sparring.pack(side=tk.LEFT)

        self.rb_bot_white = tk.Radiobutton(
            self.toolbar_row2,
            text="陪练执白",
            variable=self.sparring_color_var,
            value=WHITE,
            command=self._on_sparring_changed,
            font=("Microsoft YaHei UI", 9),
            cursor="hand2",
        )
        self.rb_bot_white.pack(side=tk.LEFT, padx=(14, 4))

        self.rb_bot_black = tk.Radiobutton(
            self.toolbar_row2,
            text="陪练执黑",
            variable=self.sparring_color_var,
            value=BLACK,
            command=self._on_sparring_changed,
            font=("Microsoft YaHei UI", 9),
            cursor="hand2",
        )
        self.rb_bot_black.pack(side=tk.LEFT, padx=(4, 8))

        self.lbl_sparring_state = tk.Label(
            self.toolbar_row2,
            text="",
            font=("Microsoft YaHei UI", 9),
        )
        self.lbl_sparring_state.pack(side=tk.RIGHT)
        self._themed_labels.append((self.lbl_sparring_state, "muted"))

        # 状态信息栏：轮次、黑白计数、最后落子
        self.status_bar = tk.Frame(self.main_container, bd=0, highlightthickness=1, padx=12, pady=7)
        self.status_bar.pack(fill=tk.X, pady=(0, 8))
        self._themed_frames.append(self.status_bar)

        self.lbl_turn = tk.Label(
            self.status_bar,
            text="",
            font=("Microsoft YaHei UI", 10, "bold"),
        )
        self.lbl_turn.pack(side=tk.LEFT)
        self._themed_labels.append((self.lbl_turn, "text"))

        self.lbl_counts = tk.Label(
            self.status_bar,
            text="",
            font=("Microsoft YaHei UI", 9),
        )
        self.lbl_counts.pack(side=tk.RIGHT)
        self._themed_labels.append((self.lbl_counts, "muted"))

        # 棋盘外框与画布
        self.board_outer_frame = tk.Frame(self.main_container, padx=4, pady=4)
        self.board_outer_frame.pack()

        self.canvas = tk.Canvas(
            self.board_outer_frame,
            width=self.canvas_size,
            height=self.canvas_size,
            highlightthickness=0,
            cursor="hand2",
        )
        self.canvas.pack()
        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self.canvas.bind("<Motion>", self._on_canvas_motion)
        self.canvas.bind("<Leave>", self._on_canvas_leave)

        # 底部提示条
        self.lbl_footer = tk.Label(
            self.main_container,
            text="",
            font=("Microsoft YaHei UI", 8),
            pady=6,
        )
        self.lbl_footer.pack(fill=tk.X)
        self._themed_labels.append((self.lbl_footer, "muted"))

    def _apply_theme(self) -> None:
        s = self.skin
        self.root.configure(bg=s.window_bg)
        self.main_container.configure(bg=s.window_bg)
        self.board_outer_frame.configure(bg=s.board_frame)
        self.canvas.configure(bg=s.board_bg)

        for frame in self._themed_frames:
            frame.configure(bg=s.panel_bg, highlightbackground=s.panel_border)

        for label, role in self._themed_labels:
            parent_bg = s.window_bg if label is self.lbl_footer else s.panel_bg
            fg = s.text_fg if role == "text" else s.muted_fg
            label.configure(bg=parent_bg, fg=fg)

        for btn in (self.btn_restart, self.btn_undo):
            btn.configure(
                bg=s.btn_bg,
                fg=s.btn_fg,
                activebackground=s.btn_active_bg,
                activeforeground=s.btn_active_fg,
            )

        for key, btn in self._skin_buttons.items():
            is_active = key == self.skin_key
            btn.configure(
                bg=s.btn_active_bg if is_active else s.btn_bg,
                fg=s.btn_active_fg if is_active else s.btn_fg,
                activebackground=s.btn_active_bg,
                activeforeground=s.btn_active_fg,
                font=("Microsoft YaHei UI", 9, "bold" if is_active else "normal"),
            )

        for widget in (self.chk_sparring, self.rb_bot_white, self.rb_bot_black):
            widget.configure(
                bg=s.panel_bg,
                fg=s.text_fg,
                activebackground=s.panel_bg,
                activeforeground=s.text_fg,
                selectcolor=s.panel_bg,
            )

        self.lbl_footer.configure(
            text=f"{s.vision_tip}  |  提示：标定左上角 A15 与右下角 O1 交叉点即可连线自动对战"
        )

    def grid_to_pixel(self, x: int, y: int) -> tuple[float, float]:
        """棋盘逻辑坐标 (0..14, 0..14) 转画布像素坐标。"""
        px = self.margin + x * self.cell_size
        py = self.margin + y * self.cell_size
        return float(px), float(py)

    def pixel_to_grid(self, px: float, py: float) -> Optional[tuple[int, int]]:
        """画布像素坐标转最近交叉点；超出容错半径则返回 None。"""
        gx = int(round((px - self.margin) / self.cell_size))
        gy = int(round((py - self.margin) / self.cell_size))
        if not (0 <= gx < self.board_size and 0 <= gy < self.board_size):
            return None
        cx, cy = self.grid_to_pixel(gx, gy)
        if math.hypot(px - cx, py - cy) <= CLICK_TOLERANCE:
            return (gx, gy)
        return None

    def set_skin(self, skin_key: str) -> None:
        """一键切换棋盘皮肤，保留当前对局与落子记录。"""
        if skin_key not in SKINS:
            return
        self.skin_key = skin_key
        self.skin = SKINS[skin_key]
        self._apply_theme()
        self._redraw_board()

    def _cancel_bot_timer(self) -> None:
        if self._bot_after_id is not None:
            try:
                self.root.after_cancel(self._bot_after_id)
            except Exception:
                pass
            self._bot_after_id = None

    def _is_bot_turn(self) -> bool:
        return (
            not self.game_over
            and self.sparring_enabled_var.get()
            and self.current_turn == self.sparring_color_var.get()
        )

    def _on_sparring_changed(self) -> None:
        self._cancel_bot_timer()
        self._update_status_bar()
        self._maybe_schedule_bot_move()

    def _maybe_schedule_bot_move(self) -> None:
        if not self._is_bot_turn():
            return
        self._cancel_bot_timer()
        self.lbl_sparring_state.configure(text="陪练思考中...")
        self._bot_after_id = self.root.after(BOT_DELAY_MS, self._execute_bot_move)

    def _execute_bot_move(self) -> None:
        self._bot_after_id = None
        if not self._is_bot_turn():
            self._update_status_bar()
            return
        move = self.bot.choose_move(self.board, self.current_turn)
        if move is not None:
            self.place_stone(move[0], move[1], from_bot=True)

    def place_stone(self, x: int, y: int, *, from_bot: bool = False) -> bool:
        """在 (x, y) 落下一子并更新胜负、绘制与陪练调度。"""
        if self.game_over:
            return False
        if not (0 <= x < self.board_size and 0 <= y < self.board_size):
            return False
        if self.board[y][x] != EMPTY:
            return False
        if not from_bot and self._is_bot_turn():
            return False

        color = self.current_turn
        self.board[y][x] = color
        self.history.append((x, y, color))
        self.hover_pos = None

        winner = check_winner(self.board)
        if winner != EMPTY:
            self.winner = winner
            self.winning_line = find_winning_line(self.board)
        elif len(self.history) >= self.board_size * self.board_size:
            self.is_draw = True
        else:
            self.current_turn = WHITE if color == BLACK else BLACK

        self._redraw_board()
        self._update_status_bar()
        self._maybe_schedule_bot_move()
        return True

    def undo(self) -> bool:
        """悔棋：开启陪练时优先回退至玩家回合；未开陪练时回退一步。"""
        self._cancel_bot_timer()
        if not self.history:
            return False

        steps = 1
        if self.sparring_enabled_var.get():
            bot_color = self.sparring_color_var.get()
            if self.history[-1][2] == bot_color and len(self.history) >= 2:
                steps = 2

        for _ in range(steps):
            if not self.history:
                break
            lx, ly, _ = self.history.pop()
            self.board[ly][lx] = EMPTY

        self.winner = EMPTY
        self.winning_line = None
        self.is_draw = False
        self.hover_pos = None
        self.current_turn = BLACK if len(self.history) % 2 == 0 else WHITE

        self._redraw_board()
        self._update_status_bar()
        self._maybe_schedule_bot_move()
        return True

    def restart(self) -> None:
        """清空棋盘重开一局。"""
        self._cancel_bot_timer()
        self.board = [[EMPTY] * self.board_size for _ in range(self.board_size)]
        self.history.clear()
        self.current_turn = BLACK
        self.winner = EMPTY
        self.winning_line = None
        self.is_draw = False
        self.hover_pos = None

        self._redraw_board()
        self._update_status_bar()
        self._maybe_schedule_bot_move()

    def _on_canvas_click(self, event: tk.Event) -> None:
        pos = self.pixel_to_grid(event.x, event.y)
        if pos is None:
            return
        self.place_stone(pos[0], pos[1], from_bot=False)

    def _on_canvas_motion(self, event: tk.Event) -> None:
        if self.game_over or self._is_bot_turn():
            if self.hover_pos is not None:
                self.hover_pos = None
                self._draw_hover_indicator()
            return
        pos = self.pixel_to_grid(event.x, event.y)
        if pos is not None and self.board[pos[1]][pos[0]] != EMPTY:
            pos = None
        if pos != self.hover_pos:
            self.hover_pos = pos
            self._draw_hover_indicator()

    def _on_canvas_leave(self, _event: tk.Event) -> None:
        if self.hover_pos is not None:
            self.hover_pos = None
            self._draw_hover_indicator()

    def _update_status_bar(self) -> None:
        if self.winner == BLACK:
            turn_text = "★ 对局结束：黑方五连获胜！"
        elif self.winner == WHITE:
            turn_text = "★ 对局结束：白方五连获胜！"
        elif self.is_draw:
            turn_text = "对局结束：平局（棋盘已满）"
        elif self.current_turn == BLACK:
            turn_text = "● 当前轮次：黑方落子"
        else:
            turn_text = "○ 当前轮次：白方落子"

        self.lbl_turn.configure(text=turn_text)

        if self.last_move is not None:
            lx, ly, _ = self.last_move
            coord_str = f"{COL_LABELS[lx]}{self.board_size - ly}"
        else:
            coord_str = "--"

        self.lbl_counts.configure(
            text=f"黑子：{self.black_count}  |  白子：{self.white_count}  |  步数：{len(self.history)}  |  末手：{coord_str}"
        )

        if not self.sparring_enabled_var.get():
            self.lbl_sparring_state.configure(text="自由双人模式")
        else:
            side = "执白" if self.sparring_color_var.get() == WHITE else "执黑"
            state = "已结束" if self.game_over else ("思考中..." if self._is_bot_turn() else "待命中")
            self.lbl_sparring_state.configure(text=f"陪练({side})：{state}")

    def _redraw_board(self) -> None:
        c = self.canvas
        s = self.skin
        c.delete("all")

        start = self.margin
        end = self.margin + (self.board_size - 1) * self.cell_size

        # 1. 棋盘网格线（外框稍粗，内部 1px 清晰锐利，便于边缘/霍夫检测）
        for i in range(self.board_size):
            pos = start + i * self.cell_size
            is_edge = i == 0 or i == self.board_size - 1
            width = 2 if is_edge else 1
            color = s.border_line if is_edge else s.grid_line
            c.create_line(start, pos, end, pos, fill=color, width=width)
            c.create_line(pos, start, pos, end, fill=color, width=width)

        # 2. 星位与天元（半径 3px，不影响空位中心采样）
        for sx, sy in STAR_POINTS:
            if sx < self.board_size and sy < self.board_size:
                cx, cy = self.grid_to_pixel(sx, sy)
                c.create_oval(
                    cx - 3, cy - 3, cx + 3, cy + 3,
                    fill=s.star_color, outline="",
                )

        # 3. 四周棋盘坐标（A-O / 15-1）
        coord_font = ("Consolas", 9, "bold")
        for i in range(self.board_size):
            pos = start + i * self.cell_size
            col_text = COL_LABELS[i] if i < len(COL_LABELS) else str(i + 1)
            row_text = str(self.board_size - i)
            c.create_text(pos, start - 24, text=col_text, fill=s.coord_color, font=coord_font)
            c.create_text(pos, end + 24, text=col_text, fill=s.coord_color, font=coord_font)
            c.create_text(start - 25, pos, text=row_text, fill=s.coord_color, font=coord_font)
            c.create_text(end + 25, pos, text=row_text, fill=s.coord_color, font=coord_font)

        # 4. 棋子绘制（高光偏置在左上外缘，确保中心 9x9 像素区域颜色纯净稳定）
        for x, y, color in self.history:
            self._draw_stone(x, y, color)

        # 5. 最后落子红点标识（2px 紧凑红点 + 外缘细红圈，肉眼醒目且不破坏中心采样）
        if self.last_move is not None:
            lx, ly, _ = self.last_move
            cx, cy = self.grid_to_pixel(lx, ly)
            c.create_oval(
                cx - STONE_RADIUS + 2,
                cy - STONE_RADIUS + 2,
                cx + STONE_RADIUS - 2,
                cy + STONE_RADIUS - 2,
                outline=s.last_ring_color,
                width=1.5,
            )
            c.create_oval(
                cx - 2,
                cy - 2,
                cx + 2,
                cy + 2,
                fill=s.last_dot_color,
                outline="",
            )

        # 6. 五连胜负高亮划线提示
        if self.winning_line and len(self.winning_line) >= 5:
            x0, y0 = self.grid_to_pixel(*self.winning_line[0])
            x1, y1 = self.grid_to_pixel(*self.winning_line[-1])
            c.create_line(
                x0, y0, x1, y1,
                fill=s.win_line_color,
                width=4,
                capstyle=tk.ROUND,
            )
            for wx, wy in self.winning_line:
                cx, cy = self.grid_to_pixel(wx, wy)
                c.create_oval(
                    cx - STONE_RADIUS - 2,
                    cy - STONE_RADIUS - 2,
                    cx + STONE_RADIUS + 2,
                    cy + STONE_RADIUS + 2,
                    outline=s.win_line_color,
                    width=2,
                )

        self._draw_hover_indicator()

    def _draw_stone(self, x: int, y: int, color: int) -> None:
        c = self.canvas
        s = self.skin
        cx, cy = self.grid_to_pixel(x, y)
        r = STONE_RADIUS

        # 底部微弱投影
        c.create_oval(
            cx - r + 2, cy - r + 2, cx + r + 2, cy + r + 2,
            fill=s.shadow_color, outline="",
        )

        if color == BLACK:
            fill, outline, highlight = s.black_fill, s.black_outline, s.black_highlight
        else:
            fill, outline, highlight = s.white_fill, s.white_outline, s.white_highlight

        # 棋子主体
        c.create_oval(
            cx - r, cy - r, cx + r, cy + r,
            fill=fill, outline=outline, width=1,
        )
        # 左上外缘小高光（避开中心 9x9 视觉识别采样区）
        c.create_oval(
            cx - 10, cy - 10, cx - 5, cy - 5,
            fill=highlight, outline="",
        )

    def _draw_hover_indicator(self) -> None:
        self.canvas.delete("hover")
        if self.hover_pos is None or self.game_over:
            return
        cx, cy = self.grid_to_pixel(*self.hover_pos)
        r = STONE_RADIUS
        self.canvas.create_oval(
            cx - r, cy - r, cx + r, cy + r,
            outline=self.skin.hover_ring_color,
            width=1.5,
            dash=(4, 3),
            tags="hover",
        )

    def destroy(self) -> None:
        """安全释放定时任务并关闭窗口。"""
        self._cancel_bot_timer()
        try:
            if self.root.winfo_exists():
                self.root.destroy()
        except Exception:
            pass


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="五子棋连线引擎本地模拟测试棋盘（支持 wood / green / dark 皮肤切换与内置陪练）",
    )
    parser.add_argument(
        "--skin",
        choices=("wood", "green", "dark"),
        default="wood",
        help="启动时的棋盘皮肤主题：wood（原木黄）/ green（护眼墨绿）/ dark（暗黑皮肤）",
    )
    parser.add_argument(
        "--opponent",
        choices=("off", "white", "black"),
        default="off",
        help="是否默认开启内置陪练对手：off（关闭）/ white（陪练执白）/ black（陪练执黑）",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> None:
    enable_dpi_awareness()
    args = parse_args(argv)
    root = tk.Tk()
    GomokuTestBoardApp(root, skin=args.skin, opponent=args.opponent)
    root.mainloop()


if __name__ == "__main__":
    main()
