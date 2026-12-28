"""『砚木 · 棋舍』全自绘高质感 Tkinter 现代控件库。

彻底替代生硬的原生 ttk 按钮 / 单选 / 复选 / 滑块，并提供旗帜级胜率可视化控件：
- ``RoundedRect``：平滑圆角矩形 Canvas 绘制函数
- ``FlatButton``：多语义变体圆角按钮
- ``SegmentedControl``：圆角底槽 + 浮起卡片感分段选择器
- ``ToggleSwitch``：标签（可选副描述）+ 胶囊拨动开关
- ``StatusPill``：柔和低噪圆角状态胶囊
- ``CleanSlider``：极简标题 + 等宽数值 + 细轨道圆钮滑块
- ``WinrateBar``：Lizzie 风格垂直黑白胜率条（带 50% 刻度与必杀/胜率标示）
- ``WinrateChart``：局势胜率折线走势图（面积柔和填充、选中手数高亮与点击跳步）
"""

from __future__ import annotations

import inspect
import math
import re
import tkinter as tk
import tkinter.font as tkfont
from typing import Any, Callable, List, Optional, Sequence, Tuple

from ui.theme import FONT_MONO, FONT_UI, PAPER_THEME, Theme, blend_hex

_SURFACE_KEYS: Tuple[str, ...] = ("bg_root", "bg_panel", "bg_subtle", "bg_input")


def _normalize_state(state: Any) -> str:
    """将 Tk state 参数规范化为 ``'normal'`` 或 ``'disabled'``。"""
    s = str(state).strip().lower()
    return tk.DISABLED if s == tk.DISABLED else tk.NORMAL


def _invoke_callback(callback: Optional[Callable[..., Any]], *args: Any) -> None:
    """兼容 0 参或带参回调的安全调用辅助。"""
    if callback is None:
        return
    try:
        sig = inspect.signature(callback)
    except (TypeError, ValueError):
        callback(*args)
        return

    params = list(sig.parameters.values())
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if has_varargs or len(positional) >= len(args):
        callback(*args)
    elif len(positional) == 0:
        callback()
    else:
        callback(*args[: len(positional)])


def _detect_surface_key(parent: Any, theme: Theme, explicit_key: Optional[str]) -> Optional[str]:
    """根据父容器当前底色自动识别它所属的主题表面层级。"""
    if explicit_key and hasattr(theme, explicit_key):
        return explicit_key
    try:
        parent_bg = str(parent.cget("bg")).strip().lower()
    except (tk.TclError, AttributeError):
        return "bg_panel"
    for key in _SURFACE_KEYS:
        if str(getattr(theme, key)).strip().lower() == parent_bg:
            return key
    return None


def _resolve_surface_bg(parent: Any, theme: Theme, bg_key: Optional[str]) -> str:
    """解析控件外围底色，确保圆角边缘与父容器无缝融合。"""
    if bg_key and hasattr(theme, bg_key):
        return str(getattr(theme, bg_key))
    try:
        parent_bg = str(parent.cget("bg")).strip()
        lower = parent_bg.lower()
        for key in _SURFACE_KEYS:
            if str(getattr(theme, key)).strip().lower() == lower:
                return parent_bg
    except (tk.TclError, AttributeError):
        pass
    return theme.bg_panel


def _measure_text(text: str, font_spec: Tuple[Any, ...]) -> Tuple[int, int]:
    """精准测量文本像素宽高，兼容 Windows DPI 感知。"""
    try:
        f = tkfont.Font(
            family=str(font_spec[0]),
            size=int(font_spec[1]),
            weight=str(font_spec[2]) if len(font_spec) >= 3 else "normal",
        )
        return int(f.measure(text)), int(f.metrics("linespace"))
    except tk.TclError:
        size = int(font_spec[1]) if len(font_spec) >= 2 else 10
        return max(len(text) * size, size), int(size * 1.5)


def RoundedRect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float = 8,
    **kwargs: Any,
) -> int:
    """在 ``tk.Canvas`` 上绘制平滑圆角矩形，返回图元 ID。"""
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1

    w = x2 - x1
    h = y2 - y1
    r = max(0.0, min(float(radius), w / 2.0, h / 2.0))
    if r <= 0.5 or w <= 1.0 or h <= 1.0:
        return canvas.create_rectangle(x1, y1, x2, y2, **kwargs)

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
    kwargs.setdefault("smooth", True)
    kwargs.setdefault("splinesteps", 24)
    return canvas.create_polygon(points, **kwargs)


# 语义别名，便于按 snake_case 导入
draw_rounded_rect = RoundedRect


class FlatButton(tk.Canvas):
    """自绘精致圆角按钮。

    支持 ``variant``：
    - ``"primary"``：墨黑（深色主题下为象牙反白）主按钮
    - ``"accent"``：朱砂红强调按钮
    - ``"success"``：松烟黛绿行动按钮
    - ``"danger"``：朱砂警示按钮
    - ``"secondary"``：素雅描边次级按钮
    - ``"ghost"``：极简透明文字按钮
    """

    def __init__(
        self,
        parent: tk.Misc,
        text: str = "",
        command: Optional[Callable[[], Any]] = None,
        theme: Theme = PAPER_THEME,
        variant: str = "secondary",
        width: Optional[int] = None,
        height: int = 34,
        radius: int = 8,
        font: Optional[Tuple[Any, ...]] = None,
        padx: int = 16,
        state: str = tk.NORMAL,
        bg_key: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        self._theme: Theme = theme
        self._text: str = str(text)
        self._command: Optional[Callable[[], Any]] = command
        self._variant: str = variant
        self._fixed_width: Optional[int] = width
        self._height: int = max(24, int(height))
        self._radius: int = int(radius)
        self._padx: int = int(padx)
        self._font: Tuple[Any, ...] = font or (
            FONT_UI,
            10,
            "bold" if variant in ("primary", "accent", "success", "danger") else "normal",
        )
        self._enabled: bool = _normalize_state(state) != tk.DISABLED
        self._hovered: bool = False
        self._pressed: bool = False
        self._bg_key: Optional[str] = _detect_surface_key(parent, theme, bg_key)

        req_w = self._compute_auto_width() if width is None else int(width)
        surface = _resolve_surface_bg(parent, theme, self._bg_key)

        kwargs.setdefault("highlightthickness", 0)
        kwargs.setdefault("bd", 0)
        kwargs.setdefault("relief", tk.FLAT)
        kwargs.setdefault("bg", surface)
        super().__init__(
            parent,
            width=req_w,
            height=self._height,
            cursor="hand2" if self._enabled else "",
            **kwargs,
        )

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Configure>", self._on_configure)
        self._redraw()

    def _compute_auto_width(self) -> int:
        tw, th = _measure_text(self._text, self._font)
        self._height = max(self._height, th + 10)
        return max(tw + self._padx * 2, 56)

    def _palette(self) -> Tuple[str, str, str, float]:
        """返回当前状态下的 (fill, outline, text_color, outline_width)。"""
        t = self._theme
        surface = str(self.cget("bg"))
        if not self._enabled:
            if self._variant == "ghost":
                return surface, "", t.disabled_fg, 0.0
            return t.disabled_bg, t.disabled_border, t.disabled_fg, 1.0

        v = self._variant
        if v == "primary":
            fill = t.ink_press if self._pressed else (t.ink_hover if self._hovered else t.ink)
            return fill, fill, t.ink_text, 0.0
        if v == "accent":
            fill = t.accent_press if self._pressed else (t.accent_hover if self._hovered else t.accent)
            return fill, fill, t.accent_text, 0.0
        if v == "success":
            fill = t.success_press if self._pressed else (t.success_hover if self._hovered else t.success)
            return fill, fill, t.success_text, 0.0
        if v == "danger":
            fill = t.danger_press if self._pressed else (t.danger_hover if self._hovered else t.danger)
            return fill, fill, t.danger_text, 0.0
        if v == "ghost":
            if self._pressed:
                return t.bg_subtle, "", t.text_primary, 0.0
            if self._hovered:
                return t.bg_hover, "", t.text_primary, 0.0
            return surface, "", t.text_secondary, 0.0

        # secondary（默认素雅描边）
        if self._pressed:
            return t.bg_subtle, t.border_strong, t.text_primary, 1.0
        if self._hovered:
            return t.bg_hover, t.border_strong, t.text_primary, 1.0
        return t.secondary_bg, t.border_strong, t.text_primary, 1.0

    def _current_size(self) -> Tuple[int, int]:
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 1:
            w = int(float(super().cget("width")))
        if h <= 1:
            h = int(float(super().cget("height")))
        return max(w, 2), max(h, 2)

    def _redraw(self) -> None:
        self.delete("all")
        w, h = self._current_size()
        fill, outline, fg, ow = self._palette()
        inset = 1.0 if ow > 0 else 0.5
        RoundedRect(
            self,
            inset,
            inset,
            w - inset,
            h - inset,
            radius=self._radius,
            fill=fill,
            outline=outline if ow > 0 else "",
            width=ow,
        )
        y_offset = 0.5 if (self._pressed and self._enabled) else 0.0
        self.create_text(
            w / 2.0,
            h / 2.0 + y_offset,
            text=self._text,
            fill=fg,
            font=self._font,
            anchor="center",
        )

    def _on_enter(self, _event: tk.Event) -> None:
        if not self._enabled:
            return
        self._hovered = True
        self._redraw()

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = False
        self._pressed = False
        self._redraw()

    def _on_press(self, _event: tk.Event) -> None:
        if not self._enabled:
            return
        self._pressed = True
        self._redraw()

    def _on_release(self, event: tk.Event) -> None:
        was_pressed = self._pressed
        self._pressed = False
        w, h = self._current_size()
        inside = 0 <= event.x <= w and 0 <= event.y <= h
        self._hovered = inside and self._enabled
        self._redraw()
        if was_pressed and inside and self._enabled:
            _invoke_callback(self._command)

    def _on_configure(self, _event: tk.Event) -> None:
        self._redraw()

    # 公共方法
    def set_text(self, text: str) -> None:
        self._text = str(text)
        if self._fixed_width is None:
            super().configure(width=self._compute_auto_width())
        self._redraw()

    def set_variant(self, variant: str) -> None:
        self._variant = str(variant)
        self._redraw()

    def set_command(self, command: Optional[Callable[[], Any]]) -> None:
        self._command = command

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self._hovered = False
            self._pressed = False
        super().configure(cursor="hand2" if self._enabled else "")
        self._redraw()

    def invoke(self) -> None:
        """以编程方式触发点击（禁用时无动作）。"""
        if self._enabled:
            _invoke_callback(self._command)

    def apply_theme(self, theme: Theme, bg_key: Optional[str] = None) -> None:
        self._theme = theme
        if bg_key is not None:
            self._bg_key = bg_key
        surface = _resolve_surface_bg(self.master, theme, self._bg_key)
        super().configure(bg=surface)
        self._redraw()

    # 兼容 tk.Button 的 configure / cget / 下标接口
    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        if isinstance(cnf, dict):
            kw = {**cnf, **kw}
            cnf = None
        if cnf is None and not kw:
            return super().configure()

        if "state" in kw:
            state_val = kw.pop("state")
            self.set_enabled(_normalize_state(state_val) != tk.DISABLED)
        if "text" in kw:
            self.set_text(kw.pop("text"))
        if "variant" in kw:
            self.set_variant(kw.pop("variant"))
        if "command" in kw:
            self.set_command(kw.pop("command"))
        if "font" in kw:
            self._font = kw.pop("font")
            self._redraw()
        if "width" in kw:
            self._fixed_width = int(kw["width"])
        if kw or cnf is not None:
            res = super().configure(cnf, **kw)
            self._redraw()
            return res
        return None

    config = configure

    def cget(self, key: str) -> Any:
        if key == "state":
            return tk.NORMAL if self._enabled else tk.DISABLED
        if key == "text":
            return self._text
        if key == "variant":
            return self._variant
        return super().cget(key)

    def __getitem__(self, key: str) -> Any:
        return self.cget(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.configure(**{key: value})


class SegmentedControl(tk.Canvas):
    """现代圆角分段选择器（底槽 + 选中项浮起卡片感）。"""

    def __init__(
        self,
        parent: tk.Misc,
        options: Sequence[Tuple[Any, str]],
        variable: Optional[tk.Variable] = None,
        command: Optional[Callable[..., Any]] = None,
        theme: Theme = PAPER_THEME,
        width: Optional[int] = None,
        height: int = 34,
        radius: int = 8,
        font: Optional[Tuple[Any, ...]] = None,
        state: str = tk.NORMAL,
        bg_key: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        if not options:
            raise ValueError("SegmentedControl requires at least one (value, label) option.")

        self._theme: Theme = theme
        self._items: List[Tuple[Any, str]] = [(v, str(lbl)) for v, lbl in options]
        self._variable: Optional[tk.Variable] = variable
        self._command: Optional[Callable[..., Any]] = command
        self._height: int = max(26, int(height))
        self._radius: int = int(radius)
        self._font: Tuple[Any, ...] = font or (FONT_UI, 9, "normal")
        self._font_active: Tuple[Any, ...] = (self._font[0], self._font[1], "bold")
        self._enabled: bool = _normalize_state(state) != tk.DISABLED
        self._hover_idx: int = -1
        self._syncing_var: bool = False
        self._trace_id: Optional[str] = None
        self._bg_key: Optional[str] = _detect_surface_key(parent, theme, bg_key)

        # 确定初始选中索引
        self._selected_idx: int = 0
        if self._variable is not None:
            try:
                cur_val = self._variable.get()
                idx = self._find_index(cur_val)
                if idx >= 0:
                    self._selected_idx = idx
                else:
                    self._syncing_var = True
                    self._variable.set(self._items[0][0])
                    self._syncing_var = False
            except tk.TclError:
                pass
            self._trace_id = self._variable.trace_add("write", self._on_var_write)

        req_w = self._compute_auto_width() if width is None else int(width)
        surface = _resolve_surface_bg(parent, theme, self._bg_key)

        kwargs.setdefault("highlightthickness", 0)
        kwargs.setdefault("bd", 0)
        kwargs.setdefault("relief", tk.FLAT)
        kwargs.setdefault("bg", surface)
        super().__init__(
            parent,
            width=req_w,
            height=self._height,
            cursor="hand2" if self._enabled else "",
            **kwargs,
        )

        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)
        self.bind("<Configure>", self._on_configure)
        self.bind("<Destroy>", self._on_destroy)
        self._redraw()

    def _compute_auto_width(self) -> int:
        max_seg = 54
        for _, label in self._items:
            tw, th = _measure_text(label, self._font_active)
            max_seg = max(max_seg, tw + 22)
            self._height = max(self._height, th + 12)
        return max_seg * len(self._items) + 8

    def _find_index(self, val: Any) -> int:
        for i, (opt_val, _) in enumerate(self._items):
            if opt_val == val:
                return i
        sval = str(val)
        for i, (opt_val, _) in enumerate(self._items):
            if str(opt_val) == sval:
                return i
        return -1

    def _current_size(self) -> Tuple[int, int]:
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 1:
            w = int(float(super().cget("width")))
        if h <= 1:
            h = int(float(super().cget("height")))
        return max(w, 2), max(h, 2)

    def _index_at_x(self, x: float) -> int:
        w, _ = self._current_size()
        pad = 3.0
        inner_w = max(w - pad * 2, 1.0)
        seg_w = inner_w / len(self._items)
        idx = int((x - pad) // seg_w)
        return max(0, min(len(self._items) - 1, idx))

    def _redraw(self) -> None:
        self.delete("all")
        w, h = self._current_size()
        t = self._theme
        pad = 3.0

        # 外底槽
        RoundedRect(
            self,
            1.0,
            1.0,
            w - 1.0,
            h - 1.0,
            radius=self._radius,
            fill=t.bg_subtle if self._enabled else t.disabled_bg,
            outline=t.border if self._enabled else t.disabled_border,
            width=1.0,
        )

        inner_w = max(w - pad * 2, 1.0)
        seg_w = inner_w / len(self._items)
        inner_r = max(4.0, self._radius - 2.0)

        for i, (_, label) in enumerate(self._items):
            sx1 = pad + i * seg_w
            sx2 = pad + (i + 1) * seg_w
            sy1 = pad
            sy2 = h - pad
            is_sel = i == self._selected_idx
            is_hov = i == self._hover_idx and self._enabled and not is_sel

            if is_sel:
                RoundedRect(
                    self,
                    sx1 + 0.5,
                    sy1,
                    sx2 - 0.5,
                    sy2,
                    radius=inner_r,
                    fill=t.seg_active_bg if self._enabled else t.bg_panel,
                    outline=t.seg_active_border if self._enabled else t.disabled_border,
                    width=1.0,
                )
                fg = t.text_primary if self._enabled else t.disabled_fg
                font = self._font_active
            elif is_hov:
                RoundedRect(
                    self,
                    sx1 + 0.5,
                    sy1,
                    sx2 - 0.5,
                    sy2,
                    radius=inner_r,
                    fill=t.bg_hover,
                    outline="",
                    width=0.0,
                )
                fg = t.text_primary
                font = self._font
            else:
                fg = t.text_secondary if self._enabled else t.disabled_fg
                font = self._font

            self.create_text(
                (sx1 + sx2) / 2.0,
                (sy1 + sy2) / 2.0,
                text=label,
                fill=fg,
                font=font,
                anchor="center",
            )

    def _on_motion(self, event: tk.Event) -> None:
        if not self._enabled:
            return
        idx = self._index_at_x(event.x)
        if idx != self._hover_idx:
            self._hover_idx = idx
            self._redraw()

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover_idx != -1:
            self._hover_idx = -1
            self._redraw()

    def _on_click(self, event: tk.Event) -> None:
        if not self._enabled:
            return
        w, h = self._current_size()
        if not (0 <= event.x <= w and 0 <= event.y <= h):
            return
        idx = self._index_at_x(event.x)
        if idx == self._selected_idx:
            return
        self._select_index(idx, trigger_command=True)

    def _select_index(self, idx: int, trigger_command: bool) -> None:
        self._selected_idx = idx
        val = self._items[idx][0]
        if self._variable is not None:
            self._syncing_var = True
            try:
                self._variable.set(val)
            finally:
                self._syncing_var = False
        self._redraw()
        if trigger_command:
            _invoke_callback(self._command, val)

    def _on_var_write(self, *_args: Any) -> None:
        if self._syncing_var or self._variable is None:
            return
        try:
            val = self._variable.get()
        except tk.TclError:
            return
        idx = self._find_index(val)
        if idx >= 0 and idx != self._selected_idx:
            self._selected_idx = idx
            self._redraw()

    def _on_configure(self, _event: tk.Event) -> None:
        self._redraw()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._variable is not None and self._trace_id is not None:
            try:
                self._variable.trace_remove("write", self._trace_id)
            except tk.TclError:
                pass
            self._trace_id = None

    # 公共方法
    def get(self) -> Any:
        return self._items[self._selected_idx][0]

    def set(self, val: Any, trigger_command: bool = False) -> None:
        idx = self._find_index(val)
        if idx < 0:
            raise ValueError(f"Value {val!r} not in SegmentedControl options.")
        self._select_index(idx, trigger_command=trigger_command)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self._hover_idx = -1
        super().configure(cursor="hand2" if self._enabled else "")
        self._redraw()

    def apply_theme(self, theme: Theme, bg_key: Optional[str] = None) -> None:
        self._theme = theme
        if bg_key is not None:
            self._bg_key = bg_key
        surface = _resolve_surface_bg(self.master, theme, self._bg_key)
        super().configure(bg=surface)
        self._redraw()

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        if isinstance(cnf, dict):
            kw = {**cnf, **kw}
            cnf = None
        if cnf is None and not kw:
            return super().configure()
        if "state" in kw:
            self.set_enabled(_normalize_state(kw.pop("state")) != tk.DISABLED)
        if "command" in kw:
            self._command = kw.pop("command")
        if kw or cnf is not None:
            res = super().configure(cnf, **kw)
            self._redraw()
            return res
        return None

    config = configure

    def cget(self, key: str) -> Any:
        if key == "state":
            return tk.NORMAL if self._enabled else tk.DISABLED
        return super().cget(key)

    def __getitem__(self, key: str) -> Any:
        return self.cget(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.configure(**{key: value})


class ToggleSwitch(tk.Frame):
    """左侧标题（可选副描述）+ 右侧自绘胶囊拨动开关。"""

    _TRACK_W = 40
    _TRACK_H = 22

    def __init__(
        self,
        parent: tk.Misc,
        text: str = "",
        description: str = "",
        variable: Optional[tk.BooleanVar] = None,
        command: Optional[Callable[..., Any]] = None,
        theme: Theme = PAPER_THEME,
        active_tone: str = "success",  # "success" | "accent" | "ink"
        font: Optional[Tuple[Any, ...]] = None,
        desc_font: Optional[Tuple[Any, ...]] = None,
        state: str = tk.NORMAL,
        bg_key: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        self._theme: Theme = theme
        self._text: str = str(text)
        self._description: str = str(description)
        self._command: Optional[Callable[..., Any]] = command
        self._active_tone: str = active_tone
        self._font: Tuple[Any, ...] = font or (FONT_UI, 9, "normal")
        self._desc_font: Tuple[Any, ...] = desc_font or (FONT_UI, 8, "normal")
        self._enabled: bool = _normalize_state(state) != tk.DISABLED
        self._hovered: bool = False
        self._syncing_var: bool = False
        self._trace_id: Optional[str] = None
        self._bg_key: Optional[str] = _detect_surface_key(parent, theme, bg_key)

        surface = _resolve_surface_bg(parent, theme, self._bg_key)
        kwargs.setdefault("bg", surface)
        kwargs.setdefault("bd", 0)
        kwargs.setdefault("highlightthickness", 0)
        super().__init__(parent, **kwargs)

        self._variable: tk.BooleanVar = (
            variable if variable is not None else tk.BooleanVar(master=self, value=False)
        )
        self._value: bool = bool(self._variable.get())
        self._trace_id = self._variable.trace_add("write", self._on_var_write)

        # 左侧文本区
        self._text_box = tk.Frame(self, bg=surface, bd=0, highlightthickness=0)
        self._text_box.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 12))

        self._lbl_title = tk.Label(
            self._text_box,
            text=self._text,
            font=self._font,
            bg=surface,
            fg=theme.text_primary if self._enabled else theme.disabled_fg,
            anchor="w",
            justify=tk.LEFT,
        )
        self._lbl_title.pack(side=tk.TOP, fill=tk.X, anchor="w")

        self._lbl_desc: Optional[tk.Label] = None
        if self._description:
            self._lbl_desc = tk.Label(
                self._text_box,
                text=self._description,
                font=self._desc_font,
                bg=surface,
                fg=theme.text_muted if self._enabled else theme.disabled_fg,
                anchor="w",
                justify=tk.LEFT,
            )
            self._lbl_desc.pack(side=tk.TOP, fill=tk.X, anchor="w", pady=(1, 0))

        # 右侧自绘胶囊开关
        self._canvas = tk.Canvas(
            self,
            width=self._TRACK_W,
            height=self._TRACK_H,
            bg=surface,
            bd=0,
            highlightthickness=0,
            relief=tk.FLAT,
            cursor="hand2" if self._enabled else "",
        )
        self._canvas.pack(side=tk.RIGHT, anchor="center")

        click_targets: List[tk.Misc] = [self, self._text_box, self._lbl_title, self._canvas]
        if self._lbl_desc is not None:
            click_targets.append(self._lbl_desc)
        for widget in click_targets:
            widget.bind("<ButtonRelease-1>", self._on_click)
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
            try:
                widget.configure(cursor="hand2" if self._enabled else "")
            except tk.TclError:
                pass

        self.bind("<Destroy>", self._on_destroy)
        self._redraw_switch()

    def _active_track_color(self) -> str:
        t = self._theme
        if self._active_tone == "accent":
            return t.accent_hover if self._hovered else t.accent
        if self._active_tone == "ink":
            return t.ink_hover if self._hovered else t.ink
        return t.success_hover if self._hovered else t.success

    def _redraw_switch(self) -> None:
        c = self._canvas
        c.delete("all")
        t = self._theme
        w, h = self._TRACK_W, self._TRACK_H
        r = h / 2.0

        if not self._enabled:
            track_fill = t.disabled_bg
            track_outline = t.disabled_border
            knob_fill = t.switch_knob_disabled
            knob_outline = t.disabled_border
        elif self._value:
            track_fill = self._active_track_color()
            track_outline = track_fill
            knob_fill = t.switch_knob
            knob_outline = ""
        else:
            track_fill = t.bg_hover if self._hovered else t.switch_off_bg
            track_outline = t.border_strong if self._hovered else t.border
            knob_fill = t.switch_knob
            knob_outline = t.switch_knob_border

        # 胶囊轨道（两端半圆 + 中段矩形，无锯齿完美圆帽）
        c.create_oval(1, 1, h - 1, h - 1, fill=track_fill, outline=track_outline, width=1)
        c.create_oval(w - h + 1, 1, w - 1, h - 1, fill=track_fill, outline=track_outline, width=1)
        c.create_rectangle(r, 1, w - r, h - 1, fill=track_fill, outline="")
        if track_outline:
            c.create_line(r, 1, w - r, 1, fill=track_outline, width=1)
            c.create_line(r, h - 1, w - r, h - 1, fill=track_outline, width=1)
            # 覆盖内侧半圆接缝
            c.create_oval(2, 2, h - 2, h - 2, fill=track_fill, outline="")
            c.create_oval(w - h + 2, 2, w - 2, h - 2, fill=track_fill, outline="")

        # 圆钮
        pad = 3
        knob_d = h - pad * 2
        kx1 = (w - pad - knob_d) if self._value else pad
        ky1 = pad
        c.create_oval(
            kx1,
            ky1,
            kx1 + knob_d,
            ky1 + knob_d,
            fill=knob_fill,
            outline=knob_outline,
            width=1 if knob_outline else 0,
        )

    def _on_enter(self, _event: tk.Event) -> None:
        if not self._enabled:
            return
        self._hovered = True
        self._redraw_switch()

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = False
        self._redraw_switch()

    def _on_click(self, _event: tk.Event) -> None:
        if not self._enabled:
            return
        self.toggle()

    def _on_var_write(self, *_args: Any) -> None:
        if self._syncing_var:
            return
        try:
            new_val = bool(self._variable.get())
        except tk.TclError:
            return
        if new_val != self._value:
            self._value = new_val
            self._redraw_switch()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._trace_id is not None:
            try:
                self._variable.trace_remove("write", self._trace_id)
            except tk.TclError:
                pass
            self._trace_id = None

    # 公共方法
    def get(self) -> bool:
        return self._value

    def set(self, value: bool, trigger_command: bool = False) -> None:
        new_val = bool(value)
        self._value = new_val
        self._syncing_var = True
        try:
            self._variable.set(new_val)
        finally:
            self._syncing_var = False
        self._redraw_switch()
        if trigger_command:
            _invoke_callback(self._command, new_val)

    def toggle(self) -> None:
        self.set(not self._value, trigger_command=True)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self._hovered = False
        cur = "hand2" if self._enabled else ""
        t = self._theme
        for widget in (self, self._text_box, self._lbl_title, self._canvas):
            widget.configure(cursor=cur)
        self._lbl_title.configure(fg=t.text_primary if self._enabled else t.disabled_fg)
        if self._lbl_desc is not None:
            self._lbl_desc.configure(
                cursor=cur,
                fg=t.text_muted if self._enabled else t.disabled_fg,
            )
        self._redraw_switch()

    def apply_theme(self, theme: Theme, bg_key: Optional[str] = None) -> None:
        self._theme = theme
        if bg_key is not None:
            self._bg_key = bg_key
        surface = _resolve_surface_bg(self.master, theme, self._bg_key)
        super().configure(bg=surface)
        self._text_box.configure(bg=surface)
        self._lbl_title.configure(
            bg=surface,
            fg=theme.text_primary if self._enabled else theme.disabled_fg,
        )
        if self._lbl_desc is not None:
            self._lbl_desc.configure(
                bg=surface,
                fg=theme.text_muted if self._enabled else theme.disabled_fg,
            )
        self._canvas.configure(bg=surface)
        self._redraw_switch()

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        if isinstance(cnf, dict):
            kw = {**cnf, **kw}
            cnf = None
        if cnf is None and not kw:
            return super().configure()
        if "state" in kw:
            self.set_enabled(_normalize_state(kw.pop("state")) != tk.DISABLED)
        if "text" in kw:
            self._text = str(kw.pop("text"))
            self._lbl_title.configure(text=self._text)
        if "command" in kw:
            self._command = kw.pop("command")
        if kw or cnf is not None:
            return super().configure(cnf, **kw)
        return None

    config = configure

    def cget(self, key: str) -> Any:
        if key == "state":
            return tk.NORMAL if self._enabled else tk.DISABLED
        if key == "text":
            return self._text
        return super().cget(key)

    def __getitem__(self, key: str) -> Any:
        return self.cget(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.configure(**{key: value})


class StatusPill(tk.Canvas):
    """紧凑雅致的圆角状态胶囊（低噪柔和底色 + 细腻色点 + 高可读性文字）。"""

    def __init__(
        self,
        parent: tk.Misc,
        text: str = "",
        tone: str = "neutral",  # "neutral" | "success" | "warning" | "danger" | "accent"
        theme: Theme = PAPER_THEME,
        show_dot: bool = True,
        height: int = 24,
        padx: int = 10,
        max_width: Optional[int] = None,
        font: Optional[Tuple[Any, ...]] = None,
        bg_key: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        self._theme: Theme = theme
        self._text: str = str(text)
        self._tone: str = str(tone)
        self._show_dot: bool = bool(show_dot)
        self._height: int = max(20, int(height))
        self._padx: int = int(padx)
        self._max_width: Optional[int] = max_width
        self._font: Tuple[Any, ...] = font or (FONT_UI, 8, "bold")
        self._bg_key: Optional[str] = _detect_surface_key(parent, theme, bg_key)

        surface = _resolve_surface_bg(parent, theme, self._bg_key)
        kwargs.setdefault("highlightthickness", 0)
        kwargs.setdefault("bd", 0)
        kwargs.setdefault("relief", tk.FLAT)
        kwargs.setdefault("bg", surface)
        req_w = self._compute_width()
        super().__init__(parent, width=req_w, height=self._height, **kwargs)
        self.bind("<Configure>", self._on_configure)
        self._redraw()

    def _tone_colors(self) -> Tuple[str, str, str, str]:
        """返回 (fill, border, text_fg, dot_color)。"""
        t = self._theme
        tone = self._tone
        if tone == "success":
            return t.success_soft, t.success_border, t.success_pill_fg, t.success
        if tone == "warning":
            return t.warning_soft, t.warning_border, t.warning_pill_fg, t.warning
        if tone == "danger":
            return t.danger_soft, t.danger_border, t.danger_pill_fg, t.danger
        if tone == "accent":
            return t.accent_soft, t.accent_border, t.accent_pill_fg, t.accent
        # neutral
        return t.bg_subtle, t.border, t.text_secondary, t.text_muted

    def _display_text(self) -> str:
        if not self._max_width:
            return self._text
        dot_space = 12 if self._show_dot else 0
        avail = max(self._max_width - self._padx * 2 - dot_space, 24)
        tw, _ = _measure_text(self._text, self._font)
        if tw <= avail:
            return self._text
        trimmed = self._text
        while len(trimmed) > 1:
            trimmed = trimmed[:-1]
            w, _ = _measure_text(trimmed + "…", self._font)
            if w <= avail:
                return trimmed + "…"
        return "…"

    def _compute_width(self) -> int:
        disp = self._display_text()
        tw, th = _measure_text(disp, self._font)
        self._height = max(self._height, th + 8)
        dot_space = 12 if (self._show_dot and disp) else 0
        w = tw + self._padx * 2 + dot_space
        if self._max_width is not None:
            w = min(w, self._max_width)
        return max(w, 32)

    def _redraw(self) -> None:
        self.delete("all")
        disp = self._display_text()
        w = self.winfo_width()
        h = self.winfo_height()
        req_w = int(float(super().cget("width")))
        req_h = int(float(super().cget("height")))
        if w <= 1:
            w = req_w
        if h <= 1:
            h = req_h
        # 以自身请求尺寸居中，防止被拉伸变形
        pill_w = min(w, req_w)
        pill_h = min(h, req_h)
        x0 = (w - pill_w) / 2.0
        y0 = (h - pill_h) / 2.0

        fill, border, fg, dot = self._tone_colors()
        RoundedRect(
            self,
            x0 + 1.0,
            y0 + 1.0,
            x0 + pill_w - 1.0,
            y0 + pill_h - 1.0,
            radius=(pill_h - 2.0) / 2.0,
            fill=fill,
            outline=border,
            width=1.0,
        )

        cy = y0 + pill_h / 2.0
        if self._show_dot and disp:
            dot_r = 3.0
            dot_cx = x0 + self._padx + dot_r
            self.create_oval(
                dot_cx - dot_r,
                cy - dot_r,
                dot_cx + dot_r,
                cy + dot_r,
                fill=dot,
                outline="",
            )
            self.create_text(
                dot_cx + dot_r + 6.0,
                cy,
                text=disp,
                fill=fg,
                font=self._font,
                anchor="w",
            )
        else:
            self.create_text(
                x0 + pill_w / 2.0,
                cy,
                text=disp,
                fill=fg,
                font=self._font,
                anchor="center",
            )

    def _on_configure(self, _event: tk.Event) -> None:
        self._redraw()

    # 公共方法
    def set_state(self, text: str, tone: Optional[str] = None) -> None:
        self._text = str(text)
        if tone is not None:
            self._tone = str(tone)
        new_w = self._compute_width()
        super().configure(width=new_w, height=self._height)
        self._redraw()

    def apply_theme(self, theme: Theme, bg_key: Optional[str] = None) -> None:
        self._theme = theme
        if bg_key is not None:
            self._bg_key = bg_key
        surface = _resolve_surface_bg(self.master, theme, self._bg_key)
        super().configure(bg=surface)
        self._redraw()

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        if isinstance(cnf, dict):
            kw = {**cnf, **kw}
            cnf = None
        if cnf is None and not kw:
            return super().configure()
        changed = False
        if "text" in kw:
            self._text = str(kw.pop("text"))
            changed = True
        if "tone" in kw:
            self._tone = str(kw.pop("tone"))
            changed = True
        if changed:
            new_w = self._compute_width()
            super().configure(width=new_w, height=self._height)
            self._redraw()
        if kw or cnf is not None:
            res = super().configure(cnf, **kw)
            self._redraw()
            return res
        return None

    config = configure

    def cget(self, key: str) -> Any:
        if key == "text":
            return self._text
        if key == "tone":
            return self._tone
        if key in ("fg", "foreground"):
            return self._tone_colors()[3]
        return super().cget(key)

    def __getitem__(self, key: str) -> Any:
        return self.cget(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.configure(**{key: value})


class CleanSlider(tk.Frame):
    """极简标题 + 右侧等宽数值 + 细轨道圆钮 Canvas 滑块。"""

    _TRACK_CANVAS_H = 22
    _KNOB_R = 7.0
    _TRACK_H = 4.0

    def __init__(
        self,
        parent: tk.Misc,
        label: str = "",
        from_: float = 0,
        to: float = 100,
        variable: Optional[tk.Variable] = None,
        command: Optional[Callable[..., Any]] = None,
        resolution: float = 1,
        unit: str = "",
        value_format: Optional[str] = None,
        theme: Theme = PAPER_THEME,
        state: str = tk.NORMAL,
        bg_key: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        self._theme: Theme = theme
        self._label_text: str = str(label)
        self._from: float = float(from_)
        self._to: float = float(to)
        self._resolution: float = max(float(resolution), 1e-6)
        self._unit: str = str(unit)
        self._value_format: Optional[str] = value_format
        self._command: Optional[Callable[..., Any]] = command
        self._enabled: bool = _normalize_state(state) != tk.DISABLED
        self._hovered: bool = False
        self._dragging: bool = False
        self._syncing_var: bool = False
        self._trace_id: Optional[str] = None
        self._bg_key: Optional[str] = _detect_surface_key(parent, theme, bg_key)

        self._is_int: bool = isinstance(variable, tk.IntVar) or (
            float(self._resolution).is_integer()
            and float(self._from).is_integer()
            and float(self._to).is_integer()
            and not isinstance(variable, tk.DoubleVar)
        )

        surface = _resolve_surface_bg(parent, theme, self._bg_key)
        kwargs.setdefault("bg", surface)
        kwargs.setdefault("bd", 0)
        kwargs.setdefault("highlightthickness", 0)
        super().__init__(parent, **kwargs)

        self._variable: Optional[tk.Variable] = variable
        if self._variable is not None:
            try:
                raw = float(self._variable.get())
            except (tk.TclError, ValueError, TypeError):
                raw = self._from
            self._value: float = self._clamp_and_snap(raw)
            self._trace_id = self._variable.trace_add("write", self._on_var_write)
        else:
            self._value = self._from

        # 顶行：标题 + 等宽数值
        self._header = tk.Frame(self, bg=surface, bd=0, highlightthickness=0)
        self._header.pack(side=tk.TOP, fill=tk.X, pady=(0, 2))

        self._lbl_title = tk.Label(
            self._header,
            text=self._label_text,
            font=(FONT_UI, 9, "normal"),
            bg=surface,
            fg=theme.text_secondary if self._enabled else theme.disabled_fg,
            anchor="w",
        )
        self._lbl_title.pack(side=tk.LEFT)

        self._lbl_value = tk.Label(
            self._header,
            text=self._format_value(self._value),
            font=(FONT_MONO, 9, "bold"),
            bg=surface,
            fg=theme.text_primary if self._enabled else theme.disabled_fg,
            anchor="e",
        )
        self._lbl_value.pack(side=tk.RIGHT)

        # 轨道 Canvas
        self._canvas = tk.Canvas(
            self,
            height=self._TRACK_CANVAS_H,
            bg=surface,
            bd=0,
            highlightthickness=0,
            relief=tk.FLAT,
            cursor="hand2" if self._enabled else "",
        )
        self._canvas.pack(side=tk.TOP, fill=tk.X)

        self._canvas.bind("<Configure>", self._on_configure)
        self._canvas.bind("<Enter>", self._on_enter)
        self._canvas.bind("<Leave>", self._on_leave)
        self._canvas.bind("<ButtonPress-1>", self._on_press)
        self._canvas.bind("<B1-Motion>", self._on_drag)
        self._canvas.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Destroy>", self._on_destroy)
        self._redraw_track()

    def _clamp_and_snap(self, raw: float) -> float:
        lo, hi = (self._from, self._to) if self._from <= self._to else (self._to, self._from)
        clamped = max(lo, min(hi, float(raw)))
        steps = round((clamped - self._from) / self._resolution)
        snapped = self._from + steps * self._resolution
        snapped = max(lo, min(hi, snapped))
        if self._is_int:
            return float(int(round(snapped)))
        return round(snapped, 6)

    def _typed_value(self, val: float) -> Any:
        return int(round(val)) if self._is_int else float(val)

    def _format_value(self, val: float) -> str:
        if self._value_format:
            txt = self._value_format.format(self._typed_value(val))
        elif self._is_int:
            txt = f"{int(round(val))}"
        else:
            decimals = 2 if self._resolution < 0.1 else 1
            txt = f"{val:.{decimals}f}"
        return f"{txt}{self._unit}" if self._unit else txt

    def _ratio(self) -> float:
        span = self._to - self._from
        if abs(span) < 1e-9:
            return 0.0
        return max(0.0, min(1.0, (self._value - self._from) / span))

    def _track_bounds(self) -> Tuple[float, float, float]:
        w = self._canvas.winfo_width()
        if w <= 1:
            w = max(int(float(self._canvas.cget("width"))), 120)
        pad = self._KNOB_R + 2.0
        x1 = pad
        x2 = max(w - pad, x1 + 10.0)
        cy = self._TRACK_CANVAS_H / 2.0
        return x1, x2, cy

    def _x_to_value(self, x: float) -> float:
        x1, x2, _ = self._track_bounds()
        ratio = max(0.0, min(1.0, (x - x1) / max(x2 - x1, 1.0)))
        return self._clamp_and_snap(self._from + ratio * (self._to - self._from))

    def _redraw_track(self) -> None:
        c = self._canvas
        c.delete("all")
        t = self._theme
        x1, x2, cy = self._track_bounds()
        half_th = self._TRACK_H / 2.0
        kx = x1 + self._ratio() * (x2 - x1)

        if self._enabled:
            track_bg = t.bg_subtle
            track_border = t.border
            active_fill = t.ink
            knob_fill = t.switch_knob
            knob_outline = t.ink_hover if (self._hovered or self._dragging) else t.ink
        else:
            track_bg = t.disabled_bg
            track_border = t.disabled_border
            active_fill = t.disabled_border
            knob_fill = t.switch_knob_disabled
            knob_outline = t.disabled_border

        # 底层细轨道
        RoundedRect(
            c,
            x1,
            cy - half_th,
            x2,
            cy + half_th,
            radius=half_th,
            fill=track_bg,
            outline=track_border,
            width=1.0,
        )

        # 左侧进度条
        if kx > x1 + 1.5:
            RoundedRect(
                c,
                x1,
                cy - half_th,
                kx,
                cy + half_th,
                radius=half_th,
                fill=active_fill,
                outline="",
                width=0.0,
            )

        # 圆形滑块手柄
        kr = self._KNOB_R + (0.8 if (self._dragging and self._enabled) else 0.0)
        c.create_oval(
            kx - kr,
            cy - kr,
            kx + kr,
            cy + kr,
            fill=knob_fill,
            outline=knob_outline,
            width=2.0 if self._enabled else 1.5,
        )

    def _apply_new_value(self, new_val: float, trigger_command: bool) -> None:
        snapped = self._clamp_and_snap(new_val)
        changed = abs(snapped - self._value) > 1e-9
        self._value = snapped
        self._lbl_value.configure(text=self._format_value(self._value))
        if self._variable is not None:
            self._syncing_var = True
            try:
                self._variable.set(self._typed_value(self._value))
            finally:
                self._syncing_var = False
        self._redraw_track()
        if trigger_command and changed:
            _invoke_callback(self._command, self._typed_value(self._value))

    def _on_configure(self, _event: tk.Event) -> None:
        self._redraw_track()

    def _on_enter(self, _event: tk.Event) -> None:
        if not self._enabled:
            return
        self._hovered = True
        self._redraw_track()

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = False
        self._redraw_track()

    def _on_press(self, event: tk.Event) -> None:
        if not self._enabled:
            return
        self._dragging = True
        self._apply_new_value(self._x_to_value(event.x), trigger_command=True)

    def _on_drag(self, event: tk.Event) -> None:
        if not self._enabled or not self._dragging:
            return
        self._apply_new_value(self._x_to_value(event.x), trigger_command=True)

    def _on_release(self, event: tk.Event) -> None:
        if not self._dragging:
            return
        self._dragging = False
        if self._enabled:
            self._apply_new_value(self._x_to_value(event.x), trigger_command=True)
        else:
            self._redraw_track()

    def _on_var_write(self, *_args: Any) -> None:
        if self._syncing_var or self._variable is None:
            return
        try:
            raw = float(self._variable.get())
        except (tk.TclError, ValueError, TypeError):
            return
        snapped = self._clamp_and_snap(raw)
        if abs(snapped - self._value) > 1e-9:
            self._value = snapped
            self._lbl_value.configure(text=self._format_value(self._value))
            self._redraw_track()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._variable is not None and self._trace_id is not None:
            try:
                self._variable.trace_remove("write", self._trace_id)
            except tk.TclError:
                pass
            self._trace_id = None

    # 公共方法
    def get(self) -> Any:
        return self._typed_value(self._value)

    def set(self, value: float, trigger_command: bool = False) -> None:
        self._apply_new_value(float(value), trigger_command=trigger_command)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self._hovered = False
            self._dragging = False
        t = self._theme
        self._lbl_title.configure(fg=t.text_secondary if self._enabled else t.disabled_fg)
        self._lbl_value.configure(fg=t.text_primary if self._enabled else t.disabled_fg)
        self._canvas.configure(cursor="hand2" if self._enabled else "")
        self._redraw_track()

    def apply_theme(self, theme: Theme, bg_key: Optional[str] = None) -> None:
        self._theme = theme
        if bg_key is not None:
            self._bg_key = bg_key
        surface = _resolve_surface_bg(self.master, theme, self._bg_key)
        super().configure(bg=surface)
        self._header.configure(bg=surface)
        self._lbl_title.configure(
            bg=surface,
            fg=theme.text_secondary if self._enabled else theme.disabled_fg,
        )
        self._lbl_value.configure(
            bg=surface,
            fg=theme.text_primary if self._enabled else theme.disabled_fg,
        )
        self._canvas.configure(bg=surface)
        self._redraw_track()

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        if isinstance(cnf, dict):
            kw = {**cnf, **kw}
            cnf = None
        if cnf is None and not kw:
            return super().configure()
        if "state" in kw:
            self.set_enabled(_normalize_state(kw.pop("state")) != tk.DISABLED)
        if "label" in kw:
            self._label_text = str(kw.pop("label"))
            self._lbl_title.configure(text=self._label_text)
        if "command" in kw:
            self._command = kw.pop("command")
        if kw or cnf is not None:
            return super().configure(cnf, **kw)
        return None

    config = configure

    def cget(self, key: str) -> Any:
        if key == "state":
            return tk.NORMAL if self._enabled else tk.DISABLED
        if key == "label":
            return self._label_text
        return super().cget(key)

    def __getitem__(self, key: str) -> Any:
        return self.cget(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.configure(**{key: value})


_MATE_PATTERN = re.compile(r"([+-]?\s*M\s*\d+)", re.IGNORECASE)


def _clamp_winrate(value: Any, default: float = 0.5) -> float:
    """将输入胜率安全转换为 [0.0, 1.0] 合法浮点数。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(v) or math.isinf(v):
        return default
    return max(0.0, min(1.0, v))


def _extract_mate_tag(eval_text: str) -> Optional[str]:
    """从评估文案中提取紧凑必杀标记（例如 ``'+M3'``）。"""
    if not eval_text:
        return None
    m = _MATE_PATTERN.search(eval_text)
    if not m:
        return None
    raw = re.sub(r"\s+", "", m.group(1)).upper()
    if raw.startswith("-"):
        return f"+{raw[1:]}"
    if not raw.startswith("+"):
        return f"+{raw}"
    return raw


class WinrateBar(tk.Canvas):
    """Lizzie 风格精致垂直黑白胜率条（默认宽 26px）。

    - 上段柔和象牙白表示白方胜率，下段温润炭墨黑表示黑方胜率；
    - 中央配有极细 50% 均势刻度线；
    - 顶部与底部紧凑展示百分比数值（如 ``74%``）或必杀标记（如 ``+M3``），
      自动根据条宽适配字号确保绝不裁切溢出。
    """

    def __init__(
        self,
        parent: tk.Misc,
        theme: Theme = PAPER_THEME,
        width: int = 26,
        height: int = 320,
        bg_key: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        self._theme: Theme = theme
        self._black_winrate: float = 0.5
        self._eval_text: str = ""
        self._bg_key: Optional[str] = _detect_surface_key(parent, theme, bg_key)

        surface = _resolve_surface_bg(parent, theme, self._bg_key)
        kwargs.setdefault("highlightthickness", 0)
        kwargs.setdefault("bd", 0)
        kwargs.setdefault("relief", tk.FLAT)
        kwargs.setdefault("bg", surface)
        super().__init__(
            parent,
            width=max(20, int(width)),
            height=max(48, int(height)),
            **kwargs,
        )
        self.bind("<Configure>", self._on_configure)
        self._redraw()

    def _current_size(self) -> Tuple[int, int]:
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 1:
            w = int(float(super().cget("width")))
        if h <= 1:
            h = int(float(super().cget("height")))
        return max(w, 16), max(h, 40)

    def _fit_label(self, text: str, max_w: float) -> Tuple[str, Tuple[str, int, str]]:
        """在窄条宽度内自适应选择清晰像素字号，避免文字溢出。"""
        if not text:
            return "", (FONT_MONO, -9, "bold")
        candidates = [text]
        if text.endswith("%"):
            candidates.append(text[:-1])
        elif text.startswith("+M"):
            candidates.append(text[1:])  # +M12 -> M12

        for cand in candidates:
            for px in (10, 9, 8, 7):
                spec = (FONT_MONO, -px, "bold")
                tw, _ = _measure_text(cand, spec)
                if tw <= max_w:
                    return cand, spec
        return candidates[-1], (FONT_MONO, -7, "bold")

    def _redraw(self) -> None:
        self.delete("all")
        w, h = self._current_size()
        t = self._theme
        wr = self._black_winrate

        pad_x = 2.0
        pad_y = 2.0
        bx1 = pad_x
        bx2 = max(bx1 + 8.0, w - pad_x)
        by1 = pad_y
        by2 = max(by1 + 24.0, h - pad_y)
        bar_w = bx2 - bx1
        bar_h = by2 - by1
        radius = min(7.0, bar_w / 2.0, bar_h / 4.0)

        # 上段象牙白（白方）与下段温润炭墨黑（黑方）
        if t.is_dark:
            white_fill = blend_hex(t.stone_white, "#E5DFD3", 0.30)
            black_fill = blend_hex(t.stone_black, "#0E0D0C", 0.35)
            border_col = t.border_strong
        else:
            white_fill = blend_hex(t.stone_white, "#FFFFFF", 0.42)
            black_fill = blend_hex(t.stone_black, t.ink, 0.25)
            border_col = t.border_strong

        split_y = by1 + (1.0 - wr) * bar_h

        if wr >= 0.999:
            RoundedRect(self, bx1, by1, bx2, by2, radius=radius, fill=black_fill, outline="")
        elif wr <= 0.001:
            RoundedRect(self, bx1, by1, bx2, by2, radius=radius, fill=white_fill, outline="")
        elif (by2 - split_y) >= radius * 1.6:
            # 以白方完整胶囊打底，再覆盖下段黑方（顶部平直切齐）
            RoundedRect(self, bx1, by1, bx2, by2, radius=radius, fill=white_fill, outline="")
            RoundedRect(self, bx1, split_y, bx2, by2, radius=radius, fill=black_fill, outline="")
            flat_h = min(radius, (by2 - split_y) * 0.5)
            self.create_rectangle(
                bx1,
                split_y,
                bx2,
                split_y + flat_h,
                fill=black_fill,
                outline="",
            )
        else:
            # 黑方极薄时，以黑方完整胶囊打底，再覆盖上段白方（底部平直切齐）
            RoundedRect(self, bx1, by1, bx2, by2, radius=radius, fill=black_fill, outline="")
            if (split_y - by1) >= radius * 1.6:
                RoundedRect(self, bx1, by1, bx2, split_y, radius=radius, fill=white_fill, outline="")
                flat_h = min(radius, (split_y - by1) * 0.5)
                self.create_rectangle(
                    bx1,
                    split_y - flat_h,
                    bx2,
                    split_y,
                    fill=white_fill,
                    outline="",
                )
            else:
                self.create_rectangle(bx1, by1, bx2, split_y, fill=white_fill, outline="")

        # 黑白交界极细柔线（增强精致器物分层感）
        if 0.01 < wr < 0.99:
            seam_col = blend_hex(black_fill, white_fill, 0.48)
            self.create_line(bx1 + 1.0, split_y, bx2 - 1.0, split_y, fill=seam_col, width=1.0)

        # 中央 50% 均势刻度线（克制朱砂丝线）
        mid_y = (by1 + by2) * 0.5
        mid_col = blend_hex(t.accent, border_col, 0.28)
        self.create_line(bx1 + 1.5, mid_y, bx2 - 1.5, mid_y, fill=mid_col, width=1.2)

        # 外框收边（盖住接缝，圆角干脆利落）
        RoundedRect(
            self,
            bx1,
            by1,
            bx2,
            by2,
            radius=radius,
            fill="",
            outline=border_col,
            width=1.0,
        )

        # 顶部（白方）与底部（黑方）紧凑数值或必杀标记
        if bar_h >= 54:
            mate_tag = _extract_mate_tag(self._eval_text)
            b_pct = int(round(wr * 100.0))
            w_pct = 100 - b_pct

            white_is_mate = False
            black_is_mate = False
            if mate_tag is not None:
                if wr >= 0.5:
                    top_raw = f"{w_pct}%" if w_pct > 0 else ""
                    bot_raw = mate_tag
                    black_is_mate = True
                else:
                    top_raw = mate_tag
                    bot_raw = f"{b_pct}%" if b_pct > 0 else ""
                    white_is_mate = True
            else:
                top_raw = f"{w_pct}%"
                bot_raw = f"{b_pct}%"

            avail_w = max(bar_w - 3.0, 12.0)
            cx = (bx1 + bx2) * 0.5
            top_y = by1 + 11.0
            bot_y = by2 - 11.0

            dark_ink_fg = "#24211D"
            ivory_fg = "#F4EFE5"
            mate_on_dark = blend_hex(t.accent, "#F79B8A", 0.46)
            mate_on_light = t.accent

            if top_raw:
                top_txt, top_font = self._fit_label(top_raw, avail_w)
                top_on_black = split_y <= top_y + 4.0
                if white_is_mate:
                    top_fg = mate_on_dark if top_on_black else mate_on_light
                else:
                    top_fg = ivory_fg if top_on_black else dark_ink_fg
                self.create_text(cx, top_y, text=top_txt, fill=top_fg, font=top_font, anchor="center")

            if bot_raw:
                bot_txt, bot_font = self._fit_label(bot_raw, avail_w)
                bot_on_white = split_y >= bot_y - 4.0
                if black_is_mate:
                    bot_fg = mate_on_light if bot_on_white else mate_on_dark
                else:
                    bot_fg = dark_ink_fg if bot_on_white else ivory_fg
                self.create_text(cx, bot_y, text=bot_txt, fill=bot_fg, font=bot_font, anchor="center")

    def _on_configure(self, _event: tk.Event) -> None:
        self._redraw()

    def set_winrate(self, black_winrate: float, eval_text: str = "") -> None:
        """更新黑方视角胜率（0.0~1.0）与评估摘要（支持必杀标记如 ``+M3``）。"""
        self._black_winrate = _clamp_winrate(black_winrate, default=0.5)
        self._eval_text = str(eval_text or "").strip()
        self._redraw()

    def get_winrate(self) -> float:
        return self._black_winrate

    def apply_theme(self, theme: Theme, bg_key: Optional[str] = None) -> None:
        self._theme = theme
        if bg_key is not None:
            self._bg_key = bg_key
        surface = _resolve_surface_bg(self.master, theme, self._bg_key)
        super().configure(bg=surface)
        self._redraw()


class WinrateChart(tk.Canvas):
    """局势胜率折线走势图（适配复盘页，默认高 130px）。

    约定手数索引为 **1-based**（与 ``GameRecord.board_at_step`` 一致）：
    - ``values[0]`` 对应第 1 手（``step_index = 1``），``values[-1]`` 对应第 N 手；
    - 点击或拖动图表横轴自动定位最近一手并回调 ``on_select_step(step_index: int)``；
    - 支持 50% 均势虚线、柔和双段面积梯度填充与当前复盘手朱砂竖线高亮。
    """

    def __init__(
        self,
        parent: tk.Misc,
        theme: Theme = PAPER_THEME,
        on_select_step: Optional[Callable[[int], Any]] = None,
        width: int = 300,
        height: int = 130,
        bg_key: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        self._theme: Theme = theme
        self._on_select_step: Optional[Callable[[int], Any]] = on_select_step
        self._values: List[float] = []
        self._current_step: Optional[int] = None
        self._hover_step: Optional[int] = None
        self._dragging: bool = False
        self._bg_key: Optional[str] = _detect_surface_key(parent, theme, bg_key)

        surface = _resolve_surface_bg(parent, theme, self._bg_key)
        kwargs.setdefault("highlightthickness", 0)
        kwargs.setdefault("bd", 0)
        kwargs.setdefault("relief", tk.FLAT)
        kwargs.setdefault("bg", surface)
        super().__init__(
            parent,
            width=max(140, int(width)),
            height=max(80, int(height)),
            **kwargs,
        )

        self.bind("<Configure>", self._on_configure)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._redraw()

    def _current_size(self) -> Tuple[int, int]:
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 1:
            w = int(float(super().cget("width")))
        if h <= 1:
            h = int(float(super().cget("height")))
        return max(w, 120), max(h, 76)

    def _plot_rect(self) -> Tuple[float, float, float, float]:
        w, h = self._current_size()
        px1 = 30.0
        px2 = max(px1 + 24.0, w - 12.0)
        py1 = 24.0
        py2 = max(py1 + 28.0, h - 20.0)
        return px1, py1, px2, py2

    def _step_x(self, step_1based: int, count: int, px1: float, px2: float) -> float:
        if count <= 1:
            return (px1 + px2) * 0.5
        idx = max(0, min(count - 1, step_1based - 1))
        return px1 + (idx / (count - 1)) * (px2 - px1)

    def _val_y(self, wr: float, py1: float, py2: float) -> float:
        return py2 - _clamp_winrate(wr) * (py2 - py1)

    def _x_to_step(self, x: float) -> Optional[int]:
        n = len(self._values)
        if n <= 0:
            return None
        if n == 1:
            return 1
        px1, _, px2, _ = self._plot_rect()
        ratio = max(0.0, min(1.0, (x - px1) / max(px2 - px1, 1.0)))
        idx = int(round(ratio * (n - 1)))
        return max(1, min(n, idx + 1))

    def _redraw(self) -> None:
        self.delete("all")
        w, h = self._current_size()
        t = self._theme
        px1, py1, px2, py2 = self._plot_rect()
        plot_h = py2 - py1
        mid_y = (py1 + py2) * 0.5

        # 外卡片底框
        card_fill = t.bg_input if not t.is_dark else blend_hex(t.bg_panel, t.bg_root, 0.45)
        RoundedRect(
            self,
            1.0,
            1.0,
            w - 1.0,
            h - 1.0,
            radius=8.0,
            fill=card_fill,
            outline=t.border,
            width=1.0,
        )

        # 顶栏标题与当前数值摘要
        n = len(self._values)
        self.create_text(
            10.0,
            12.0,
            text="黑方胜率走势",
            fill=t.text_secondary,
            font=(FONT_UI, 8, "bold"),
            anchor="w",
        )

        active_step: Optional[int] = None
        if n > 0:
            if self._current_step is not None:
                if self._current_step >= 1:
                    active_step = min(n, self._current_step)
            else:
                active_step = n

        if active_step is not None and 1 <= active_step <= n:
            pct = int(round(self._values[active_step - 1] * 100.0))
            prefix = f"第 {active_step} 手" if self._current_step is not None else f"实况 · {n} 手"
            summary = f"{prefix}  黑 {pct}%"
            summary_col = t.accent if self._current_step is not None else t.text_primary
        elif self._current_step == 0 and n > 0:
            summary = "开局 · 黑 50%"
            summary_col = t.accent
        else:
            summary = "等待落子"
            summary_col = t.text_muted

        self.create_text(
            w - 10.0,
            12.0,
            text=summary,
            fill=summary_col,
            font=(FONT_MONO, 8, "bold"),
            anchor="e",
        )

        # 辅助水平细线（25% / 75%）与 50% 均势虚线
        grid_soft = blend_hex(card_fill, t.border, 0.55)
        for frac in (0.25, 0.75):
            gy = py2 - frac * plot_h
            self.create_line(px1, gy, px2, gy, fill=grid_soft, width=1.0)

        self.create_line(
            px1,
            mid_y,
            px2,
            mid_y,
            fill=t.border_strong,
            width=1.0,
            dash=(3, 3),
        )
        # 底轴细线
        self.create_line(px1, py2, px2, py2, fill=t.border, width=1.0)

        # 纵轴极简刻度（100 / 50 / 0）
        axis_font = (FONT_MONO, 7, "normal")
        self.create_text(px1 - 5.0, py1 + 2.0, text="100", fill=t.text_muted, font=axis_font, anchor="e")
        self.create_text(px1 - 5.0, mid_y, text="50", fill=t.text_secondary, font=axis_font, anchor="e")
        self.create_text(px1 - 5.0, py2 - 1.0, text="0", fill=t.text_muted, font=axis_font, anchor="e")

        if n == 0:
            self.create_text(
                (px1 + px2) * 0.5,
                mid_y - 1.0,
                text="落子后自动绘制局势胜率曲线",
                fill=t.text_muted,
                font=(FONT_UI, 8, "normal"),
                anchor="center",
            )
            return

        # 折线坐标序列
        coords: List[Tuple[float, float]] = []
        if n == 1:
            y_single = self._val_y(self._values[0], py1, py2)
            coords.append((px1, y_single))
            coords.append((px2, y_single))
        else:
            for idx, v in enumerate(self._values):
                coords.append((self._step_x(idx + 1, n, px1, px2), self._val_y(v, py1, py2)))

        line_col = t.ink if not t.is_dark else blend_hex(t.ink, "#F4EFE5", 0.35)

        # 柔和两层渐变面积填充（底层全区域轻晕 + 上层贴近曲线柔带，模拟自然渐变）
        base_fill = blend_hex(card_fill, line_col, 0.08 if not t.is_dark else 0.12)
        upper_fill = blend_hex(card_fill, line_col, 0.16 if not t.is_dark else 0.22)

        poly_base: List[float] = [coords[0][0], py2]
        for cx, cy in coords:
            poly_base.extend((cx, cy))
        poly_base.extend((coords[-1][0], py2))
        self.create_polygon(poly_base, fill=base_fill, outline="")

        # 贴近折线的第二层柔和过渡带，营造空气感渐变层次
        band_depth = max(8.0, plot_h * 0.28)
        poly_top: List[float] = []
        for cx, cy in coords:
            poly_top.extend((cx, cy))
        for cx, cy in reversed(coords):
            poly_top.extend((cx, min(py2, cy + band_depth)))
        self.create_polygon(poly_top, fill=upper_fill, outline="")

        # 重描 50% 均势虚线，使其清晰浮于面积填充之上
        self.create_line(
            px1,
            mid_y,
            px2,
            mid_y,
            fill=t.border_strong,
            width=1.0,
            dash=(3, 3),
        )

        # 主胜率折线
        flat_pts: List[float] = []
        for cx, cy in coords:
            flat_pts.extend((cx, cy))
        self.create_line(
            *flat_pts,
            fill=line_col,
            width=1.9,
            capstyle=tk.ROUND,
            joinstyle=tk.ROUND,
        )

        # 横轴步数刻度（首 / 中 / 尾）
        self.create_text(px1, py2 + 9.0, text="1", fill=t.text_muted, font=axis_font, anchor="w")
        if n >= 3:
            mid_step = (n + 1) // 2
            mx = self._step_x(mid_step, n, px1, px2)
            self.create_text(mx, py2 + 9.0, text=str(mid_step), fill=t.text_muted, font=axis_font, anchor="center")
        if n >= 2:
            self.create_text(px2, py2 + 9.0, text=str(n), fill=t.text_muted, font=axis_font, anchor="e")

        # 悬停参考细线
        if self._hover_step is not None and 1 <= self._hover_step <= n and self._hover_step != self._current_step:
            hx = self._step_x(self._hover_step, n, px1, px2)
            hy = self._val_y(self._values[self._hover_step - 1], py1, py2)
            self.create_line(hx, py1, hx, py2, fill=t.border_strong, width=1.0, dash=(2, 2))
            self.create_oval(
                hx - 3.0,
                hy - 3.0,
                hx + 3.0,
                hy + 3.0,
                fill=card_fill,
                outline=line_col,
                width=1.5,
            )

        # 当前选中复盘手：朱砂竖线 + 柔晕高光点
        if self._current_step is not None:
            if self._current_step <= 0:
                sx = px1
                self.create_line(sx, py1, sx, py2, fill=t.accent, width=1.3)
            else:
                step_clamped = min(n, self._current_step)
                sx = self._step_x(step_clamped, n, px1, px2)
                sy = self._val_y(self._values[step_clamped - 1], py1, py2)
                self.create_line(sx, py1, sx, py2, fill=t.accent, width=1.3)
                halo_col = blend_hex(card_fill, t.accent, 0.28)
                self.create_oval(sx - 6.0, sy - 6.0, sx + 6.0, sy + 6.0, fill=halo_col, outline="")
                self.create_oval(
                    sx - 3.6,
                    sy - 3.6,
                    sx + 3.6,
                    sy + 3.6,
                    fill=t.accent,
                    outline=card_fill,
                    width=1.4,
                )
        else:
            # 实况态：末尾落子静谧锚点
            lx = self._step_x(n, n, px1, px2)
            ly = self._val_y(self._values[-1], py1, py2)
            self.create_oval(
                lx - 3.2,
                ly - 3.2,
                lx + 3.2,
                ly + 3.2,
                fill=line_col,
                outline=card_fill,
                width=1.4,
            )

    def _on_configure(self, _event: tk.Event) -> None:
        self._redraw()

    def _on_motion(self, event: tk.Event) -> None:
        if not self._values:
            if self._hover_step is not None:
                self._hover_step = None
                self._redraw()
            return
        step = self._x_to_step(event.x)
        if step != self._hover_step:
            self._hover_step = step
            self._redraw()

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover_step is not None:
            self._hover_step = None
            self._redraw()

    def _select_from_x(self, x: float, force: bool = False) -> None:
        step = self._x_to_step(x)
        if step is None:
            return
        if not force and step == self._current_step:
            return
        self._current_step = step
        self._redraw()
        _invoke_callback(self._on_select_step, step)

    def _on_press(self, event: tk.Event) -> None:
        if not self._values:
            return
        self._dragging = True
        self._select_from_x(event.x, force=True)

    def _on_drag(self, event: tk.Event) -> None:
        if not self._dragging or not self._values:
            return
        self._select_from_x(event.x, force=False)

    def _on_release(self, _event: tk.Event) -> None:
        self._dragging = False

    def set_series(
        self,
        values: Sequence[float],
        current_step: Optional[int] = None,
    ) -> None:
        """设置胜率序列（每手黑方胜率 0.0~1.0）与当前复盘手数（1-based，None 表示实况）。"""
        self._values = [_clamp_winrate(v) for v in (values or ())]
        if current_step is None:
            self._current_step = None
        else:
            step_int = int(current_step)
            self._current_step = max(0, min(len(self._values), step_int))
        if self._hover_step is not None and self._hover_step > len(self._values):
            self._hover_step = None
        super().configure(cursor="hand2" if self._values else "")
        self._redraw()

    def set_on_select_step(self, callback: Optional[Callable[[int], Any]]) -> None:
        self._on_select_step = callback

    def apply_theme(self, theme: Theme, bg_key: Optional[str] = None) -> None:
        self._theme = theme
        if bg_key is not None:
            self._bg_key = bg_key
        surface = _resolve_surface_bg(self.master, theme, self._bg_key)
        super().configure(bg=surface)
        self._redraw()


__all__ = [
    "CleanSlider",
    "FlatButton",
    "RoundedRect",
    "SegmentedControl",
    "StatusPill",
    "ToggleSwitch",
    "WinrateBar",
    "WinrateChart",
    "draw_rounded_rect",
]
