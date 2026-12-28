"""屏幕穿透悬浮提示层：在辅助模式下直接于目标棋盘推荐交叉点上方叠加无焦点朱砂准星环。

Windows 下通过 `-transparentcolor` 色键透明 + Win32 `GWL_EXSTYLE`
（`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE`）
实现 100% 鼠标穿透与零焦点抢占；非 Windows 或无显示环境安全降级不报错。
"""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from typing import Optional

# 透明色键（极暗蓝黑，避免与常规朱砂/高亮绘制色冲突）
_TRANSPARENT_KEY = "#010203"

# Win32 窗口扩展样式与置顶常量
_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOACTIVATE = 0x08000000

_HWND_TOPMOST = -1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020

_CLICK_THROUGH_EXSTYLE = (
    _WS_EX_LAYERED
    | _WS_EX_TRANSPARENT
    | _WS_EX_TOPMOST
    | _WS_EX_TOOLWINDOW
    | _WS_EX_NOACTIVATE
)


def _is_windows() -> bool:
    return sys.platform == "win32"


def _apply_win32_click_through(hwnd: int) -> bool:
    """为指定窗口句柄设置鼠标穿透、置顶、无任务栏图标与不抢焦点样式。"""
    if not _is_windows() or hwnd <= 0:
        return False
    try:
        user32 = ctypes.windll.user32
        get_long = getattr(user32, "GetWindowLongPtrW", None)
        set_long = getattr(user32, "SetWindowLongPtrW", None)
        if get_long is not None and set_long is not None:
            get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
            get_long.restype = ctypes.c_ssize_t
            set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
            set_long.restype = ctypes.c_ssize_t
        else:
            get_long = user32.GetWindowLongW
            set_long = user32.SetWindowLongW
            get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
            get_long.restype = ctypes.c_long
            set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            set_long.restype = ctypes.c_long

        cur_style = int(get_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE))
        new_style = cur_style | _CLICK_THROUGH_EXSTYLE
        set_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE, new_style)

        set_win_pos = user32.SetWindowPos
        set_win_pos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        set_win_pos.restype = ctypes.c_int
        set_win_pos(
            ctypes.c_void_p(hwnd),
            ctypes.c_void_p(_HWND_TOPMOST),
            0,
            0,
            0,
            0,
            _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_FRAMECHANGED,
        )
        return True
    except Exception:
        return False


class ScreenHintOverlay:
    """独立无边框鼠标穿透悬浮提示圈（默认约 56×56px）。"""

    DEFAULT_COLOR = "#B63D2B"
    DEFAULT_RADIUS = 20

    def __init__(self, parent: tk.Misc):
        self._parent = parent
        self._win: Optional[tk.Toplevel] = None
        self._canvas: Optional[tk.Canvas] = None
        self._size: int = 56
        self._visible: bool = False
        self._destroyed: bool = False
        self._style_applied: bool = False
        self._last_draw_spec: Optional[tuple[int, int, str]] = None
        self._ensure_window()

    @property
    def is_visible(self) -> bool:
        return self._visible and not self._destroyed

    def _parent_alive(self) -> bool:
        if self._destroyed or self._parent is None:
            return False
        try:
            return bool(self._parent.winfo_exists())
        except Exception:
            return False

    def _ensure_window(self) -> bool:
        """延迟或初始化创建隐藏的无边框置顶透明小窗。"""
        if self._destroyed or not self._parent_alive():
            return False
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    return True
            except Exception:
                pass
            self._win = None
            self._canvas = None
            self._style_applied = False

        try:
            win = tk.Toplevel(self._parent)
            win.withdraw()
            win.overrideredirect(True)
            win.configure(bg=_TRANSPARENT_KEY)
            try:
                win.attributes("-topmost", True)
            except tk.TclError:
                pass
            if _is_windows():
                try:
                    win.attributes("-transparentcolor", _TRANSPARENT_KEY)
                except tk.TclError:
                    pass
            else:
                # 非 Windows 平台优雅降级为轻度透明提示窗口
                try:
                    win.attributes("-alpha", 0.78)
                except tk.TclError:
                    pass

            canvas = tk.Canvas(
                win,
                width=self._size,
                height=self._size,
                bg=_TRANSPARENT_KEY,
                highlightthickness=0,
                bd=0,
                takefocus=0,
            )
            canvas.pack(fill=tk.BOTH, expand=True)

            self._win = win
            self._canvas = canvas
            self._last_draw_spec = None
            self._style_applied = False
            self._apply_native_style()
            return True
        except Exception:
            self._win = None
            self._canvas = None
            return False

    def _resolve_hwnd(self) -> int:
        if self._win is None:
            return 0
        try:
            self._win.update_idletasks()
            frame_str = str(self._win.frame() or "").strip()
            if frame_str:
                hwnd = int(frame_str, 16) if frame_str.lower().startswith("0x") else int(frame_str)
                if hwnd > 0:
                    return hwnd
        except Exception:
            pass
        try:
            return int(self._win.winfo_id())
        except Exception:
            return 0

    def _apply_native_style(self) -> None:
        if not _is_windows() or self._win is None:
            return
        hwnd = self._resolve_hwnd()
        if hwnd > 0:
            self._style_applied = _apply_win32_click_through(hwnd)

    def _redraw(self, size: int, radius: int, color: str) -> None:
        if self._canvas is None:
            return
        spec = (size, radius, color)
        if spec == self._last_draw_spec:
            return
        self._last_draw_spec = spec

        canvas = self._canvas
        canvas.configure(width=size, height=size)
        canvas.delete("all")

        cx = size / 2.0
        cy = size / 2.0
        ring_r = max(7.0, min(float(radius) - 3.0, size / 2.0 - 9.0))
        box_r = min(size / 2.0 - 3.0, ring_r + 5.5)
        arm = max(5.0, min(10.0, ring_r * 0.42))

        # 精致朱砂细环
        canvas.create_oval(
            cx - ring_r,
            cy - ring_r,
            cx + ring_r,
            cy + ring_r,
            outline=color,
            fill="",
            width=2,
        )

        # 四角准星括号（光学取景器风格）
        lx = cx - box_r
        rx = cx + box_r
        ty = cy - box_r
        by = cy + box_r
        bracket_kw = {
            "fill": color,
            "width": 2,
            "capstyle": tk.PROJECTING,
            "joinstyle": tk.MITER,
        }
        # 左上
        canvas.create_line(lx, ty + arm, lx, ty, lx + arm, ty, **bracket_kw)
        # 右上
        canvas.create_line(rx - arm, ty, rx, ty, rx, ty + arm, **bracket_kw)
        # 左下
        canvas.create_line(lx, by - arm, lx, by, lx + arm, by, **bracket_kw)
        # 右下
        canvas.create_line(rx - arm, by, rx, by, rx, by - arm, **bracket_kw)

        # 极克制中心微点，标示精确交叉落点而不遮挡棋盘线
        dot_r = 2.0
        canvas.create_oval(
            cx - dot_r,
            cy - dot_r,
            cx + dot_r,
            cy + dot_r,
            fill=color,
            outline="",
        )

    def show_at(
        self,
        screen_x: int,
        screen_y: int,
        radius: int = DEFAULT_RADIUS,
        color: str = DEFAULT_COLOR,
    ) -> None:
        """将悬浮准星环定位于指定屏幕坐标中心并置顶显示（不抢焦点、鼠标穿透）。"""
        if self._destroyed or not self._ensure_window():
            return
        if self._win is None or self._canvas is None:
            return

        try:
            r = max(10, min(64, int(radius)))
            size = max(56, r * 2 + 16)
            self._size = size
            draw_color = color if isinstance(color, str) and color.strip() else self.DEFAULT_COLOR
            if draw_color.lower() == _TRANSPARENT_KEY.lower():
                draw_color = self.DEFAULT_COLOR

            left = int(round(int(screen_x) - size / 2.0))
            top = int(round(int(screen_y) - size / 2.0))

            self._redraw(size, r, draw_color)
            self._win.geometry(f"{size}x{size}+{left}+{top}")

            if not self._visible:
                self._win.deiconify()
                self._visible = True

            # 确保置顶与穿透扩展样式在显示后依然生效
            try:
                self._win.attributes("-topmost", True)
            except tk.TclError:
                pass
            if _is_windows() and not self._style_applied:
                self._apply_native_style()
            elif _is_windows():
                # 每次重新显示时复核置顶与穿透标志，防止被目标全屏/小游戏压层
                self._apply_native_style()
        except Exception:
            pass

    def hide(self) -> None:
        """隐藏悬浮提示圈但不销毁窗口对象。"""
        if self._destroyed:
            return
        self._visible = False
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    self._win.withdraw()
            except Exception:
                pass

    def destroy(self) -> None:
        """销毁悬浮提示窗口并释放资源（可安全重复调用）。"""
        self._destroyed = True
        self._visible = False
        win = self._win
        self._win = None
        self._canvas = None
        self._style_applied = False
        if win is not None:
            try:
                if win.winfo_exists():
                    win.destroy()
            except Exception:
                pass
