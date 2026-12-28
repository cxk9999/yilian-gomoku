"""全屏半透明标定覆盖层：支持两点标定棋盘（带实时15x15网格与星位预览）、屏幕吸管取色与坐标拾取。"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import font as tkfont
from typing import Callable, Optional

from core.vision import sample_pixel_rgb

# Snipaste 级克制暖炭东方工具色板
MASK_BG = "#12110F"
PILL_BG = "#1E1C19"
PILL_BORDER = "#6A6359"
PILL_INNER_BORDER = "#34302B"
BADGE_BG = "#2A2622"
BADGE_BORDER = "#4B453E"
TEXT_PRIMARY = "#F6F2EA"
TEXT_SECONDARY = "#B5AEA2"
TEXT_MONO = "#E8E1D5"

CROSSHAIR_LINE = "#F5F0E6"
CROSSHAIR_DOT = "#D9533F"

FRAME_CINNABAR = "#D9533F"
GRID_WARM_GOLD = "#E8C57B"

FONT_UI = "Microsoft YaHei UI"
FONT_MONO = "Consolas"


def _draw_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    **kwargs,
) -> int:
    """在 Tkinter Canvas 上绘制平滑圆角矩形 / 胶囊。"""
    r = max(0.0, min(radius, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    points = [
        x1 + r, y1,
        x1 + r, y1,
        x2 - r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=24, **kwargs)


def _star_points_for_board(board_size: int) -> list[tuple[int, int]]:
    """返回标准棋盘星位（行, 列）索引。"""
    if board_size == 15:
        return [(3, 3), (3, 11), (7, 7), (11, 3), (11, 11)]
    if board_size == 19:
        pts = (3, 9, 15)
        return [(r, c) for r in pts for c in pts]
    if board_size == 13:
        return [(3, 3), (3, 9), (6, 6), (9, 3), (9, 9)]
    if board_size == 9:
        return [(2, 2), (2, 6), (4, 4), (6, 2), (6, 6)]
    if board_size >= 5 and board_size % 2 == 1:
        mid = board_size // 2
        return [(mid, mid)]
    return []


class _BaseScreenOverlay:
    """全屏低透明暖炭蒙版基类，统一封装悬浮指引胶囊、十字准星与防残留销毁逻辑。"""

    def __init__(self, parent: tk.Misc, alpha: float, cursor: str):
        self.parent = parent
        self.win = tk.Toplevel(parent)
        self.win.attributes("-fullscreen", True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", alpha)
        self.win.configure(bg=MASK_BG)
        self.win.overrideredirect(True)

        self.sw = self.win.winfo_screenwidth()
        self.sh = self.win.winfo_screenheight()
        self.canvas = tk.Canvas(
            self.win,
            width=self.sw,
            height=self.sh,
            bg=MASK_BG,
            highlightthickness=0,
            cursor=cursor,
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)

        self._font_title = tkfont.Font(family=FONT_UI, size=13, weight="bold")
        self._font_sub = tkfont.Font(family=FONT_UI, size=10, weight="normal")
        self._font_badge = tkfont.Font(family=FONT_UI, size=10, weight="bold")
        self._font_mono = tkfont.Font(family=FONT_MONO, size=9, weight="normal")

        self.hint_id: Optional[int] = None
        self.sub_hint_id: Optional[int] = None

        self.win.bind("<Escape>", self._on_cancel)
        self.win.focus_force()

    def _on_cancel(self, _event: Optional[tk.Event] = None) -> None:
        if self.win.winfo_exists():
            self.win.destroy()

    def _destroy_and_flush(self) -> None:
        """销毁蒙版并强制刷新底层桌面，防止半透明遮罩残留影响后续截图或取色。"""
        self.win.destroy()
        self.parent.update()
        time.sleep(0.12)

    def _render_guidance_pill(
        self,
        badge_text: str,
        badge_dot_color: str,
        primary_text: str,
        secondary_text: str,
    ) -> None:
        """在屏幕顶部居中绘制悬浮指引胶囊条。"""
        self.canvas.delete("hud")

        cx = self.sw // 2
        top_y = 26

        badge_text_w = self._font_badge.measure(badge_text)
        badge_w = badge_text_w + 30  # 左圆点 + 间距 + 右内边距
        title_w = self._font_title.measure(primary_text)
        sub_w = self._font_sub.measure(secondary_text)

        row1_w = badge_w + 12 + title_w
        content_w = max(row1_w, sub_w)
        pill_w = min(self.sw - 48, max(380, content_w + 56))
        pill_h = 68

        x1 = cx - pill_w / 2.0
        y1 = float(top_y)
        x2 = cx + pill_w / 2.0
        y2 = y1 + pill_h

        # 外胶囊主体（深炭底 + 暖灰描边）
        _draw_rounded_rect(
            self.canvas,
            x1,
            y1,
            x2,
            y2,
            radius=18,
            fill=PILL_BG,
            outline=PILL_BORDER,
            width=1.5,
            tags="hud",
        )
        # 细腻内框线增强精致质感
        _draw_rounded_rect(
            self.canvas,
            x1 + 2,
            y1 + 2,
            x2 - 2,
            y2 - 2,
            radius=16,
            fill="",
            outline=PILL_INNER_BORDER,
            width=1,
            tags="hud",
        )

        # 第一行居中排布：状态小徽章 + 象牙主提示
        row1_left = cx - row1_w / 2.0
        row1_cy = y1 + 24

        bx1 = row1_left
        by1 = row1_cy - 11
        bx2 = bx1 + badge_w
        by2 = row1_cy + 11
        _draw_rounded_rect(
            self.canvas,
            bx1,
            by1,
            bx2,
            by2,
            radius=10,
            fill=BADGE_BG,
            outline=BADGE_BORDER,
            width=1,
            tags="hud",
        )
        # 状态微圆点
        dot_x = bx1 + 11
        self.canvas.create_oval(
            dot_x - 3,
            row1_cy - 3,
            dot_x + 3,
            row1_cy + 3,
            fill=badge_dot_color,
            outline="",
            tags="hud",
        )
        self.canvas.create_text(
            bx1 + 20,
            row1_cy,
            text=badge_text,
            anchor="w",
            fill=TEXT_PRIMARY,
            font=self._font_badge,
            tags="hud",
        )

        self.hint_id = self.canvas.create_text(
            bx2 + 12,
            row1_cy,
            text=primary_text,
            anchor="w",
            fill=TEXT_PRIMARY,
            font=self._font_title,
            tags="hud",
        )

        # 第二行居中排布：淡暖灰副提示
        self.sub_hint_id = self.canvas.create_text(
            cx,
            y1 + 49,
            text=secondary_text,
            anchor="center",
            fill=TEXT_SECONDARY,
            font=self._font_sub,
            tags="hud",
        )

    def _draw_crosshair(
        self,
        cx: float,
        cy: float,
        coord_text: Optional[str] = None,
    ) -> None:
        """绘制清晰细腻的象牙白细虚线十字准星、中心微红准星点与轻量坐标浮标。"""
        gap = 7
        # 四段式细虚线，中心留白避免遮挡真实交叉点像素
        if cx - gap > 0:
            self.canvas.create_line(
                0, cy, cx - gap, cy,
                fill=CROSSHAIR_LINE, width=1, dash=(4, 4), tags="preview",
            )
        if cx + gap < self.sw:
            self.canvas.create_line(
                cx + gap, cy, self.sw, cy,
                fill=CROSSHAIR_LINE, width=1, dash=(4, 4), tags="preview",
            )
        if cy - gap > 0:
            self.canvas.create_line(
                cx, 0, cx, cy - gap,
                fill=CROSSHAIR_LINE, width=1, dash=(4, 4), tags="preview",
            )
        if cy + gap < self.sh:
            self.canvas.create_line(
                cx, cy + gap, cx, self.sh,
                fill=CROSSHAIR_LINE, width=1, dash=(4, 4), tags="preview",
            )

        # 中心微红准星点（极细象牙描边保证明暗底都锐利）
        self.canvas.create_oval(
            cx - 2.5,
            cy - 2.5,
            cx + 2.5,
            cy + 2.5,
            fill=CROSSHAIR_DOT,
            outline=CROSSHAIR_LINE,
            width=1,
            tags="preview",
        )

        # 轻量坐标提示胶囊（靠近边缘自动翻转方向）
        if coord_text:
            tw = self._font_mono.measure(coord_text)
            box_w = tw + 16
            box_h = 22
            px = cx + 16
            py = cy + 16
            if px + box_w > self.sw - 12:
                px = cx - box_w - 16
            if py + box_h > self.sh - 12:
                py = cy - box_h - 16
            _draw_rounded_rect(
                self.canvas,
                px,
                py,
                px + box_w,
                py + box_h,
                radius=6,
                fill=PILL_BG,
                outline=PILL_BORDER,
                width=1,
                tags="preview",
            )
            self.canvas.create_text(
                px + box_w / 2.0,
                py + box_h / 2.0,
                text=coord_text,
                fill=TEXT_MONO,
                font=self._font_mono,
                tags="preview",
            )

    def _to_canvas_xy(self, x_root: float, y_root: float) -> tuple[float, float]:
        return x_root - self.win.winfo_rootx(), y_root - self.win.winfo_rooty()


class BoardCalibrationOverlay(_BaseScreenOverlay):
    """全屏半透明覆盖层：依次点击棋盘左上角与右下角交叉点，实时预览 15x15 网格与星位。"""

    def __init__(
        self,
        parent: tk.Misc,
        board_size: int,
        on_done: Callable[[int, int, int, int], None],
    ):
        super().__init__(parent=parent, alpha=0.28, cursor="crosshair")
        self.board_size = board_size
        self.on_done = on_done
        self.p1: Optional[tuple[int, int]] = None
        self._star_points = _star_points_for_board(board_size)

        self._render_step1_hud()

        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Button-3>", self._on_right_click)
        self.canvas.bind("<Motion>", self._on_motion)

    def _render_step1_hud(self) -> None:
        self._render_guidance_pill(
            badge_text="标定 1/2",
            badge_dot_color=FRAME_CINNABAR,
            primary_text="请点击棋盘最左上角交叉点",
            secondary_text="标定完成后将自动尝试绑定目标窗口并支持拖动跟随  ·  按 ESC 取消",
        )

    def _render_step2_hud(self) -> None:
        self._render_guidance_pill(
            badge_text="标定 2/2",
            badge_dot_color=GRID_WARM_GOLD,
            primary_text="对齐暖金网格与星位，点击最右下角交叉点",
            secondary_text="右键可重选左上角，桌面区域将保持固定屏幕坐标  ·  按 ESC 取消",
        )

    def _draw_anchor_point(self, cx: float, cy: float) -> None:
        """在已选定的左上角交叉点绘制镂空精密定位标。"""
        self.canvas.delete("anchor")
        self.canvas.create_oval(
            cx - 6, cy - 6, cx + 6, cy + 6,
            fill="", outline=FRAME_CINNABAR, width=2, tags="anchor",
        )
        self.canvas.create_oval(
            cx - 2, cy - 2, cx + 2, cy + 2,
            fill=CROSSHAIR_LINE, outline="", tags="anchor",
        )

    def _draw_corner_brackets(
        self,
        lx: float,
        ty: float,
        rx: float,
        by: float,
    ) -> None:
        """在外框四角绘制四个精致直角角标（光学取景器风格）。"""
        span = min(rx - lx, by - ty)
        arm = max(10.0, min(18.0, span * 0.08))
        off = 5.0
        style = {
            "fill": FRAME_CINNABAR,
            "width": 3,
            "capstyle": tk.PROJECTING,
            "joinstyle": tk.MITER,
            "tags": "preview",
        }
        # 左上
        self.canvas.create_line(
            lx - off, ty - off + arm, lx - off, ty - off, lx - off + arm, ty - off, **style
        )
        # 右上
        self.canvas.create_line(
            rx + off - arm, ty - off, rx + off, ty - off, rx + off, ty - off + arm, **style
        )
        # 左下
        self.canvas.create_line(
            lx - off, by + off - arm, lx - off, by + off, lx - off + arm, by + off, **style
        )
        # 右下
        self.canvas.create_line(
            rx + off - arm, by + off, rx + off, by + off, rx + off, by + off - arm, **style
        )

    def _on_motion(self, event: tk.Event) -> None:
        self.canvas.delete("preview")
        x_root, y_root = int(event.x_root), int(event.y_root)
        cx, cy = self._to_canvas_xy(x_root, y_root)

        coord_label = f"{x_root}, {y_root}"

        if self.p1 is not None:
            x1_root, y1_root = self.p1
            x1, y1 = self._to_canvas_xy(x1_root, y1_root)
            lx, rx = min(x1, cx), max(x1, cx)
            ty, by = min(y1, cy), max(y1, cy)
            w_px, h_px = int(round(rx - lx)), int(round(by - ty))
            coord_label = f"{x_root}, {y_root}  ·  {w_px}×{h_px}"

            # 1) 内部暖金色网格线与星位小圆点
            if w_px > 40 and h_px > 40 and self.board_size >= 2:
                dx = (rx - lx) / (self.board_size - 1)
                dy = (by - ty) / (self.board_size - 1)
                for i in range(1, self.board_size - 1):
                    gx = lx + i * dx
                    gy = ty + i * dy
                    self.canvas.create_line(
                        gx, ty, gx, by, fill=GRID_WARM_GOLD, width=1, tags="preview"
                    )
                    self.canvas.create_line(
                        lx, gy, rx, gy, fill=GRID_WARM_GOLD, width=1, tags="preview"
                    )

                star_r = max(2.5, min(4.0, min(dx, dy) * 0.11))
                for r, c in self._star_points:
                    sx = lx + c * dx
                    sy = ty + r * dy
                    self.canvas.create_oval(
                        sx - star_r,
                        sy - star_r,
                        sx + star_r,
                        sy + star_r,
                        fill=GRID_WARM_GOLD,
                        outline=PILL_BG,
                        width=1,
                        tags="preview",
                    )

            # 2) 温润朱砂色外框（2px）
            self.canvas.create_rectangle(
                lx, ty, rx, by, outline=FRAME_CINNABAR, width=2, tags="preview"
            )

            # 3) 四个精致直角角标
            if w_px >= 20 and h_px >= 20:
                self._draw_corner_brackets(lx, ty, rx, by)

        # 绘制十字准星与轻量坐标浮标
        self._draw_crosshair(cx, cy, coord_text=coord_label)
        self.canvas.tag_raise("anchor")
        self.canvas.tag_raise("hud")

    def _on_right_click(self, _event: tk.Event) -> None:
        if self.p1 is not None:
            self.p1 = None
            self.canvas.delete("anchor")
            self.canvas.delete("preview")
            self._render_step1_hud()
        else:
            self._on_cancel()

    def _on_click(self, event: tk.Event) -> None:
        x, y = int(event.x_root), int(event.y_root)
        if self.p1 is None:
            self.p1 = (x, y)
            cx, cy = self._to_canvas_xy(x, y)
            self._draw_anchor_point(cx, cy)
            self._render_step2_hud()
            self.canvas.tag_raise("anchor")
            self.canvas.tag_raise("hud")
        else:
            x1, y1 = self.p1
            rx1, rx2 = min(x1, x), max(x1, x)
            ry1, ry2 = min(y1, y), max(y1, y)
            self._destroy_and_flush()
            if rx2 - rx1 >= 100 and ry2 - ry1 >= 100:
                self.on_done(rx1, ry1, rx2, ry2)


class ColorPickerOverlay(_BaseScreenOverlay):
    """全屏吸管采样器：点击屏幕任意位置采集平均 RGB 颜色。"""

    def __init__(
        self,
        parent: tk.Misc,
        prompt: str,
        on_picked: Callable[[list[int]], None],
    ):
        super().__init__(parent=parent, alpha=0.22, cursor="tcross")
        self.on_picked = on_picked

        self._render_guidance_pill(
            badge_text="吸管取色",
            badge_dot_color=GRID_WARM_GOLD,
            primary_text=prompt,
            secondary_text="点击目标区域采样局部平均 RGB 颜色  ·  按 ESC 取消",
        )

        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Button-3>", self._on_cancel)
        self.canvas.bind("<Motion>", self._on_motion)

    def _on_motion(self, event: tk.Event) -> None:
        self.canvas.delete("preview")
        x_root, y_root = int(event.x_root), int(event.y_root)
        cx, cy = self._to_canvas_xy(x_root, y_root)
        self._draw_crosshair(cx, cy, coord_text=f"{x_root}, {y_root}")
        self.canvas.tag_raise("hud")

    def _on_click(self, event: tk.Event) -> None:
        x, y = int(event.x_root), int(event.y_root)
        # 先隐藏覆盖层并等待桌面重绘，避免半透明蒙版影响真实 RGB 采样
        self._destroy_and_flush()
        rgb = sample_pixel_rgb(x, y, radius=3)
        self.on_picked(rgb)


class PointPickerOverlay(_BaseScreenOverlay):
    """全屏坐标拾取器：点击屏幕任意位置（如我方头像旁黑白棋标）返回 (x, y)。"""

    def __init__(
        self,
        parent: tk.Misc,
        prompt: str,
        on_picked: Callable[[int, int], None],
    ):
        super().__init__(parent=parent, alpha=0.22, cursor="crosshair")
        self.on_picked = on_picked

        self._render_guidance_pill(
            badge_text="坐标拾取",
            badge_dot_color=FRAME_CINNABAR,
            primary_text=prompt,
            secondary_text="点击目标屏幕位置以记录坐标  ·  按 ESC 取消",
        )

        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Button-3>", self._on_cancel)
        self.canvas.bind("<Motion>", self._on_motion)

    def _on_motion(self, event: tk.Event) -> None:
        self.canvas.delete("preview")
        x_root, y_root = int(event.x_root), int(event.y_root)
        cx, cy = self._to_canvas_xy(x_root, y_root)
        self._draw_crosshair(cx, cy, coord_text=f"{x_root}, {y_root}")
        self.canvas.tag_raise("hud")

    def _on_click(self, event: tk.Event) -> None:
        x, y = int(event.x_root), int(event.y_root)
        self._destroy_and_flush()
        self.on_picked(x, y)
