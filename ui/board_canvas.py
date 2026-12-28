"""『砚木 · 棋舍』仿真榧木棋盘与实时视觉透视画布组件。

独立提供 ``GomokuBoardCanvas(tk.Frame)``，融合东方棋馆器物美学：
- 柔和多层暖调投影 + 实体木质倒角边框 + 细腻低对比度横向榧木木纹；
- 那智黑石（哑光炭黑双层柔灰高光）与蛤碁石白子（温润暖白微弧光泽）；
- 克制对局标记：朱砂印泥最近落子环、四角准星括号推荐点、五连胜招朱砂线；
- 实时视觉识别透视调试视图（LANCZOS 等比缩放居中 + PhotoImage 强引用防 GC）。
"""

from __future__ import annotations

import math
import tkinter as tk
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

try:
    import numpy as np
except Exception:  # pragma: no cover - 可选依赖降级
    np = None  # type: ignore[assignment]

try:
    from PIL import Image, ImageTk
except Exception:  # pragma: no cover - 可选依赖降级
    Image = None  # type: ignore[assignment]
    ImageTk = None  # type: ignore[assignment]

from core.engine_base import BLACK, EMPTY, WHITE
from ui.theme import DEFAULT_THEME, FONT_MONO, FONT_UI, Theme, blend_hex
from ui.widgets import RoundedRect, _measure_text

_SURFACE_KEYS: Tuple[str, ...] = ("bg_root", "bg_panel", "bg_subtle", "bg_input")


def _extract_xy(item: Any) -> Optional[Tuple[int, int]]:
    """从 EngineMove 或 (x, y) 二元组安全提取整数坐标 (col, row)。"""
    if item is None:
        return None
    if hasattr(item, "x") and hasattr(item, "y"):
        try:
            return int(item.x), int(item.y)
        except (TypeError, ValueError):
            return None
    if isinstance(item, (tuple, list)) and len(item) >= 2:
        try:
            return int(item[0]), int(item[1])
        except (TypeError, ValueError):
            return None
    return None


def _star_points_for_size(board_size: int) -> list[Tuple[int, int]]:
    """返回标准棋盘尺寸对应的星位与天元坐标。"""
    if board_size == 15:
        return [(3, 3), (11, 3), (7, 7), (3, 11), (11, 11)]
    if board_size == 19:
        return [
            (3, 3), (9, 3), (15, 3),
            (3, 9), (9, 9), (15, 9),
            (3, 15), (9, 15), (15, 15),
        ]
    if board_size == 13:
        return [(3, 3), (9, 3), (6, 6), (3, 9), (9, 9)]
    if board_size >= 9:
        mid = board_size // 2
        return [(mid, mid)]
    return []


def _find_winning_line(
    board: Sequence[Sequence[int]],
    winner: int,
) -> Optional[Tuple[Tuple[int, int], Tuple[int, int]]]:
    """查找获胜方连成五子（或长连）的起止坐标 ((x1, y1), (x2, y2))。"""
    if winner not in (BLACK, WHITE) or not board:
        return None
    rows = len(board)
    directions = ((1, 0), (0, 1), (1, 1), (1, -1))
    best_line: Optional[Tuple[Tuple[int, int], Tuple[int, int]]] = None
    best_len = 4

    for y in range(rows):
        row = board[y]
        cols = len(row)
        for x in range(cols):
            if row[x] != winner:
                continue
            for dx, dy in directions:
                px, py = x - dx, y - dy
                if 0 <= py < rows and 0 <= px < len(board[py]) and board[py][px] == winner:
                    continue
                cnt = 1
                ex, ey = x, y
                nx, ny = x + dx, y + dy
                while 0 <= ny < rows and 0 <= nx < len(board[ny]) and board[ny][nx] == winner:
                    cnt += 1
                    ex, ey = nx, ny
                    nx += dx
                    ny += dy
                if cnt > best_len:
                    best_len = cnt
                    best_line = ((x, y), (ex, ey))
    return best_line


class GomokuBoardCanvas(tk.Frame):
    """仿真榧木棋盘与透视调试画布组件。"""

    def __init__(
        self,
        parent: tk.Misc,
        theme: Theme = DEFAULT_THEME,
        board_size: int = 15,
        bg_key: Optional[str] = None,
    ) -> None:
        self._theme: Theme = theme
        self._bg_key: Optional[str] = self._detect_surface_key(parent, theme, bg_key)
        surface_bg = self._resolve_surface_bg(parent)

        super().__init__(parent, bg=surface_bg, highlightthickness=0, bd=0)

        self.board_size: int = max(5, int(board_size))
        self._board: list[list[int]] = [
            [EMPTY] * self.board_size for _ in range(self.board_size)
        ]
        self._recommended_move: Optional[Any] = None
        self._last_played: Optional[Tuple[int, int]] = None
        self._winner: int = EMPTY
        self._annotated_rgb: Optional[Any] = None
        self._occluded: bool = False
        self._perspective_mode: bool = False
        self._show_move_numbers: bool = True
        self._move_numbers: Dict[Tuple[int, int], int] = {}
        self._replay_step: Optional[int] = None
        self._total_steps: int = 0

        # 透视模式 PhotoImage 强引用，防止被 Python GC 回收导致画布空白
        self._preview_photo: Optional[Any] = None

        self.canvas = tk.Canvas(
            self,
            bg=surface_bg,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", self._on_configure)

    # ------------------------------------------------------------------
    # 表面底色与主题同步
    # ------------------------------------------------------------------
    @staticmethod
    def _detect_surface_key(
        parent: tk.Misc,
        theme: Theme,
        explicit_key: Optional[str],
    ) -> Optional[str]:
        if explicit_key and hasattr(theme, explicit_key):
            return explicit_key
        try:
            parent_bg = str(parent.cget("bg")).strip().lower()
        except (tk.TclError, AttributeError):
            return "bg_root"
        for key in _SURFACE_KEYS:
            if str(getattr(theme, key)).strip().lower() == parent_bg:
                return key
        return "bg_root"

    def _resolve_surface_bg(self, parent: Optional[tk.Misc] = None) -> str:
        if self._bg_key and hasattr(self._theme, self._bg_key):
            return str(getattr(self._theme, self._bg_key))
        target = parent if parent is not None else self.master
        try:
            if target is not None:
                return str(target.cget("bg"))
        except (tk.TclError, AttributeError):
            pass
        return self._theme.bg_root

    def apply_theme(self, theme: Theme, bg_key: Optional[str] = None) -> None:
        """切换界面主题并立刻重绘棋盘或透视画布。"""
        self._theme = theme
        if bg_key and hasattr(theme, bg_key):
            self._bg_key = bg_key
        surface_bg = self._resolve_surface_bg()
        try:
            super().configure(bg=surface_bg)
            self.canvas.configure(bg=surface_bg)
        except tk.TclError:
            return
        self.redraw()

    def set_perspective_mode(self, enabled: bool) -> None:
        """切换矢量榧木棋盘模式与实时视觉识别透视模式。"""
        self._perspective_mode = bool(enabled)
        if not self._perspective_mode:
            self._preview_photo = None
        self.redraw()

    def set_show_move_numbers(self, enabled: bool) -> None:
        """切换是否在棋子表面绘制手数编号（1, 2, 3...）。"""
        self._show_move_numbers = bool(enabled)
        self.redraw()

    @property
    def show_move_numbers(self) -> bool:
        return self._show_move_numbers

    def update_board(
        self,
        board: Sequence[Sequence[int]],
        recommended_move: Optional[Any] = None,
        last_played: Optional[Any] = None,
        winner: int = 0,
        annotated_rgb: Optional[Any] = None,
        occluded: bool = False,
        move_numbers: Optional[Mapping[Tuple[int, int], int]] = None,
        replay_step: Optional[int] = None,
        total_steps: int = 0,
    ) -> None:
        """更新对局状态、手数编号、复盘步数、透视图像与标记，并触发即时重绘。"""
        if board is not None and len(board) >= 5:
            self._board = [list(row) for row in board]
            self.board_size = len(self._board)
        self._recommended_move = recommended_move
        self._last_played = _extract_xy(last_played)
        self._winner = int(winner or EMPTY)
        self._annotated_rgb = annotated_rgb
        self._occluded = bool(occluded)

        normalized_nums: Dict[Tuple[int, int], int] = {}
        if move_numbers:
            for pos, step_num in move_numbers.items():
                xy = _extract_xy(pos)
                if xy is None:
                    continue
                try:
                    n_val = int(step_num)
                except (TypeError, ValueError):
                    continue
                if n_val > 0:
                    normalized_nums[xy] = n_val
        self._move_numbers = normalized_nums
        self._replay_step = None if replay_step is None else max(0, int(replay_step))
        self._total_steps = max(0, int(total_steps or 0))
        self.redraw()

    def redraw(self) -> None:
        """根据当前模式与画布实际尺寸重绘内容。"""
        try:
            if not self.canvas.winfo_exists():
                return
            self.canvas.delete("all")
        except tk.TclError:
            return

        if self._perspective_mode:
            self._draw_perspective_view()
        else:
            self._draw_kaya_board()

    def _on_configure(self, _event: tk.Event) -> None:
        self.redraw()

    # ------------------------------------------------------------------
    # 仿真榧木棋盘绘制
    # ------------------------------------------------------------------
    def _draw_kaya_board(self) -> None:
        c = self.canvas
        t = self._theme
        surface_bg = self._resolve_surface_bg()

        cw = max(240, c.winfo_width())
        ch = max(240, c.winfo_height())

        pad = max(14.0, min(cw, ch) * 0.032)
        side = max(196.0, min(cw, ch) - 2.0 * pad)
        ox = (cw - side) * 0.5
        oy = (ch - side) * 0.5
        corner_r = max(6.0, min(11.0, side * 0.016))

        # 1) 柔和多层暖调外投影（与纸面/墨砚底色自然融合）
        shadow_layers = (
            (side * 0.011, side * 0.014, 3.0, 0.24),
            (side * 0.008, side * 0.010, 1.4, 0.48),
            (side * 0.004, side * 0.006, 0.0, 0.78),
        )
        for dx, dy, expand, alpha in shadow_layers:
            shade = blend_hex(surface_bg, t.board_shadow, alpha)
            RoundedRect(
                c,
                ox + dx - expand,
                oy + dy - expand,
                ox + side + dx + expand,
                oy + side + dy + expand,
                radius=corner_r + expand * 0.6,
                fill=shade,
                outline="",
            )

        # 2) 温润木质外框（实木倒角质感）
        outer_border_col = blend_hex(t.board_outer, "#24160A", 0.28)
        RoundedRect(
            c,
            ox,
            oy,
            ox + side,
            oy + side,
            radius=corner_r,
            fill=t.board_outer,
            outline=outer_border_col,
            width=1.2,
        )

        # 外框上/左极淡受光棱边
        bevel_hi = blend_hex(t.board_outer, "#FFF3DC", 0.20)
        c.create_line(
            ox + corner_r,
            oy + 1.4,
            ox + side - corner_r,
            oy + 1.4,
            fill=bevel_hi,
            width=1.0,
        )
        c.create_line(
            ox + 1.4,
            oy + corner_r,
            ox + 1.4,
            oy + side - corner_r,
            fill=bevel_hi,
            width=1.0,
        )

        # 3) 主榧木盘面（内嵌木板 + 细腻低对比横向木纹）
        frame_w = max(5.5, min(10.0, side * 0.014))
        ix1 = ox + frame_w
        iy1 = oy + frame_w
        ix2 = ox + side - frame_w
        iy2 = oy + side - frame_w
        inner_side = ix2 - ix1
        inner_r = max(2.5, corner_r - frame_w * 0.45)

        seam_col = blend_hex(t.board_outer, "#2A1B0E", 0.36)
        RoundedRect(
            c,
            ix1,
            iy1,
            ix2,
            iy2,
            radius=inner_r,
            fill=t.board_wood,
            outline=seam_col,
            width=1.0,
        )

        self._draw_wood_grain(c, ix1 + 1.5, iy1 + 1.5, ix2 - 1.5, iy2 - 1.5)

        # 盘面内缘极柔和明暗过渡线
        inner_hi = blend_hex(t.board_wood, "#FFF7E5", 0.24)
        inner_lo = blend_hex(t.board_wood, t.board_outer, 0.24)
        c.create_line(ix1 + inner_r, iy1 + 1.2, ix2 - inner_r, iy1 + 1.2, fill=inner_hi, width=1.0)
        c.create_line(ix1 + 1.2, iy1 + inner_r, ix1 + 1.2, iy2 - inner_r, fill=inner_hi, width=1.0)
        c.create_line(ix1 + inner_r, iy2 - 1.2, ix2 - inner_r, iy2 - 1.2, fill=inner_lo, width=1.0)
        c.create_line(ix2 - 1.2, iy1 + inner_r, ix2 - 1.2, iy2 - inner_r, fill=inner_lo, width=1.0)

        # 4) 网格线、外框粗线与标准星位
        n = max(5, self.board_size)
        margin = max(24.0, inner_side * 0.082)
        grid_span = inner_side - 2.0 * margin
        step = grid_span / (n - 1)
        x0 = ix1 + margin
        y0 = iy1 + margin
        x1 = x0 + grid_span
        y1 = y0 + grid_span

        for i in range(1, n - 1):
            gx = x0 + i * step
            gy = y0 + i * step
            c.create_line(gx, y0, gx, y1, fill=t.board_line, width=1.0)
            c.create_line(x0, gy, x1, gy, fill=t.board_line, width=1.0)

        # 外框粗 1.8px（整框绘制确保四角严丝合缝）
        c.create_rectangle(x0, y0, x1, y1, outline=t.board_line, width=1.8)

        # 天元与四角星位
        sr = max(2.6, min(4.3, step * 0.115))
        for sx, sy in _star_points_for_size(n):
            px = x0 + sx * step
            py = y0 + sy * step
            c.create_oval(
                px - sr,
                py - sr,
                px + sr,
                py + sr,
                fill=t.board_line,
                outline="",
            )

        # 5) 雅致等宽坐标刻度（横向 A–O，纵向 15–1，随画布自适应）
        coord_px = max(7, min(11, int(round(step * 0.27))))
        coord_font = (FONT_MONO, coord_px, "normal")
        top_y = y0 - margin * 0.50
        bot_y = y1 + margin * 0.50
        left_x = x0 - margin * 0.52
        right_x = x1 + margin * 0.52
        for i in range(n):
            gx = x0 + i * step
            gy = y0 + i * step
            col_label = chr(65 + i) if i < 26 else str(i + 1)
            row_label = str(n - i)
            c.create_text(gx, top_y, text=col_label, fill=t.board_coord, font=coord_font)
            c.create_text(gx, bot_y, text=col_label, fill=t.board_coord, font=coord_font)
            c.create_text(left_x, gy, text=row_label, fill=t.board_coord, font=coord_font)
            c.create_text(right_x, gy, text=row_label, fill=t.board_coord, font=coord_font)

        # 6) 那智黑石 & 蛤碁石白子
        stone_r = step * 0.445
        board = self._board
        for row in range(min(n, len(board))):
            row_cells = board[row]
            for col in range(min(n, len(row_cells))):
                cell = row_cells[col]
                if cell not in (BLACK, WHITE):
                    continue
                px = x0 + col * step
                py = y0 + row * step
                self._draw_stone(c, px, py, stone_r, cell)

        # 7) 五连胜招朱砂细线
        if self._winner in (BLACK, WHITE):
            win_line = _find_winning_line(board, self._winner)
            if win_line is not None:
                self._draw_winning_line(c, x0, y0, step, win_line)

        # 8) 棋子手数编号（自适应字号、不拥挤；最近一手/当前复盘手朱砂高亮并配内缘细环）
        highlighted_pos: Optional[Tuple[int, int]] = self._last_played
        if self._replay_step is not None and self._replay_step > 0 and self._move_numbers:
            for pos, num in self._move_numbers.items():
                if num == self._replay_step:
                    highlighted_pos = pos
                    break

        numbered_highlight_drawn = False
        if self._show_move_numbers and self._move_numbers and stone_r >= 7.0:
            for row in range(min(n, len(board))):
                row_cells = board[row]
                for col in range(min(n, len(row_cells))):
                    cell = row_cells[col]
                    if cell not in (BLACK, WHITE):
                        continue
                    move_num = self._move_numbers.get((col, row))
                    if move_num is None:
                        continue
                    px = x0 + col * step
                    py = y0 + row * step
                    is_hi = highlighted_pos == (col, row)
                    self._draw_move_number(c, px, py, stone_r, cell, move_num, is_highlight=is_hi)
                    if is_hi:
                        numbered_highlight_drawn = True

        # 9) 最近落子朱砂印泥圆环（若该子未绘制手数高亮，则绘制经典中心朱砂小环）
        if highlighted_pos is not None and not numbered_highlight_drawn:
            lx, ly = highlighted_pos
            if 0 <= lx < n and 0 <= ly < n:
                px = x0 + lx * step
                py = y0 + ly * step
                cell_at_last = (
                    board[ly][lx]
                    if ly < len(board) and lx < len(board[ly])
                    else EMPTY
                )
                self._draw_last_move_marker(c, px, py, stone_r, cell_at_last)

        # 10) AI 推荐点（克制朱砂圆环 + 精致四角准星括号，绝不印 "AI"）
        rec_xy = _extract_xy(self._recommended_move)
        if rec_xy is not None:
            mx, my = rec_xy
            if 0 <= mx < n and 0 <= my < n:
                px = x0 + mx * step
                py = y0 + my * step
                cell_at_rec = (
                    board[my][mx]
                    if my < len(board) and mx < len(board[my])
                    else EMPTY
                )
                self._draw_recommended_marker(c, px, py, stone_r, cell_at_rec)

        # 11) 复盘态左上外缘优雅小标
        if self._replay_step is not None:
            self._draw_replay_badge(c, ox, oy)

    def _draw_wood_grain(
        self,
        c: tk.Canvas,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
    ) -> None:
        """绘制克制自然的横向榧木木纹（极低对比暖色条带与细纤维线）。"""
        t = self._theme
        w = x2 - x1
        h = y2 - y1
        if w <= 20 or h <= 20:
            return

        # 极淡宽幅木色温差带（模拟原木心边材柔和过渡）
        band_specs = (
            (0.06, 0.14, 0.22),
            (0.24, 0.31, 0.16),
            (0.45, 0.56, 0.25),
            (0.69, 0.77, 0.18),
            (0.86, 0.93, 0.22),
        )
        for r0, r1, ratio in band_specs:
            band_col = blend_hex(t.board_wood, t.board_wood_alt, ratio)
            c.create_rectangle(
                x1,
                y1 + h * r0,
                x2,
                y1 + h * r1,
                fill=band_col,
                outline="",
            )

        # 细腻横向木纹纤维线（轻微正弦自然起伏，低对比不抢眼）
        grain_dark_soft = blend_hex(t.board_wood, t.board_wood_alt, 0.50)
        grain_dark_mid = blend_hex(t.board_wood, t.board_outer, 0.13)
        grain_light = blend_hex(t.board_wood, "#FFF5DF", 0.12 if not t.is_dark else 0.07)

        line_count = max(24, min(38, int(h / 16)))
        segments = 8
        for idx in range(line_count):
            frac = (idx + 0.5) / line_count
            base_y = y1 + frac * h
            amp = 0.65 + (idx % 3) * 0.35
            phase = idx * 1.17
            freq = 1.4 + (idx % 4) * 0.35

            pts: list[float] = []
            for s in range(segments + 1):
                u = s / segments
                gx = x1 + u * w
                gy = base_y + math.sin(u * math.pi * freq + phase) * amp
                gy = max(y1 + 1.0, min(y2 - 1.0, gy))
                pts.extend((gx, gy))

            if idx % 5 == 2:
                col = grain_light
            elif idx % 3 == 0:
                col = grain_dark_mid
            else:
                col = grain_dark_soft

            c.create_line(*pts, fill=col, width=1.0, smooth=True)

    def _draw_stone(
        self,
        c: tk.Canvas,
        px: float,
        py: float,
        r: float,
        color: int,
    ) -> None:
        """绘制高质感棋子（柔和暖褐投影 + 那智黑石 / 蛤碁石白子）。"""
        t = self._theme

        # 柔和双层右下投射阴影（与木盘底色和谐，不生硬发黑）
        dx = max(1.4, r * 0.15)
        dy = max(1.8, r * 0.19)
        penumbra = blend_hex(t.board_wood, t.stone_shadow, 0.38)
        core_shadow = blend_hex(t.board_wood, t.stone_shadow, 0.78)
        c.create_oval(
            px - r + dx * 1.18 - 0.8,
            py - r + dy * 1.18 - 0.8,
            px + r + dx * 1.18 + 0.8,
            py + r + dy * 1.18 + 0.8,
            fill=penumbra,
            outline="",
        )
        c.create_oval(
            px - r + dx,
            py - r + dy,
            px + r + dx,
            py + r + dy,
            fill=core_shadow,
            outline="",
        )

        if color == BLACK:
            # 那智黑石：深沉炭黑本体 + 微弧柔面 + 克制双层哑光柔灰高光
            edge_col = blend_hex(t.stone_black, "#080706", 0.55)
            c.create_oval(
                px - r,
                py - r,
                px + r,
                py + r,
                fill=t.stone_black,
                outline=edge_col,
                width=1.0,
            )

            # 微弱曲面柔面过渡
            dome_r = r * 0.84
            dome_col = blend_hex(t.stone_black, t.stone_black_hi, 0.24)
            c.create_oval(
                px - dome_r - r * 0.06,
                py - dome_r - r * 0.06,
                px + dome_r - r * 0.06,
                py + dome_r - r * 0.06,
                fill=dome_col,
                outline="",
            )

            # 第一层柔灰宽反光（温润哑光石面感）
            hi1_r = r * 0.42
            hi1_x = px - r * 0.25
            hi1_y = py - r * 0.25
            hi1_col = blend_hex(t.stone_black, t.stone_black_hi, 0.74)
            c.create_oval(
                hi1_x - hi1_r,
                hi1_y - hi1_r,
                hi1_x + hi1_r,
                hi1_y + hi1_r,
                fill=hi1_col,
                outline="",
            )

            # 第二层克制细高光点
            hi2_r = r * 0.17
            hi2_x = px - r * 0.33
            hi2_y = py - r * 0.33
            hi2_col = blend_hex(t.stone_black_hi, "#969087", 0.34)
            c.create_oval(
                hi2_x - hi2_r,
                hi2_y - hi2_r,
                hi2_x + hi2_r,
                hi2_y + hi2_r,
                fill=hi2_col,
                outline="",
            )
        else:
            # 蛤碁石白子：温润暖白本体 + 细腻灰褐描边 + 微弧暖影 + 左上柔光
            shade_base = blend_hex(t.stone_white, t.stone_white_border, 0.24)
            c.create_oval(
                px - r,
                py - r,
                px + r,
                py + r,
                fill=shade_base,
                outline=t.stone_white_border,
                width=1.15,
            )

            # 上左微偏主暖白玉面，塑造贝壳凸面体积感
            body_r = r * 0.89
            c.create_oval(
                px - body_r - r * 0.06,
                py - body_r - r * 0.06,
                px + body_r - r * 0.06,
                py + body_r - r * 0.06,
                fill=t.stone_white,
                outline="",
            )

            # 柔和左上光泽
            hi1_r = r * 0.44
            hi1_x = px - r * 0.23
            hi1_y = py - r * 0.23
            hi1_col = blend_hex(t.stone_white, "#FFFFFF", 0.68)
            c.create_oval(
                hi1_x - hi1_r,
                hi1_y - hi1_r,
                hi1_x + hi1_r,
                hi1_y + hi1_r,
                fill=hi1_col,
                outline="",
            )

            hi2_r = r * 0.17
            hi2_x = px - r * 0.33
            hi2_y = py - r * 0.33
            c.create_oval(
                hi2_x - hi2_r,
                hi2_y - hi2_r,
                hi2_x + hi2_r,
                hi2_y + hi2_r,
                fill="#FFFFFF",
                outline="",
            )

    def _draw_move_number(
        self,
        c: tk.Canvas,
        px: float,
        py: float,
        stone_r: float,
        cell_color: int,
        move_num: int,
        is_highlight: bool = False,
    ) -> None:
        """在棋子中央绘制自适应手数编号；当前手/最近一手配朱砂细环高亮。"""
        t = self._theme
        text = str(move_num)
        digits = len(text)
        if digits <= 1:
            px_size = max(8, min(17, int(round(stone_r * 0.94))))
        elif digits == 2:
            px_size = max(7, min(15, int(round(stone_r * 0.84))))
        else:
            px_size = max(6, min(13, int(round(stone_r * 0.70))))

        weight = "bold" if (is_highlight or px_size <= 11) else "normal"
        num_font = (FONT_MONO, -px_size, weight)

        if is_highlight:
            accent_col = (
                blend_hex(t.accent, "#F59482", 0.42)
                if cell_color == BLACK
                else t.accent
            )
            # 内缘优雅朱砂细环，完整框住手数且绝不与数字重叠
            rim_r = max(stone_r * 0.79, 5.0)
            rim_w = max(1.4, min(2.1, stone_r * 0.11))
            c.create_oval(
                px - rim_r,
                py - rim_r,
                px + rim_r,
                py + rim_r,
                fill="",
                outline=accent_col,
                width=rim_w,
            )
            fg = accent_col
        elif cell_color == BLACK:
            fg = blend_hex(t.stone_white, "#FFFFFF", 0.20)
        else:
            fg = t.stone_black

        c.create_text(px, py, text=text, fill=fg, font=num_font, anchor="center")

    def _draw_replay_badge(self, c: tk.Canvas, ox: float, oy: float) -> None:
        """在棋盘左上外缘绘制极细精致复盘小标 `复盘 · 第 N / M 手`。"""
        t = self._theme
        step_n = self._replay_step if self._replay_step is not None else 0
        total_m = max(self._total_steps, step_n)
        label = f"复盘 · 第 {step_n} / {total_m} 手"
        badge_font = (FONT_UI, 8, "bold")
        tw, th = _measure_text(label, badge_font)

        pill_h = max(19.0, th + 5.0)
        pill_w = tw + 24.0
        bx1 = max(6.0, ox + 10.0)
        by1 = max(3.0, oy - pill_h * 0.5)
        bx2 = bx1 + pill_w
        by2 = by1 + pill_h

        RoundedRect(
            c,
            bx1,
            by1,
            bx2,
            by2,
            radius=pill_h * 0.5,
            fill=t.bg_panel,
            outline=t.accent_border,
            width=1.0,
        )

        cy = (by1 + by2) * 0.5
        dot_r = 2.6
        dot_cx = bx1 + 9.0
        c.create_oval(
            dot_cx - dot_r,
            cy - dot_r,
            dot_cx + dot_r,
            cy + dot_r,
            fill=t.accent,
            outline="",
        )
        c.create_text(
            dot_cx + dot_r + 5.0,
            cy,
            text=label,
            fill=t.accent_pill_fg,
            font=badge_font,
            anchor="w",
        )

    def _draw_last_move_marker(
        self,
        c: tk.Canvas,
        px: float,
        py: float,
        stone_r: float,
        cell_color: int,
    ) -> None:
        """在最近落子中心绘制小巧精致的朱砂印泥圆环。"""
        t = self._theme
        ring_r = max(3.6, stone_r * 0.31)
        ring_w = max(1.8, stone_r * 0.13)
        if cell_color == BLACK:
            # 黑子上微提明度，保持温润朱砂可读性
            ring_col = blend_hex(t.accent, "#F27D68", 0.34)
        else:
            ring_col = t.accent
        c.create_oval(
            px - ring_r,
            py - ring_r,
            px + ring_r,
            py + ring_r,
            fill="",
            outline=ring_col,
            width=ring_w,
        )

    def _draw_recommended_marker(
        self,
        c: tk.Canvas,
        px: float,
        py: float,
        stone_r: float,
        cell_color: int,
    ) -> None:
        """在 AI 推荐位绘制温润朱砂细线圆环 + 精致四角准星括号（无文字）。"""
        t = self._theme
        rec_col = (
            blend_hex(t.accent, "#F27D68", 0.34)
            if cell_color == BLACK
            else t.accent
        )

        ring_r = stone_r * 0.62
        if cell_color == EMPTY:
            # 空位极淡暖朱砂底晕，便于一眼捕捉落点而不喧宾夺主
            soft_disc = blend_hex(t.board_wood, t.accent, 0.13)
            c.create_oval(
                px - ring_r,
                py - ring_r,
                px + ring_r,
                py + ring_r,
                fill=soft_disc,
                outline="",
            )

        # 中心细线圆环与精巧准星微点
        c.create_oval(
            px - ring_r,
            py - ring_r,
            px + ring_r,
            py + ring_r,
            fill="",
            outline=rec_col,
            width=1.7,
        )
        dot_r = max(1.8, stone_r * 0.12)
        c.create_oval(
            px - dot_r,
            py - dot_r,
            px + dot_r,
            py + dot_r,
            fill=rec_col,
            outline="",
        )

        # 四角精密准星括号
        box_r = stone_r * 0.94
        arm = max(4.0, stone_r * 0.34)
        bw = 1.7
        corners = (
            (-1, -1),
            (1, -1),
            (-1, 1),
            (1, 1),
        )
        for sx, sy in corners:
            cx = px + sx * box_r
            cy = py + sy * box_r
            c.create_line(
                cx,
                cy,
                cx - sx * arm,
                cy,
                fill=rec_col,
                width=bw,
                capstyle=tk.ROUND,
            )
            c.create_line(
                cx,
                cy,
                cx,
                cy - sy * arm,
                fill=rec_col,
                width=bw,
                capstyle=tk.ROUND,
            )

    def _draw_winning_line(
        self,
        c: tk.Canvas,
        x0: float,
        y0: float,
        step: float,
        win_line: Tuple[Tuple[int, int], Tuple[int, int]],
    ) -> None:
        """在五连胜招起点与终点之间绘制优雅的半透感朱砂细线。"""
        t = self._theme
        (sx, sy), (ex, ey) = win_line
        px1 = x0 + sx * step
        py1 = y0 + sy * step
        px2 = x0 + ex * step
        py2 = y0 + ey * step

        core_w = max(2.4, step * 0.085)
        halo_w = core_w + 3.2
        halo_col = blend_hex(t.board_wood, t.accent, 0.34)
        line_col = blend_hex(t.accent, "#E86D58", 0.22) if self._winner == BLACK else t.accent

        # 外层柔和晕染线 + 内层清晰朱砂丝线，营造半透感且黑白子均清晰
        c.create_line(
            px1,
            py1,
            px2,
            py2,
            fill=halo_col,
            width=halo_w,
            capstyle=tk.ROUND,
        )
        c.create_line(
            px1,
            py1,
            px2,
            py2,
            fill=line_col,
            width=core_w,
            capstyle=tk.ROUND,
        )

        # 首尾棋子中心精致小环收束
        end_r = max(3.0, step * 0.11)
        for ex_p, ey_p in ((px1, py1), (px2, py2)):
            c.create_oval(
                ex_p - end_r,
                ey_p - end_r,
                ex_p + end_r,
                ey_p + end_r,
                fill=halo_col,
                outline=line_col,
                width=1.6,
            )

    # ------------------------------------------------------------------
    # 实时视觉识别透视调试视图
    # ------------------------------------------------------------------
    def _draw_perspective_view(self) -> None:
        c = self.canvas
        t = self._theme
        cw = max(240, c.winfo_width())
        ch = max(240, c.winfo_height())

        pad = max(14.0, min(cw, ch) * 0.032)
        fx1 = pad
        fy1 = pad
        fx2 = cw - pad
        fy2 = ch - pad

        # 素雅留白画框容器（与棋盘占比保持稳定一致，切换无跳动）
        RoundedRect(
            c,
            fx1,
            fy1,
            fx2,
            fy2,
            radius=10,
            fill=t.bg_panel,
            outline=t.border,
            width=1.0,
        )

        if self._annotated_rgb is None:
            self._preview_photo = None
            cx = (fx1 + fx2) * 0.5
            cy = (fy1 + fy2) * 0.5

            # 极简取景框留白图标
            icon_r = 22.0
            iy = cy - 30.0
            arm = 9.0
            icon_col = t.border_strong
            for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                vx = cx + sx * icon_r
                vy = iy + sy * icon_r
                c.create_line(vx, vy, vx - sx * arm, vy, fill=icon_col, width=1.6, capstyle=tk.ROUND)
                c.create_line(vx, vy, vx, vy - sy * arm, fill=icon_col, width=1.6, capstyle=tk.ROUND)
            c.create_oval(
                cx - 6,
                iy - 6,
                cx + 6,
                iy + 6,
                outline=t.text_muted,
                width=1.4,
            )

            c.create_text(
                cx,
                cy + 14,
                text="点击「扫描一次」查看实时视觉识别透视",
                fill=t.text_primary,
                font=(FONT_UI, 11, "normal"),
            )
            c.create_text(
                cx,
                cy + 40,
                text="标定棋盘后可在此核对黑子、白子与交叉点的视觉识别对齐状态",
                fill=t.text_muted,
                font=(FONT_UI, 9, "normal"),
            )
            return

        if Image is None or ImageTk is None:
            self._preview_photo = None
            c.create_text(
                cw * 0.5,
                ch * 0.5,
                text="缺少 Pillow (PIL.ImageTk) 依赖，无法渲染透视画面",
                fill=t.warning,
                font=(FONT_UI, 10, "normal"),
            )
            return

        try:
            arr = self._annotated_rgb
            if np is not None:
                arr = np.asarray(arr)
                if arr.dtype != np.uint8:
                    arr = np.clip(arr, 0, 255).astype(np.uint8)
            pil_img = Image.fromarray(arr)
            if pil_img.mode not in ("RGB", "RGBA"):
                pil_img = pil_img.convert("RGB")

            iw, ih = pil_img.size
            if iw <= 0 or ih <= 0:
                raise ValueError("透视图像尺寸无效")

            header_h = 32.0
            footer_h = 28.0 if self._occluded else 14.0
            avail_w = max(64.0, (fx2 - fx1) - 28.0)
            avail_h = max(64.0, (fy2 - fy1) - header_h - footer_h - 12.0)

            scale = min(avail_w / iw, avail_h / ih)
            tw = max(1, int(round(iw * scale)))
            th = max(1, int(round(ih * scale)))

            resample = getattr(
                getattr(Image, "Resampling", Image),
                "LANCZOS",
                getattr(Image, "LANCZOS", Image.BICUBIC),
            )
            resized = pil_img.resize((tw, th), resample)
            photo = ImageTk.PhotoImage(resized, master=self.canvas)
            self._preview_photo = photo

            # 顶部素雅图例条
            c.create_line(
                fx1 + 12,
                fy1 + header_h,
                fx2 - 12,
                fy1 + header_h,
                fill=t.border,
                width=1.0,
            )
            c.create_text(
                (fx1 + fx2) * 0.5,
                fy1 + header_h * 0.5,
                text="实时视觉透视  ·  绿环 黑子   蓝环 白子   灰点 空位",
                fill=t.text_secondary,
                font=(FONT_UI, 9, "normal"),
            )

            # 居中绘制等比缩放图像 + 克制细框
            cx = (fx1 + fx2) * 0.5
            cy = fy1 + header_h + (fy2 - fy1 - header_h - footer_h) * 0.5
            c.create_rectangle(
                cx - tw * 0.5 - 1.5,
                cy - th * 0.5 - 1.5,
                cx + tw * 0.5 + 1.5,
                cy + th * 0.5 + 1.5,
                outline=t.border_strong,
                width=1.2,
            )
            c.create_image(cx, cy, image=photo, anchor="center")

            if self._occluded:
                c.create_text(
                    cx,
                    fy2 - footer_h * 0.5,
                    text="当前画面检测到遮挡或弹窗，等待遮挡解除",
                    fill=t.warning,
                    font=(FONT_UI, 9, "normal"),
                )
        except Exception as exc:
            self._preview_photo = None
            c.create_text(
                cw * 0.5,
                ch * 0.5,
                text=f"透视画面渲染失败: {exc}",
                fill=t.danger,
                font=(FONT_UI, 10, "normal"),
            )


__all__ = ["GomokuBoardCanvas"]
