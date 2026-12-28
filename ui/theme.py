"""『砚木 · 棋舍』东方极简棋馆设计系统（三主题色板与字体定义）。

提供三套手工调校的温润低噪东方器物色板：
- ``PAPER_THEME``：宣纸原木（默认浅色）
- ``CELADON_THEME``：青瓷宋韵（天青素瓷）
- ``INK_THEME``：墨砚胡桃（可选深色）
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, Tuple

# 字体家族常量（Windows 优先微软雅黑 UI + Consolas 等宽数字）
FONT_UI: str = "Microsoft YaHei UI"
FONT_MONO: str = "Consolas"


def font_ui(size: int = 10, weight: str = "normal") -> Tuple[str, int, str]:
    """返回标准无衬线 UI 字体元组。"""
    return (FONT_UI, int(size), weight)


def font_mono(size: int = 10, weight: str = "normal") -> Tuple[str, int, str]:
    """返回等宽数字/坐标/日志字体元组。"""
    return (FONT_MONO, int(size), weight)


def blend_hex(color_a: str, color_b: str, ratio: float) -> str:
    """按比例在线性 RGB 空间混合两个 #RRGGBB 颜色。

    ratio=0.0 返回 color_a，ratio=1.0 返回 color_b。
    """
    t = max(0.0, min(1.0, float(ratio)))
    a = color_a.lstrip("#")
    b = color_b.lstrip("#")
    if len(a) != 6 or len(b) != 6:
        return color_a
    r1, g1, b1 = int(a[0:2], 16), int(a[2:4], 16), int(a[4:6], 16)
    r2, g2, b2 = int(b[0:2], 16), int(b[2:4], 16), int(b[4:6], 16)
    r = round(r1 + (r2 - r1) * t)
    g = round(g1 + (g2 - g1) * t)
    bl = round(b1 + (b2 - b1) * t)
    return f"#{r:02X}{g:02X}{bl:02X}"


@dataclass(frozen=True)
class Theme:
    """不可变界面主题色板，同时支持属性访问与字典下标访问。"""

    # 元信息
    name: str
    label: str
    is_dark: bool

    # 基础表面层级
    bg_root: str
    bg_panel: str
    bg_subtle: str
    bg_input: str
    bg_hover: str

    # 边框与分割线
    border: str
    border_strong: str

    # 墨色文字层级
    text_primary: str
    text_secondary: str
    text_muted: str

    # 克制语义强调色
    accent: str
    accent_hover: str
    accent_press: str
    accent_soft: str
    accent_border: str
    accent_text: str
    accent_pill_fg: str

    ink: str
    ink_hover: str
    ink_press: str
    ink_text: str

    success: str
    success_hover: str
    success_press: str
    success_soft: str
    success_border: str
    success_text: str
    success_pill_fg: str

    warning: str
    warning_soft: str
    warning_border: str
    warning_pill_fg: str

    danger: str
    danger_hover: str
    danger_press: str
    danger_soft: str
    danger_border: str
    danger_text: str
    danger_pill_fg: str

    # 控件交互细节色
    disabled_bg: str
    disabled_fg: str
    disabled_border: str
    switch_off_bg: str
    switch_knob: str
    switch_knob_border: str
    switch_knob_disabled: str
    seg_active_bg: str
    seg_active_border: str
    secondary_bg: str

    # 仿真榧木棋盘与棋子色系
    board_outer: str
    board_wood: str
    board_wood_alt: str
    board_line: str
    board_coord: str
    board_shadow: str
    stone_black: str
    stone_black_hi: str
    stone_white: str
    stone_white_border: str
    stone_shadow: str

    @property
    def display_name(self) -> str:
        """主题中文展示名（与 ``label`` 等价）。"""
        return self.label

    def __getitem__(self, key: str) -> Any:
        try:
            return getattr(self, key)
        except AttributeError as exc:
            raise KeyError(key) from exc

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and hasattr(self, key)

    def to_dict(self) -> Dict[str, Any]:
        """导出为纯字典副本。"""
        return asdict(self)

    def to_legacy_colors(self) -> Dict[str, str]:
        """导出兼容旧版 ``COLORS`` 键名的色表，方便平滑对接既有测试与调用方。"""
        return {
            "bg": self.bg_root,
            "panel": self.bg_panel,
            "card": self.bg_panel,
            "subtle": self.bg_subtle,
            "input": self.bg_input,
            "hover": self.bg_hover,
            "border": self.border,
            "border_strong": self.border_strong,
            "text": self.text_primary,
            "fg": self.text_primary,
            "text_secondary": self.text_secondary,
            "muted": self.text_muted,
            "accent": self.accent,
            "ink": self.ink,
            "primary": self.ink,
            "success": self.success,
            "ok": self.success,
            "warning": self.warning,
            "danger": self.danger,
            "error": self.danger,
            "board_outer": self.board_outer,
            "board_wood": self.board_wood,
            "board_line": self.board_line,
            "board_coord": self.board_coord,
        }


# 宣纸原木（默认浅色）
PAPER_THEME = Theme(
    name="paper",
    label="宣纸浅色",
    is_dark=False,
    # 表面层级
    bg_root="#F3EFE6",
    bg_panel="#FAF8F3",
    bg_subtle="#ECE7DC",
    bg_input="#FFFFFF",
    bg_hover="#E8E2D5",
    # 边框
    border="#DDD6C8",
    border_strong="#C9BFA9",
    # 文字
    text_primary="#1E1C19",
    text_secondary="#6A645B",
    text_muted="#9A9387",
    # 朱砂主强调
    accent="#B63D2B",
    accent_hover="#9C3020",
    accent_press="#842719",
    accent_soft="#F4E2DE",
    accent_border="#E4C1BA",
    accent_text="#FAF8F3",
    accent_pill_fg="#9A2E1E",
    # 墨黑主按钮
    ink="#26231F",
    ink_hover="#3B3731",
    ink_press="#171512",
    ink_text="#FAF8F3",
    # 松烟黛绿
    success="#2D6A4F",
    success_hover="#23533D",
    success_press="#1A412F",
    success_soft="#DFECE5",
    success_border="#BFD8CA",
    success_text="#FAF8F3",
    success_pill_fg="#22543D",
    # 琥珀警示
    warning="#B7791F",
    warning_soft="#F5EBD6",
    warning_border="#E5D0A6",
    warning_pill_fg="#855510",
    # 朱砂警示
    danger="#B63D2B",
    danger_hover="#9C3020",
    danger_press="#842719",
    danger_soft="#F4E2DE",
    danger_border="#E4C1BA",
    danger_text="#FAF8F3",
    danger_pill_fg="#9A2E1E",
    # 控件交互色
    disabled_bg="#E6E1D6",
    disabled_fg="#A69F93",
    disabled_border="#D8D1C3",
    switch_off_bg="#D4CCBC",
    switch_knob="#FFFFFF",
    switch_knob_border="#C9BFA9",
    switch_knob_disabled="#EFECE4",
    seg_active_bg="#FAF8F3",
    seg_active_border="#D3C9B6",
    secondary_bg="#FFFFFF",
    # 榧木棋盘
    board_outer="#A87E4C",
    board_wood="#DFBF82",
    board_wood_alt="#D8B675",
    board_line="#5A4228",
    board_coord="#7B6142",
    board_shadow="#C8BEA9",
    stone_black="#22201D",
    stone_black_hi="#4B4741",
    stone_white="#F6F2E9",
    stone_white_border="#B9AE9A",
    stone_shadow="#A88958",
)


# 青瓷·宋韵（天青素瓷雅致主题）
CELADON_THEME = Theme(
    name="celadon",
    label="青瓷宋韵",
    is_dark=False,
    # 表面层级
    bg_root="#EDF2EF",
    bg_panel="#F7FAF8",
    bg_subtle="#E2EAE5",
    bg_input="#FFFFFF",
    bg_hover="#DCE6E0",
    # 边框
    border="#CEDAD4",
    border_strong="#B4C6BD",
    # 文字
    text_primary="#1B2A28",
    text_secondary="#586E6A",
    text_muted="#8AA09B",
    # 朱砂印泥克制强调
    accent="#B84333",
    accent_hover="#9E3527",
    accent_press="#862B1F",
    accent_soft="#F4E5E2",
    accent_border="#E3C4BE",
    accent_text="#F7FAF8",
    accent_pill_fg="#9A3123",
    # 黛青松烟主按钮
    ink="#213A36",
    ink_hover="#2E4E49",
    ink_press="#162825",
    ink_text="#F7FAF8",
    # 松青玉绿
    success="#2B6E5C",
    success_hover="#215749",
    success_press="#194439",
    success_soft="#DCECE7",
    success_border="#B9D7CE",
    success_text="#F7FAF8",
    success_pill_fg="#1F5647",
    # 釉金琥珀警示
    warning="#B97B22",
    warning_soft="#F4ECD8",
    warning_border="#E2CFAA",
    warning_pill_fg="#865612",
    # 朱砂警示
    danger="#B84333",
    danger_hover="#9E3527",
    danger_press="#862B1F",
    danger_soft="#F4E5E2",
    danger_border="#E3C4BE",
    danger_text="#F7FAF8",
    danger_pill_fg="#9A3123",
    # 控件交互色
    disabled_bg="#E4ECE7",
    disabled_fg="#99ACA7",
    disabled_border="#D1DDD7",
    switch_off_bg="#C8D6CF",
    switch_knob="#FFFFFF",
    switch_knob_border="#B4C6BD",
    switch_knob_disabled="#EDF3EF",
    seg_active_bg="#F7FAF8",
    seg_active_border="#BFCFC7",
    secondary_bg="#FFFFFF",
    # 浅玉榧木盘
    board_outer="#9B8259",
    board_wood="#DFC690",
    board_wood_alt="#D7BC83",
    board_line="#53422B",
    board_coord="#6D5C43",
    board_shadow="#C3CFC9",
    stone_black="#1E2524",
    stone_black_hi="#465350",
    stone_white="#F7F5EE",
    stone_white_border="#AEB6AD",
    stone_shadow="#A3926D",
)


# 墨砚胡桃（可选深色）
INK_THEME = Theme(
    name="ink",
    label="墨砚深色",
    is_dark=True,
    # 表面层级
    bg_root="#171614",
    bg_panel="#201E1B",
    bg_subtle="#2A2723",
    bg_input="#151412",
    bg_hover="#332F2A",
    # 边框
    border="#34302A",
    border_strong="#4A443B",
    # 文字
    text_primary="#EDE8DF",
    text_secondary="#A39B8F",
    text_muted="#736C62",
    # 朱砂强调
    accent="#C94B38",
    accent_hover="#D85B48",
    accent_press="#B03E2D",
    accent_soft="#38221E",
    accent_border="#5C342D",
    accent_text="#FAF8F3",
    accent_pill_fg="#EC806F",
    # 象牙反白主按钮
    ink="#E5DFD3",
    ink_hover="#F2ECE1",
    ink_press="#D2CABE",
    ink_text="#1A1815",
    # 松绿
    success="#3F8E68",
    success_hover="#4BA077",
    success_press="#327555",
    success_soft="#1D3328",
    success_border="#2F5542",
    success_text="#F7F5F0",
    success_pill_fg="#74C99E",
    # 琥珀警示
    warning="#D49535",
    warning_soft="#382C18",
    warning_border="#5B4624",
    warning_pill_fg="#EBB965",
    # 朱砂警示
    danger="#C94B38",
    danger_hover="#D85B48",
    danger_press="#B03E2D",
    danger_soft="#38221E",
    danger_border="#5C342D",
    danger_text="#FAF8F3",
    danger_pill_fg="#EC806F",
    # 控件交互色
    disabled_bg="#26231F",
    disabled_fg="#5E584F",
    disabled_border="#312D27",
    switch_off_bg="#3C3730",
    switch_knob="#F2EDE3",
    switch_knob_border="#564F45",
    switch_knob_disabled="#625C53",
    seg_active_bg="#36322C",
    seg_active_border="#4D473D",
    secondary_bg="#2A2723",
    # 榧木棋盘（微沉润胡桃木感）
    board_outer="#7A5A35",
    board_wood="#CFAF73",
    board_wood_alt="#C7A668",
    board_line="#46331E",
    board_coord="#6A5134",
    board_shadow="#0D0C0B",
    stone_black="#1B1917",
    stone_black_hi="#44403A",
    stone_white="#EFEAE0",
    stone_white_border="#9D927F",
    stone_shadow="#8F7143",
)


THEMES: Dict[str, Theme] = {
    "paper": PAPER_THEME,
    "celadon": CELADON_THEME,
    "ink": INK_THEME,
}

THEME_ORDER: Tuple[str, ...] = ("paper", "celadon", "ink")

THEME_LABELS: Dict[str, str] = {
    key: THEMES[key].label for key in THEME_ORDER
}

DEFAULT_THEME: Theme = PAPER_THEME


def get_theme(name: str) -> Theme:
    """按名称获取主题，未知名称回落至默认 ``PAPER_THEME``。"""
    return THEMES.get(str(name).lower(), PAPER_THEME)


def next_theme_name(current_name: str) -> str:
    """按 ``THEME_ORDER`` 顺序返回下一个主题名称。"""
    key = str(current_name).lower()
    if key in THEME_ORDER:
        idx = THEME_ORDER.index(key)
        return THEME_ORDER[(idx + 1) % len(THEME_ORDER)]
    return THEME_ORDER[0]


__all__ = [
    "CELADON_THEME",
    "DEFAULT_THEME",
    "FONT_MONO",
    "FONT_UI",
    "INK_THEME",
    "PAPER_THEME",
    "THEMES",
    "THEME_LABELS",
    "THEME_ORDER",
    "Theme",
    "blend_hex",
    "font_mono",
    "font_ui",
    "get_theme",
    "next_theme_name",
]
