"""弈连 · 五子棋连线引擎 V3.0 旗舰桌面工作台（『砚木 · 棋舍』东方极简美学）。

核心架构：
- 三套手工调校东方器物美学主题实时循环切换并持久化（宣纸浅色 / 青瓷宋韵 / 墨砚深色）；
- 迷你悬浮条模式（340×196 置顶精致悬浮窗，一键与完整工作台双向切换）；
- 左侧棋盘舞台：Lizzie 风格垂直黑白胜率条 + 仿真榧木手数棋盘 + 极简复盘与 SGF/PNG 导出工具栏；
- 右侧驾驶舱：常驻核心操控 + 4 分页（动态 / 复盘 / 引擎 / 视觉），全尺寸零裁切防线。
"""

from __future__ import annotations

import ctypes
import importlib
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Optional

from core import rapfi_installer
from core.config import AppConfig, DEFAULT_CONFIG_PATH
from core.controller import AUTO_COLOR, ConnectorController, ControllerSnapshot
from core.engine_base import BLACK, EMPTY, WHITE, EngineMove
from core.game_record import GameRecord
from core.paths import get_app_dir, get_asset_path, get_test_board_launch_cmd, is_frozen
from core.profiles import ProfileManager
from core.vision import grab_screen_rgb
from ui.board_canvas import GomokuBoardCanvas
from ui.hint_overlay import ScreenHintOverlay
from ui.overlay import BoardCalibrationOverlay, ColorPickerOverlay, PointPickerOverlay
from ui.theme import (
    CELADON_THEME,
    DEFAULT_THEME,
    FONT_MONO,
    FONT_UI,
    INK_THEME,
    PAPER_THEME,
    THEMES,
    THEME_LABELS,
    THEME_ORDER,
    Theme,
    get_theme,
    next_theme_name,
)
from ui.widgets import (
    CleanSlider,
    FlatButton,
    SegmentedControl,
    StatusPill,
    ToggleSwitch,
    WinrateBar,
    WinrateChart,
)

PROJECT_ROOT = get_app_dir()

# 兼容色表（指向默认『宣纸原木』主题）
COLORS: dict[str, str] = {
    **DEFAULT_THEME.to_legacy_colors(),
    "bg_root": DEFAULT_THEME.bg_root,
    "bg_panel": DEFAULT_THEME.bg_panel,
    "bg_card": DEFAULT_THEME.bg_panel,
    "bg_subtle": DEFAULT_THEME.bg_subtle,
    "bg_input": DEFAULT_THEME.bg_input,
    "bg_hover": DEFAULT_THEME.bg_hover,
    "border": DEFAULT_THEME.border,
    "border_strong": DEFAULT_THEME.border_strong,
    "text_primary": DEFAULT_THEME.text_primary,
    "text_secondary": DEFAULT_THEME.text_secondary,
    "text_muted": DEFAULT_THEME.text_muted,
    "accent": DEFAULT_THEME.accent,
    "accent_dark": DEFAULT_THEME.accent_hover,
    "ink": DEFAULT_THEME.ink,
    "success": DEFAULT_THEME.success,
    "success_dark": DEFAULT_THEME.success_hover,
    "danger": DEFAULT_THEME.danger,
    "danger_dark": DEFAULT_THEME.danger_hover,
    "warning": DEFAULT_THEME.warning,
    "board_frame": DEFAULT_THEME.board_outer,
    "board_wood": DEFAULT_THEME.board_wood,
    "board_wood_inner": DEFAULT_THEME.board_wood_alt,
    "board_line": DEFAULT_THEME.board_line,
    "board_coord": DEFAULT_THEME.board_coord,
    "recommend": DEFAULT_THEME.accent,
    "last_move": DEFAULT_THEME.accent,
}

FONT_FAMILY = FONT_UI if sys.platform == "win32" else "TkDefaultFont"
MONO_FONT = FONT_MONO if sys.platform == "win32" else "TkFixedFont"

DEFAULT_WINDOW_GEOMETRY = "1240x830"
NORMAL_MIN_SIZE = (1060, 740)
MINI_WINDOW_GEOMETRY = "340x196"
MINI_MIN_SIZE = (320, 186)

RULE_OPTIONS: list[tuple[int, str]] = [
    (0, "0 - 无禁手自由规则"),
    (1, "1 - 标准五子棋"),
    (4, "4 - Renju 禁手规则"),
]


def enable_dpi_awareness() -> None:
    """在 Windows 下启用 DPI 感知，防止屏幕缩放导致标定与点击坐标偏移。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _rgb_to_hex(rgb: list[int]) -> str:
    r = max(0, min(255, int(rgb[0]))) if len(rgb) > 0 else 0
    g = max(0, min(255, int(rgb[1]))) if len(rgb) > 1 else 0
    b = max(0, min(255, int(rgb[2]))) if len(rgb) > 2 else 0
    return f"#{r:02x}{g:02x}{b:02x}"


def _load_optional_symbol(module_name: str, attr_name: str) -> Any:
    """安全按需加载可选模块符号，缺失或导入失败时返回 None。"""
    try:
        mod = importlib.import_module(module_name)
        return getattr(mod, attr_name, None)
    except Exception:
        return None


def _format_engine_display_name(engine_type: str, gomocup_path: str, builtin_depth: int) -> str:
    """将引擎配置格式化为简洁清爽的展示名称。"""
    if engine_type == "gomocup":
        raw = str(gomocup_path or "").strip()
        if not raw:
            return "外接引擎 · 未指定"
        stem = Path(raw).stem
        tokens = [
            tok
            for tok in stem.replace("_", "-").split("-")
            if tok and tok.lower() not in ("pbrain", "win", "win64", "win32", "windows", "x64", "x86")
        ]
        if not tokens:
            return stem[:20]
        pretty: list[str] = []
        for tok in tokens[:3]:
            low = tok.lower()
            if low in ("avx2", "avx512", "sse", "sse2", "bmi2", "nnue", "cpu", "gpu"):
                pretty.append(tok.upper())
            elif low == "rapfi":
                pretty.append("Rapfi")
            elif low == "yixin":
                pretty.append("Yixin")
            else:
                pretty.append(tok.capitalize() if tok.islower() else tok)
        return " ".join(pretty)
    return f"内置 AI · {builtin_depth} 层"


def _truncate_display(text: str, max_units: float = 24.0) -> str:
    """按近似显示宽度（ASCII=1.0，全角/中文=1.8）优雅截断超长字符串。"""
    s = str(text or "").strip()
    if not s:
        return ""
    units = 0.0
    out: list[str] = []
    for ch in s:
        w = 1.0 if ord(ch) < 128 else 1.8
        if units + w > max_units:
            return "".join(out).rstrip(" ·|-") + "…"
        out.append(ch)
        units += w
    return s


def _format_eval_detail(raw_info: str, depth: int = 0) -> str:
    """将引擎评估详情精简为紧凑单行摘要，剥离协议前缀并防裁切。"""
    text = str(raw_info or "").strip()
    if not text:
        return ""
    for prefix in ("MESSAGE ", "INFO ", "DEBUG ", "ERROR "):
        if text.upper().startswith(prefix):
            text = text[len(prefix) :].strip()
            break

    # Rapfi 管道分隔信息（如 "Speed 518K | Depth 24-35 | Eval +480 | Node 362K"）：
    # 优先提炼 Depth 与 Eval 两段核心指标，确保与右侧胜率徽章清爽并存、零半字裁切
    if "|" in text:
        parts = [p.strip() for p in text.split("|") if p.strip()]
        depth_part = next((p for p in parts if p.lower().startswith("depth")), "")
        eval_part = next((p for p in parts if p.lower().startswith("eval")), "")
        speed_part = next((p for p in parts if p.lower().startswith("speed")), "")
        picked = [p for p in (depth_part, eval_part) if p]
        if not picked:
            picked = [p for p in (depth_part, speed_part) if p] or parts[:2]
        text = " · ".join(picked)

    if depth > 0 and "depth" not in text.lower() and "层" not in text and not text.startswith("D"):
        text = f"D{depth} · {text}"
    return _truncate_display(text, max_units=24.0)


class GomokuConnectorApp:
    """弈连 · 五子棋连线引擎 V3.0 主窗口应用。"""

    def __init__(
        self,
        root: Optional[tk.Tk] = None,
        config_path: Optional[Path] = None,
        enable_hotkeys: bool = True,
    ):
        enable_dpi_awareness()

        self._owns_root = root is None
        self.root = root if root is not None else tk.Tk()
        self.config_path = config_path or DEFAULT_CONFIG_PATH
        self.config = AppConfig.load(self.config_path)

        init_theme_key = str(getattr(self.config, "ui_theme", DEFAULT_THEME.name) or DEFAULT_THEME.name)
        self._theme: Theme = get_theme(init_theme_key)
        self._theme_name: str = self._theme.name
        self.config.ui_theme = self._theme_name

        self.profile_manager = ProfileManager()

        self._closing = False
        self._after_id: Optional[str] = None
        self._ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._hotkey_manager: Any = None
        self._last_hotkey_ts: dict[str, float] = {}

        # 迷你悬浮模式状态
        self._mini_mode: bool = False
        self._normal_geometry: str = DEFAULT_WINDOW_GEOMETRY
        self._rapfi_installing: bool = False

        # 实时对局与胜率状态
        n = self.config.vision.board_size
        self._current_board: list[list[int]] = [[EMPTY] * n for _ in range(n)]
        self._recommended_move: Optional[EngineMove] = None
        self._recommended_screen_pos: Optional[tuple[int, int]] = None
        self._last_played: Optional[tuple[int, int]] = None
        self._winner: int = EMPTY
        self._black_count: int = 0
        self._white_count: int = 0
        self._resolved_ai_color: int = (
            EMPTY
            if int(getattr(self.config.action, "ai_color", BLACK)) == AUTO_COLOR
            else int(getattr(self.config.action, "ai_color", BLACK))
        )
        self._status_text: str = "就绪 · 标定棋盘后即可开始连线"
        self._occluded: bool = False
        self._annotated_rgb: Optional[Any] = None
        self._perspective_mode: bool = False
        self._is_running_ui: bool = False

        # V3.0 胜率、手数与复盘状态
        self._black_winrate: float = 0.5
        self._eval_text: str = "均势"
        self._winrate_history: list[float] = []
        self._move_numbers: dict[tuple[int, int], int] = {}
        self._move_count: int = 0
        self._replay_step: Optional[int] = None

        # 主题管理注册表，用于三主题一键丝滑换肤
        self._surface_frames: list[tuple[tk.Widget, str, Optional[str]]] = []
        self._themed_labels: list[tuple[tk.Label, str, str]] = []
        self._themed_widgets: list[Any] = []
        self._dividers: list[tuple[tk.Frame, str]] = []

        # 屏幕穿透悬浮提示圈（辅助模式专属）
        self._hint_overlay: Optional[ScreenHintOverlay] = None
        try:
            self._hint_overlay = ScreenHintOverlay(self.root)
        except Exception:
            self._hint_overlay = None

        self.controller = ConnectorController(
            config=self.config,
            on_snapshot=self._on_controller_snapshot,
            on_log=self._on_controller_log,
        )

        self._init_window()
        self._init_variables()
        self._configure_ttk_styles()
        self._build_layout()

        self._refresh_region_label()
        self._refresh_color_swatches()
        self._refresh_profile_list()
        self._update_engine_field_states()
        self._update_vision_field_states()
        self._update_action_field_states()
        self._refresh_engine_summary()
        self._refresh_status_pills()
        self._refresh_replay_controls()
        self._sync_analytics_widgets()
        self._sync_board_canvas()
        self._sync_mini_bar()
        self._sync_hint_overlay()
        self._bind_local_shortcuts()

        if enable_hotkeys:
            self._init_global_hotkeys()

        self._append_log("系统就绪。建议先标定棋盘，再点击「扫描一次」确认识别准确。", "info")
        if self._has_auto_calibrate():
            self._append_log("已就绪自动亮度校准扩展 (core.auto_detect)。", "info")

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._schedule_queue_poll()

    # ------------------------------------------------------------------
    # 兼容性与只读状态属性
    # ------------------------------------------------------------------
    @property
    def _preview_photo(self) -> Optional[Any]:
        if hasattr(self, "board_canvas"):
            return self.board_canvas._preview_photo
        return None

    @_preview_photo.setter
    def _preview_photo(self, value: Optional[Any]) -> None:
        if hasattr(self, "board_canvas"):
            self.board_canvas._preview_photo = value

    @property
    def current_theme(self) -> Theme:
        return self._theme

    @property
    def theme_name(self) -> str:
        return self._theme_name

    @property
    def is_mini_mode(self) -> bool:
        return self._mini_mode

    @property
    def replay_step(self) -> Optional[int]:
        return self._replay_step

    # ------------------------------------------------------------------
    # 窗口、变量与极简 ttk 样式（仅用于 Combobox 与精简滚动条）
    # ------------------------------------------------------------------
    def _init_window(self) -> None:
        self.root.title("弈连 · 五子棋连线")
        self.root.configure(bg=self._theme.bg_root)
        self.root.geometry(DEFAULT_WINDOW_GEOMETRY)
        self.root.minsize(*NORMAL_MIN_SIZE)
        if sys.platform == "win32":
            try:
                ico = get_asset_path("yilian.ico")
                if ico.is_file():
                    self.root.iconbitmap(str(ico))
            except Exception:
                pass

    def _init_variables(self) -> None:
        vcfg = self.config.vision
        ecfg = self.config.engine
        acfg = self.config.action

        raw_vision_mode = getattr(vcfg, "mode", "smart")
        vision_mode = raw_vision_mode if raw_vision_mode in ("smart", "luma", "color") else "smart"
        self.var_vision_mode = tk.StringVar(master=self.root, value=vision_mode)
        self.var_black_luma = tk.IntVar(master=self.root, value=int(getattr(vcfg, "black_luma_max", 85)))
        self.var_white_luma = tk.IntVar(master=self.root, value=int(getattr(vcfg, "white_luma_min", 185)))
        self.var_stable_frames = tk.IntVar(master=self.root, value=max(1, int(getattr(vcfg, "stable_frames", 2))))

        self.var_engine_type = tk.StringVar(
            master=self.root,
            value=ecfg.engine_type if ecfg.engine_type in ("builtin", "gomocup") else "builtin",
        )
        self.var_builtin_depth = tk.IntVar(master=self.root, value=max(2, min(6, int(ecfg.builtin_depth))))
        self.var_gomocup_path = tk.StringVar(master=self.root, value=ecfg.gomocup_path)
        self.var_think_time = tk.IntVar(master=self.root, value=max(100, int(ecfg.think_time_ms)))

        rule_label = self._rule_code_to_label(ecfg.rule)
        self.var_rule_label = tk.StringVar(master=self.root, value=rule_label)

        raw_ai_color = int(getattr(acfg, "ai_color", BLACK))
        init_ai_color = raw_ai_color if raw_ai_color in (AUTO_COLOR, BLACK, WHITE) else BLACK
        self.var_ai_color = tk.IntVar(master=self.root, value=init_ai_color)
        self.var_action_mode = tk.StringVar(
            master=self.root,
            value=acfg.mode if acfg.mode in ("auto", "assist") else "auto",
        )
        self.var_move_away = tk.BooleanVar(
            master=self.root,
            value=bool(getattr(acfg, "move_away_after_click", True)),
        )
        self.var_double_click = tk.BooleanVar(
            master=self.root,
            value=bool(getattr(acfg, "double_click_confirm", True)),
        )
        self.var_background_mode = tk.BooleanVar(
            master=self.root,
            value=bool(getattr(acfg, "background_mode", True)),
        )
        try:
            dc_interval = float(getattr(acfg, "double_click_interval", 0.20))
        except (TypeError, ValueError):
            dc_interval = 0.20
        dc_interval = max(0.10, min(0.60, round(dc_interval, 2)))
        self.var_double_click_interval = tk.DoubleVar(master=self.root, value=dc_interval)

        # V3.0 新增开关与预设变量
        self.var_show_move_numbers = tk.BooleanVar(
            master=self.root,
            value=bool(getattr(self.config, "show_move_numbers", True)),
        )
        self.var_humanize_delay = tk.BooleanVar(
            master=self.root,
            value=bool(getattr(acfg, "humanize_delay", False)),
        )
        self.var_show_overlay_hint = tk.BooleanVar(
            master=self.root,
            value=bool(getattr(acfg, "show_overlay_hint", False)),
        )
        self.var_profile_name = tk.StringVar(
            master=self.root,
            value=str(getattr(self.config, "active_profile", "") or ""),
        )

        # 视图与分页变量
        self.var_view_mode = tk.StringVar(master=self.root, value="board")
        self.var_active_tab = tk.StringVar(master=self.root, value="activity")

        # 保留兼容数值显示变量
        self.var_black_luma_text = tk.StringVar(master=self.root, value=str(self.var_black_luma.get()))
        self.var_white_luma_text = tk.StringVar(master=self.root, value=str(self.var_white_luma.get()))
        self.var_depth_text = tk.StringVar(master=self.root, value=f"{self.var_builtin_depth.get()} 层")

    def _configure_ttk_styles(self) -> None:
        t = self._theme
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "Salon.TCombobox",
            fieldbackground=t.bg_input,
            background=t.bg_subtle,
            foreground=t.text_primary,
            arrowcolor=t.text_secondary,
            bordercolor=t.border,
            lightcolor=t.border,
            darkcolor=t.border,
            padding=(6, 4),
            font=(FONT_FAMILY, 9),
        )
        style.map(
            "Salon.TCombobox",
            fieldbackground=[("readonly", t.bg_input), ("disabled", t.disabled_bg)],
            foreground=[("readonly", t.text_primary), ("disabled", t.disabled_fg)],
            background=[("active", t.bg_hover), ("readonly", t.bg_subtle)],
            bordercolor=[("focus", t.border_strong)],
        )

        style.configure(
            "Salon.Vertical.TScrollbar",
            background=t.border_strong,
            troughcolor=t.bg_panel,
            bordercolor=t.bg_panel,
            darkcolor=t.border_strong,
            lightcolor=t.border_strong,
            arrowcolor=t.bg_panel,
            arrowsize=0,
            width=7,
            relief="flat",
        )
        style.map(
            "Salon.Vertical.TScrollbar",
            background=[("active", t.text_muted), ("pressed", t.text_secondary)],
        )

        # Combobox 下拉列表配色同步主题
        try:
            self.root.option_add("*TCombobox*Listbox.background", t.bg_input)
            self.root.option_add("*TCombobox*Listbox.foreground", t.text_primary)
            self.root.option_add("*TCombobox*Listbox.selectBackground", t.bg_hover)
            self.root.option_add("*TCombobox*Listbox.selectForeground", t.text_primary)
            self.root.option_add("*TCombobox*Listbox.font", (FONT_FAMILY, 9))
        except tk.TclError:
            pass

    @staticmethod
    def _rule_code_to_label(code: int) -> str:
        for rcode, label in RULE_OPTIONS:
            if rcode == code:
                return label
        return RULE_OPTIONS[0][1]

    @staticmethod
    def _rule_label_to_code(label: str) -> int:
        for rcode, rlabel in RULE_OPTIONS:
            if rlabel == label:
                return rcode
        try:
            return int(label.split("-", 1)[0].strip())
        except Exception:
            return 0

    # ------------------------------------------------------------------
    # 主题注册辅助
    # ------------------------------------------------------------------
    def _reg_frame(
        self,
        frame: tk.Widget,
        bg_key: str,
        border_key: Optional[str] = None,
    ) -> tk.Widget:
        self._surface_frames.append((frame, bg_key, border_key))
        return frame

    def _reg_label(
        self,
        label: tk.Label,
        bg_key: str,
        fg_key: str,
    ) -> tk.Label:
        self._themed_labels.append((label, bg_key, fg_key))
        return label

    def _reg_widget(self, widget: Any) -> Any:
        self._themed_widgets.append(widget)
        return widget

    def _make_divider(
        self,
        parent: tk.Widget,
        orient: str = "h",
        color_key: str = "border",
        length: Optional[int] = None,
    ) -> tk.Frame:
        t = self._theme
        color = getattr(t, color_key)
        if orient == "v":
            div = tk.Frame(parent, bg=color, width=1, height=length or 16, bd=0, highlightthickness=0)
        else:
            div = tk.Frame(parent, bg=color, height=1, bd=0, highlightthickness=0)
        self._dividers.append((div, color_key))
        return div

    def _style_entry(self, entry: tk.Entry, enabled: bool = True) -> None:
        t = self._theme
        entry.configure(
            bg=t.bg_input if enabled else t.disabled_bg,
            fg=t.text_primary if enabled else t.disabled_fg,
            disabledbackground=t.disabled_bg,
            disabledforeground=t.disabled_fg,
            readonlybackground=t.bg_input,
            insertbackground=t.text_primary,
            selectbackground=t.bg_hover,
            selectforeground=t.text_primary,
            highlightbackground=t.border,
            highlightcolor=t.border_strong,
        )

    def _style_spinbox(self, spin: tk.Spinbox) -> None:
        t = self._theme
        spin.configure(
            bg=t.bg_input,
            fg=t.text_primary,
            disabledbackground=t.disabled_bg,
            disabledforeground=t.disabled_fg,
            readonlybackground=t.bg_input,
            buttonbackground=t.bg_subtle,
            insertbackground=t.text_primary,
            selectbackground=t.bg_hover,
            selectforeground=t.text_primary,
            highlightbackground=t.border,
            highlightcolor=t.border_strong,
        )

    def _theme_button_label(self) -> str:
        return THEME_LABELS.get(self._theme_name, self._theme.display_name)

    # ------------------------------------------------------------------
    # 主界面布局与迷你悬浮条布局构建
    # ------------------------------------------------------------------
    def _build_layout(self) -> None:
        # 1) 完整工作台容器
        self._main_container = tk.Frame(self.root, bg=self._theme.bg_root, bd=0, highlightthickness=0)
        self._reg_frame(self._main_container, "bg_root")
        self._main_container.pack(fill=tk.BOTH, expand=True)

        self._build_header(self._main_container)

        body = tk.Frame(self._main_container, bg=self._theme.bg_root, bd=0, highlightthickness=0)
        self._reg_frame(body, "bg_root")
        body.pack(fill=tk.BOTH, expand=True, padx=20, pady=(12, 14))

        self._build_left_stage(body)
        self._build_right_cockpit(body)

        # 2) 迷你悬浮条容器（初始隐藏，切换迷你模式时一键展示）
        self._mini_container = self._build_mini_bar(self.root)

    def _build_header(self, parent: tk.Widget) -> None:
        t = self._theme
        header = tk.Frame(parent, bg=t.bg_panel, height=48, bd=0, highlightthickness=0)
        self._reg_frame(header, "bg_panel")
        header.pack(fill=tk.X, side=tk.TOP)
        header.pack_propagate(False)

        # 顶栏底部 1px 素雅分割线
        self._make_divider(parent, orient="h", color_key="border").pack(fill=tk.X, side=tk.TOP)

        # 左侧极简字标：弈连 | 五子棋连线
        brand_box = tk.Frame(header, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(brand_box, "bg_panel")
        brand_box.pack(side=tk.LEFT, padx=(20, 0))

        lbl_brand = tk.Label(
            brand_box,
            text="弈连",
            bg=t.bg_panel,
            fg=t.text_primary,
            font=(FONT_FAMILY, 15, "bold"),
        )
        self._reg_label(lbl_brand, "bg_panel", "text_primary")
        lbl_brand.pack(side=tk.LEFT)

        self._make_divider(brand_box, orient="v", color_key="border_strong", length=15).pack(
            side=tk.LEFT, padx=12
        )

        lbl_sub = tk.Label(
            brand_box,
            text="五子棋连线",
            bg=t.bg_panel,
            fg=t.text_muted,
            font=(FONT_FAMILY, 10),
        )
        self._reg_label(lbl_sub, "bg_panel", "text_muted")
        lbl_sub.pack(side=tk.LEFT)

        # 右侧：窗口绑定胶囊 + 三主题循环切换 + 迷你悬浮模式切换
        right_box = tk.Frame(header, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(right_box, "bg_panel")
        right_box.pack(side=tk.RIGHT, padx=(0, 18))

        self.btn_mini_mode = self._reg_widget(
            FlatButton(
                right_box,
                text="迷你",
                command=self.toggle_mini_mode,
                theme=t,
                variant="ghost",
                height=30,
                radius=7,
                padx=11,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.btn_mini_mode.pack(side=tk.RIGHT)

        self._make_divider(right_box, orient="v", color_key="border", length=15).pack(
            side=tk.RIGHT, padx=8
        )

        self.btn_theme = self._reg_widget(
            FlatButton(
                right_box,
                text=self._theme_button_label(),
                command=self.toggle_theme,
                theme=t,
                variant="ghost",
                height=30,
                radius=7,
                padx=11,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.btn_theme.pack(side=tk.RIGHT)

        self._make_divider(right_box, orient="v", color_key="border", length=15).pack(
            side=tk.RIGHT, padx=8
        )

        self.pill_window_bind = self._reg_widget(
            StatusPill(
                right_box,
                text="未绑定窗口",
                tone="neutral",
                theme=t,
                show_dot=True,
                height=26,
                padx=11,
                max_width=230,
                font=(FONT_FAMILY, 8, "bold"),
                bg_key="bg_panel",
            )
        )
        self.pill_window_bind.pack(side=tk.RIGHT)

    # ------------------------------------------------------------------
    # 迷你悬浮条模式（340×196 置顶精致悬浮窗）
    # ------------------------------------------------------------------
    def _build_mini_bar(self, parent: tk.Widget) -> tk.Frame:
        t = self._theme
        shell = tk.Frame(parent, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(shell, "bg_panel")

        inner = tk.Frame(shell, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(inner, "bg_panel")
        inner.pack(fill=tk.BOTH, expand=True, padx=14, pady=12)

        # 顶行：品牌标识 + 状态胶囊 + 展开工作台按钮
        row_top = tk.Frame(inner, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(row_top, "bg_panel")
        row_top.pack(fill=tk.X, pady=(0, 9))

        lbl_mini_brand = tk.Label(
            row_top,
            text="弈连",
            bg=t.bg_panel,
            fg=t.text_primary,
            font=(FONT_FAMILY, 11, "bold"),
        )
        self._reg_label(lbl_mini_brand, "bg_panel", "text_primary")
        lbl_mini_brand.pack(side=tk.LEFT, padx=(0, 8))

        self.mini_pill_status = self._reg_widget(
            StatusPill(
                row_top,
                text="就绪",
                tone="neutral",
                theme=t,
                show_dot=True,
                height=24,
                padx=9,
                max_width=136,
                font=(FONT_FAMILY, 8, "bold"),
                bg_key="bg_panel",
            )
        )
        self.mini_pill_status.pack(side=tk.LEFT)

        self.btn_expand_mode = self._reg_widget(
            FlatButton(
                row_top,
                text="展开",
                command=lambda: self.set_mini_mode(False),
                theme=t,
                variant="ghost",
                height=26,
                radius=7,
                padx=10,
                font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.btn_expand_mode.pack(side=tk.RIGHT)

        # 中行：实时胜率评估 + 最近推荐坐标卡片
        card = tk.Frame(
            inner,
            bg=t.bg_subtle,
            padx=12,
            pady=8,
            bd=0,
            highlightthickness=1,
            highlightbackground=t.border,
        )
        self._reg_frame(card, "bg_subtle", "border")
        card.pack(fill=tk.X, pady=(0, 10))

        self.lbl_mini_coord = tk.Label(
            card,
            text="待命",
            bg=t.bg_subtle,
            fg=t.accent,
            font=(MONO_FONT, 13, "bold"),
            anchor="e",
        )
        self._reg_label(self.lbl_mini_coord, "bg_subtle", "accent")
        self.lbl_mini_coord.pack(side=tk.RIGHT, padx=(10, 0))

        left_info = tk.Frame(card, bg=t.bg_subtle, bd=0, highlightthickness=0)
        self._reg_frame(left_info, "bg_subtle")
        left_info.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.lbl_mini_winrate = tk.Label(
            left_info,
            text="黑 50% · 白 50%",
            bg=t.bg_subtle,
            fg=t.text_primary,
            font=(MONO_FONT, 9, "bold"),
            anchor="w",
        )
        self._reg_label(self.lbl_mini_winrate, "bg_subtle", "text_primary")
        self.lbl_mini_winrate.pack(fill=tk.X)

        self.lbl_mini_eval = tk.Label(
            left_info,
            text="均势 · 等待对局",
            bg=t.bg_subtle,
            fg=t.text_secondary,
            font=(FONT_FAMILY, 8),
            anchor="w",
        )
        self._reg_label(self.lbl_mini_eval, "bg_subtle", "text_secondary")
        self.lbl_mini_eval.pack(fill=tk.X, pady=(2, 0))

        # 底行：大号启停连线按钮
        self.btn_mini_toggle_run = self._reg_widget(
            FlatButton(
                inner,
                text="开始连线   F9",
                command=self._on_toggle_run,
                theme=t,
                variant="primary",
                height=38,
                radius=9,
                font=(FONT_FAMILY, 10, "bold"),
                bg_key="bg_panel",
            )
        )
        self.btn_mini_toggle_run.pack(side=tk.BOTTOM, fill=tk.X)

        return shell

    def set_mini_mode(self, enabled: bool) -> None:
        """在 1240×830 完整工作台与 340×196 置顶迷你悬浮窗之间切换。"""
        target = bool(enabled)
        if target == self._mini_mode:
            return
        self._mini_mode = target

        if target:
            try:
                cur_geo = self.root.geometry()
                if cur_geo and not cur_geo.startswith("1x1"):
                    self._normal_geometry = cur_geo
            except tk.TclError:
                pass
            self._main_container.pack_forget()
            self._mini_container.pack(fill=tk.BOTH, expand=True)
            try:
                self.root.minsize(*MINI_MIN_SIZE)
                self.root.geometry(MINI_WINDOW_GEOMETRY)
                self.root.attributes("-topmost", True)
            except tk.TclError:
                pass
            self.btn_mini_mode.set_text("展开")
            self._sync_mini_bar()
        else:
            self._mini_container.pack_forget()
            self._main_container.pack(fill=tk.BOTH, expand=True)
            try:
                self.root.attributes("-topmost", False)
                self.root.minsize(*NORMAL_MIN_SIZE)
                self.root.geometry(self._normal_geometry or DEFAULT_WINDOW_GEOMETRY)
            except tk.TclError:
                pass
            self.btn_mini_mode.set_text("迷你")

    def toggle_mini_mode(self) -> None:
        self.set_mini_mode(not self._mini_mode)

    def _sync_mini_bar(self) -> None:
        if not hasattr(self, "mini_pill_status"):
            return
        # 状态胶囊
        if self._occluded:
            self.mini_pill_status.set_state("遮挡暂停", tone="warning")
        elif self._winner == BLACK:
            self.mini_pill_status.set_state("黑棋胜", tone="success")
        elif self._winner == WHITE:
            self.mini_pill_status.set_state("白棋胜", tone="accent")
        elif self._is_running_ui:
            self.mini_pill_status.set_state("连线中", tone="success")
        elif self._black_count + self._white_count > 0:
            self.mini_pill_status.set_state("对局中", tone="neutral")
        else:
            self.mini_pill_status.set_state("就绪", tone="neutral")

        # 实时黑白胜率与评估标签
        b_pct = int(round(max(0.0, min(1.0, self._black_winrate)) * 100.0))
        w_pct = 100 - b_pct
        self.lbl_mini_winrate.configure(text=f"黑 {b_pct}% · 白 {w_pct}%")

        eval_lbl = (self._eval_text or "均势").strip()
        total_moves = self._get_total_moves()
        if total_moves > 0:
            self.lbl_mini_eval.configure(text=f"{eval_lbl} · 第 {total_moves} 手")
        else:
            self.lbl_mini_eval.configure(text=f"{eval_lbl} · 等待落子")

        # 最近推荐坐标
        m = self._recommended_move
        if m is not None:
            n = self.config.vision.board_size
            coord = f"{chr(65 + m.x)}{n - m.y}"
            self.lbl_mini_coord.configure(text=coord)
        else:
            self.lbl_mini_coord.configure(text="待命")

        # 启停按钮状态
        if self._is_running_ui:
            self.btn_mini_toggle_run.set_text("停止连线   F9")
            self.btn_mini_toggle_run.set_variant("danger")
        else:
            self.btn_mini_toggle_run.set_text("开始连线   F9")
            self.btn_mini_toggle_run.set_variant("primary")

    # ------------------------------------------------------------------
    # 左侧主角区：状态栏 + 胜率条 + 仿真榧木手数棋盘 + 复盘导出工具栏
    # ------------------------------------------------------------------
    def _build_left_stage(self, parent: tk.Widget) -> None:
        t = self._theme
        left = tk.Frame(parent, bg=t.bg_root, bd=0, highlightthickness=0)
        self._reg_frame(left, "bg_root")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 18))

        # 1) 棋盘上方极简状态行
        top_bar = tk.Frame(left, bg=t.bg_root, bd=0, highlightthickness=0)
        self._reg_frame(top_bar, "bg_root")
        top_bar.pack(fill=tk.X, pady=(0, 8))

        counters = tk.Frame(top_bar, bg=t.bg_root, bd=0, highlightthickness=0)
        self._reg_frame(counters, "bg_root")
        counters.pack(side=tk.LEFT)

        self._black_dot_canvas = tk.Canvas(
            counters, width=14, height=14, bg=t.bg_root, bd=0, highlightthickness=0
        )
        self._black_dot_canvas.pack(side=tk.LEFT, padx=(0, 5))

        self.lbl_black_cnt = tk.Label(
            counters,
            text="黑 0",
            bg=t.bg_root,
            fg=t.text_primary,
            font=(FONT_FAMILY, 9, "bold"),
        )
        self._reg_label(self.lbl_black_cnt, "bg_root", "text_primary")
        self.lbl_black_cnt.pack(side=tk.LEFT, padx=(0, 14))

        self._white_dot_canvas = tk.Canvas(
            counters, width=14, height=14, bg=t.bg_root, bd=0, highlightthickness=0
        )
        self._white_dot_canvas.pack(side=tk.LEFT, padx=(0, 5))

        self.lbl_white_cnt = tk.Label(
            counters,
            text="白 0",
            bg=t.bg_root,
            fg=t.text_primary,
            font=(FONT_FAMILY, 9, "bold"),
        )
        self._reg_label(self.lbl_white_cnt, "bg_root", "text_primary")
        self.lbl_white_cnt.pack(side=tk.LEFT, padx=(0, 14))

        self._draw_stone_counter_icons()

        self.pill_side = self._reg_widget(
            StatusPill(
                top_bar,
                text="执黑先手",
                tone="neutral",
                theme=t,
                show_dot=False,
                height=24,
                padx=10,
                font=(FONT_FAMILY, 8, "bold"),
                bg_key="bg_root",
            )
        )
        self.pill_side.pack(side=tk.LEFT, padx=(0, 8))

        self.lbl_winner = self._reg_widget(
            StatusPill(
                top_bar,
                text="就绪",
                tone="neutral",
                theme=t,
                show_dot=True,
                height=24,
                padx=10,
                font=(FONT_FAMILY, 8, "bold"),
                bg_key="bg_root",
            )
        )
        self.lbl_winner.pack(side=tk.LEFT)
        self.lbl_run_dot = self.lbl_winner

        self.seg_view = self._reg_widget(
            SegmentedControl(
                top_bar,
                options=[("board", "棋盘"), ("perspective", "透视")],
                variable=self.var_view_mode,
                command=self._on_view_mode_changed,
                theme=t,
                width=126,
                height=30,
                radius=7,
                font=(FONT_FAMILY, 9),
                bg_key="bg_root",
            )
        )
        self.seg_view.pack(side=tk.RIGHT)

        # 2) 中央舞台：左侧紧贴垂直 WinrateBar（宽 26px）+ 右侧大面积仿真榧木棋盘
        board_stage = tk.Frame(left, bg=t.bg_root, bd=0, highlightthickness=0)
        self._reg_frame(board_stage, "bg_root")
        board_stage.pack(fill=tk.BOTH, expand=True)

        self.winrate_bar = self._reg_widget(
            WinrateBar(
                board_stage,
                theme=t,
                width=26,
                height=320,
                bg_key="bg_root",
            )
        )
        self.winrate_bar.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8), pady=10)

        self.board_canvas = self._reg_widget(
            GomokuBoardCanvas(
                board_stage,
                theme=t,
                board_size=self.config.vision.board_size,
                bg_key="bg_root",
            )
        )
        self.board_canvas.set_show_move_numbers(bool(self.var_show_move_numbers.get()))
        self.board_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # 3) 棋盘正下方：极简克制的复盘与导出工具栏
        replay_bar = tk.Frame(left, bg=t.bg_root, bd=0, highlightthickness=0)
        self._reg_frame(replay_bar, "bg_root")
        replay_bar.pack(fill=tk.X, pady=(7, 0))

        # 左侧步进按钮：|<  <  >  >|
        step_group = tk.Frame(replay_bar, bg=t.bg_root, bd=0, highlightthickness=0)
        self._reg_frame(step_group, "bg_root")
        step_group.pack(side=tk.LEFT)

        step_btn_specs = (
            ("btn_replay_first", "|<", self._on_replay_first),
            ("btn_replay_prev", "<", self._on_replay_prev),
            ("btn_replay_next", ">", self._on_replay_next),
            ("btn_replay_live", ">|", self._on_replay_live),
        )
        for idx, (attr, label, cmd) in enumerate(step_btn_specs):
            btn = self._reg_widget(
                FlatButton(
                    step_group,
                    text=label,
                    command=cmd,
                    theme=t,
                    variant="secondary",
                    height=26,
                    radius=6,
                    padx=8,
                    font=(MONO_FONT, 8, "bold"),
                    bg_key="bg_root",
                )
            )
            btn.pack(side=tk.LEFT, padx=(0 if idx == 0 else 4, 0))
            setattr(self, attr, btn)

        self.lbl_replay_step = tk.Label(
            replay_bar,
            text="第 0 / 0 手",
            bg=t.bg_root,
            fg=t.text_secondary,
            font=(MONO_FONT, 9),
        )
        self.lbl_replay_step.pack(side=tk.LEFT, padx=(10, 0))

        # 右侧：导出棋图 + 导出 SGF + 手数开关
        self.btn_export_png = self._reg_widget(
            FlatButton(
                replay_bar,
                text="导出棋图",
                command=self._on_export_png,
                theme=t,
                variant="secondary",
                height=26,
                radius=6,
                padx=9,
                font=(FONT_FAMILY, 8),
                bg_key="bg_root",
            )
        )
        self.btn_export_png.pack(side=tk.RIGHT)

        self.btn_export_sgf = self._reg_widget(
            FlatButton(
                replay_bar,
                text="导出 SGF",
                command=self._on_export_sgf,
                theme=t,
                variant="secondary",
                height=26,
                radius=6,
                padx=9,
                font=(FONT_FAMILY, 8),
                bg_key="bg_root",
            )
        )
        self.btn_export_sgf.pack(side=tk.RIGHT, padx=(0, 6))

        self._make_divider(replay_bar, orient="v", color_key="border", length=16).pack(
            side=tk.RIGHT, padx=10
        )

        self.sw_move_numbers = self._reg_widget(
            ToggleSwitch(
                replay_bar,
                text="手数",
                description="",
                variable=self.var_show_move_numbers,
                command=self._on_show_move_numbers_changed,
                theme=t,
                active_tone="ink",
                font=(FONT_FAMILY, 8),
                bg_key="bg_root",
            )
        )
        self.sw_move_numbers.pack(side=tk.RIGHT)

        # 4) 最底行克制单行状态条
        footer = tk.Frame(left, bg=t.bg_root, bd=0, highlightthickness=0)
        self._reg_frame(footer, "bg_root")
        footer.pack(fill=tk.X, pady=(6, 0))

        self.lbl_status = tk.Label(
            footer,
            text=self._status_text,
            bg=t.bg_root,
            fg=t.text_secondary,
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self.lbl_status.pack(side=tk.LEFT, fill=tk.X, expand=True)

        lbl_keys = tk.Label(
            footer,
            text="F8 扫描  ·  F9 启停  ·  F10 模式",
            bg=t.bg_root,
            fg=t.text_muted,
            font=(MONO_FONT, 8),
        )
        self._reg_label(lbl_keys, "bg_root", "text_muted")
        lbl_keys.pack(side=tk.RIGHT, padx=(12, 0))

    def _draw_stone_counter_icons(self) -> None:
        t = self._theme
        for canvas in (self._black_dot_canvas, self._white_dot_canvas):
            canvas.configure(bg=t.bg_root)
            canvas.delete("all")
        black_outline = "#877F73" if t.is_dark else t.border_strong
        black_fill = "#26231F" if t.is_dark else t.stone_black
        black_hi = "#756E63" if t.is_dark else "#555049"
        self._black_dot_canvas.create_oval(
            1.5, 1.5, 12.5, 12.5, fill=black_fill, outline=black_outline, width=1.2
        )
        self._black_dot_canvas.create_oval(
            3.8, 3.6, 7.0, 6.8, fill=black_hi, outline=""
        )

        self._white_dot_canvas.create_oval(
            1.5, 1.5, 12.5, 12.5, fill=t.stone_white, outline=t.stone_white_border, width=1.2
        )
        self._white_dot_canvas.create_oval(
            4.0, 3.8, 7.0, 6.8, fill="#FFFFFF", outline=""
        )

    # ------------------------------------------------------------------
    # 右侧极简驾驶舱（固定宽 396px，上半常驻核心 + 下半 4 分页）
    # ------------------------------------------------------------------
    def _build_right_cockpit(self, parent: tk.Widget) -> None:
        t = self._theme
        cockpit = tk.Frame(
            parent,
            bg=t.bg_panel,
            width=396,
            bd=0,
            highlightthickness=1,
            highlightbackground=t.border,
        )
        self._reg_frame(cockpit, "bg_panel", "border")
        cockpit.pack(side=tk.RIGHT, fill=tk.Y)
        cockpit.pack_propagate(False)

        inner = tk.Frame(cockpit, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(inner, "bg_panel")
        inner.pack(fill=tk.BOTH, expand=True, padx=18, pady=12)

        self._build_cockpit_top(inner)
        self._make_divider(inner, orient="h", color_key="border").pack(fill=tk.X, pady=(8, 8))
        self._build_cockpit_tabs(inner)

    def _build_cockpit_top(self, parent: tk.Widget) -> None:
        t = self._theme
        top = tk.Frame(parent, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(top, "bg_panel")
        top.pack(fill=tk.X)

        # 1) 主操作大按钮
        self.btn_toggle_run = self._reg_widget(
            FlatButton(
                top,
                text="开始连线   F9",
                command=self._on_toggle_run,
                theme=t,
                variant="primary",
                height=40,
                radius=9,
                font=(FONT_FAMILY, 11, "bold"),
                bg_key="bg_panel",
            )
        )
        self.btn_toggle_run.pack(fill=tk.X, pady=(0, 9))

        # 2) 执棋分段控件：黑先 | 白后 | 自动
        side_row = tk.Frame(top, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(side_row, "bg_panel")
        side_row.pack(fill=tk.X, pady=(0, 6))

        lbl_side = tk.Label(
            side_row,
            text="执棋",
            width=5,
            anchor="w",
            bg=t.bg_panel,
            fg=t.text_secondary,
            font=(FONT_FAMILY, 9),
        )
        self._reg_label(lbl_side, "bg_panel", "text_secondary")
        lbl_side.pack(side=tk.LEFT, padx=(0, 6))

        self.seg_ai_color = self._reg_widget(
            SegmentedControl(
                side_row,
                options=[(BLACK, "黑先"), (WHITE, "白后"), (AUTO_COLOR, "自动")],
                variable=self.var_ai_color,
                command=self._on_ai_color_changed,
                theme=t,
                height=30,
                radius=8,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.seg_ai_color.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # 自动识别专属紧凑信息条（仅选中「自动」时显示）
        self._auto_side_bar = tk.Frame(
            top,
            bg=t.bg_subtle,
            padx=10,
            pady=4,
            bd=0,
            highlightthickness=1,
            highlightbackground=t.border,
        )
        self._reg_frame(self._auto_side_bar, "bg_subtle", "border")

        self.lbl_auto_side = tk.Label(
            self._auto_side_bar,
            text="等待开局 · 自动探测",
            bg=t.bg_subtle,
            fg=t.text_secondary,
            font=(FONT_FAMILY, 8),
            anchor="w",
        )
        self.lbl_auto_side.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.btn_clear_badge = self._reg_widget(
            FlatButton(
                self._auto_side_bar,
                text="清除",
                command=self._on_clear_my_badge,
                theme=t,
                variant="ghost",
                height=22,
                radius=6,
                padx=8,
                font=(FONT_FAMILY, 8),
                bg_key="bg_subtle",
            )
        )
        self.btn_clear_badge.pack(side=tk.RIGHT, padx=(4, 0))

        self.btn_pick_badge = self._reg_widget(
            FlatButton(
                self._auto_side_bar,
                text="定位棋标",
                command=self._on_pick_my_badge,
                theme=t,
                variant="secondary",
                height=22,
                radius=6,
                padx=9,
                font=(FONT_FAMILY, 8),
                bg_key="bg_subtle",
            )
        )
        self.btn_pick_badge.pack(side=tk.RIGHT)

        # 3) 模式分段控件：自动落子 | 辅助提示
        self._mode_row = tk.Frame(top, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(self._mode_row, "bg_panel")
        self._mode_row.pack(fill=tk.X, pady=(0, 8))

        lbl_mode = tk.Label(
            self._mode_row,
            text="模式",
            width=5,
            anchor="w",
            bg=t.bg_panel,
            fg=t.text_secondary,
            font=(FONT_FAMILY, 9),
        )
        self._reg_label(lbl_mode, "bg_panel", "text_secondary")
        lbl_mode.pack(side=tk.LEFT, padx=(0, 6))

        self.seg_action_mode = self._reg_widget(
            SegmentedControl(
                self._mode_row,
                options=[("auto", "自动落子"), ("assist", "辅助提示")],
                variable=self.var_action_mode,
                command=self._on_action_mode_changed,
                theme=t,
                height=30,
                radius=8,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.seg_action_mode.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # 4) 两个核心 ToggleSwitch
        self.sw_background = self._reg_widget(
            ToggleSwitch(
                top,
                text="后台无感（不抢鼠标）",
                description="已绑定窗口时后台截屏与落子，遮挡不断线",
                variable=self.var_background_mode,
                command=self._on_background_mode_changed,
                theme=t,
                active_tone="success",
                font=(FONT_FAMILY, 9),
                desc_font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.sw_background.pack(fill=tk.X, pady=(0, 7))

        self.sw_double_click = self._reg_widget(
            ToggleSwitch(
                top,
                text="双击确认落子",
                description="微信小程序专用，同一位置连点两次确认",
                variable=self.var_double_click,
                command=self._on_double_click_changed,
                theme=t,
                active_tone="success",
                font=(FONT_FAMILY, 9),
                desc_font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.sw_double_click.pack(fill=tk.X, pady=(0, 9))

        # 5) 三个素雅描边快捷按钮横向均分
        quick_row = tk.Frame(top, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(quick_row, "bg_panel")
        quick_row.pack(fill=tk.X)
        quick_row.columnconfigure(0, weight=1, uniform="quick")
        quick_row.columnconfigure(1, weight=1, uniform="quick")
        quick_row.columnconfigure(2, weight=1, uniform="quick")

        self.btn_calibrate = self._reg_widget(
            FlatButton(
                quick_row,
                text="标定棋盘",
                command=self._on_calibrate_board,
                theme=t,
                variant="secondary",
                height=31,
                radius=8,
                padx=8,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.btn_calibrate.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self.btn_scan = self._reg_widget(
            FlatButton(
                quick_row,
                text="扫描一次",
                command=self._on_scan_preview,
                theme=t,
                variant="secondary",
                height=31,
                radius=8,
                padx=8,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.btn_scan.grid(row=0, column=1, sticky="ew", padx=4)

        self.btn_open_test_board = self._reg_widget(
            FlatButton(
                quick_row,
                text="测试棋盘",
                command=self._on_open_test_board,
                theme=t,
                variant="secondary",
                height=31,
                radius=8,
                padx=8,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.btn_open_test_board.grid(row=0, column=2, sticky="ew", padx=(4, 0))

    # ------------------------------------------------------------------
    # 右侧下半部：4 分页（动态 | 复盘 | 引擎 | 视觉）
    # ------------------------------------------------------------------
    def _build_cockpit_tabs(self, parent: tk.Widget) -> None:
        t = self._theme

        self.seg_tab = self._reg_widget(
            SegmentedControl(
                parent,
                options=[
                    ("activity", "动态"),
                    ("review", "复盘"),
                    ("engine", "引擎"),
                    ("vision", "视觉"),
                ],
                variable=self.var_active_tab,
                command=self._on_tab_changed,
                theme=t,
                height=30,
                radius=8,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.seg_tab.pack(fill=tk.X)

        self._tab_container = tk.Frame(parent, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(self._tab_container, "bg_panel")
        self._tab_container.pack(fill=tk.BOTH, expand=True, pady=(8, 0))

        self._tab_frames: dict[str, tk.Frame] = {
            "activity": self._build_tab_activity(self._tab_container),
            "review": self._build_tab_review(self._tab_container),
            "engine": self._build_tab_engine(self._tab_container),
            "vision": self._build_tab_vision(self._tab_container),
        }
        self.set_tab("activity")

    def _build_tab_activity(self, parent: tk.Widget) -> tk.Frame:
        t = self._theme
        page = tk.Frame(parent, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(page, "bg_panel")

        # 当前引擎与最近一手评估摘要卡片（含胜率与深度）
        summary_card = tk.Frame(
            page,
            bg=t.bg_subtle,
            padx=12,
            pady=8,
            bd=0,
            highlightthickness=1,
            highlightbackground=t.border,
        )
        self._reg_frame(summary_card, "bg_subtle", "border")
        summary_card.pack(fill=tk.X, pady=(0, 8))

        sum_top = tk.Frame(summary_card, bg=t.bg_subtle, bd=0, highlightthickness=0)
        self._reg_frame(sum_top, "bg_subtle")
        sum_top.pack(fill=tk.X)

        self.lbl_recommend = tk.Label(
            sum_top,
            text="待命",
            bg=t.bg_subtle,
            fg=t.accent,
            font=(MONO_FONT, 9, "bold"),
            anchor="e",
        )
        self._reg_label(self.lbl_recommend, "bg_subtle", "accent")
        self.lbl_recommend.pack(side=tk.RIGHT, padx=(8, 0))

        self.lbl_engine_summary = tk.Label(
            sum_top,
            text="内置 AI · 4 层",
            bg=t.bg_subtle,
            fg=t.text_primary,
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        )
        self._reg_label(self.lbl_engine_summary, "bg_subtle", "text_primary")
        self.lbl_engine_summary.pack(side=tk.LEFT, fill=tk.X, expand=True)

        sum_sub = tk.Frame(summary_card, bg=t.bg_subtle, bd=0, highlightthickness=0)
        self._reg_frame(sum_sub, "bg_subtle")
        sum_sub.pack(fill=tk.X, pady=(3, 0))

        # 右侧胜率徽章优先 pack(side=RIGHT)，确保永不被左侧长评估串挤出
        self.lbl_winrate_badge = tk.Label(
            sum_sub,
            text="黑 50% · 均势",
            bg=t.bg_subtle,
            fg=t.text_secondary,
            font=(MONO_FONT, 8, "bold"),
            anchor="e",
        )
        self._reg_label(self.lbl_winrate_badge, "bg_subtle", "text_secondary")
        self.lbl_winrate_badge.pack(side=tk.RIGHT, padx=(8, 0))

        self.lbl_eval_detail = tk.Label(
            sum_sub,
            text="等待落子评估",
            bg=t.bg_subtle,
            fg=t.text_muted,
            font=(FONT_FAMILY, 8),
            anchor="w",
        )
        self._reg_label(self.lbl_eval_detail, "bg_subtle", "text_muted")
        self.lbl_eval_detail.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # 底部日志页脚先 pack(side=BOTTOM)，防止 Text 挤出「清空」按钮
        log_footer = tk.Frame(page, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(log_footer, "bg_panel")
        log_footer.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))

        lbl_log_note = tk.Label(
            log_footer,
            text="实时动态 · 自动写入 connector.log",
            bg=t.bg_panel,
            fg=t.text_muted,
            font=(FONT_FAMILY, 8),
        )
        self._reg_label(lbl_log_note, "bg_panel", "text_muted")
        lbl_log_note.pack(side=tk.LEFT)

        self.btn_clear_log = self._reg_widget(
            FlatButton(
                log_footer,
                text="清空",
                command=self._on_clear_log,
                theme=t,
                variant="ghost",
                height=24,
                radius=6,
                padx=8,
                font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.btn_clear_log.pack(side=tk.RIGHT)

        # 实时日志区（初始 height=4，自由填充剩余空间）
        log_box = tk.Frame(
            page,
            bg=t.bg_input,
            bd=0,
            highlightthickness=1,
            highlightbackground=t.border,
        )
        self._reg_frame(log_box, "bg_input", "border")
        log_box.pack(fill=tk.BOTH, expand=True)

        self.log_text = tk.Text(
            log_box,
            height=4,
            bg=t.bg_input,
            fg=t.text_primary,
            insertbackground=t.text_primary,
            font=(MONO_FONT, 8),
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            state=tk.DISABLED,
            wrap=tk.WORD,
            padx=9,
            pady=7,
            spacing1=1,
            spacing3=2,
        )
        log_scroll = ttk.Scrollbar(
            log_box,
            orient=tk.VERTICAL,
            command=self.log_text.yview,
            style="Salon.Vertical.TScrollbar",
        )
        self.log_text.configure(yscrollcommand=log_scroll.set)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 1), pady=2)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._configure_log_tags()

        return page

    def _build_tab_review(self, parent: tk.Widget) -> tk.Frame:
        t = self._theme
        page = tk.Frame(parent, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(page, "bg_panel")

        # 1) 胜率走势折线图（点击曲线任意点直接跳到该手复盘）
        self.winrate_chart = self._reg_widget(
            WinrateChart(
                page,
                theme=t,
                on_select_step=self._on_chart_select_step,
                width=340,
                height=104,
                bg_key="bg_panel",
            )
        )
        self.winrate_chart.pack(fill=tk.X, pady=(0, 7))

        # 2) 多平台配置预设卡片（ProfileManager 下拉 + 加载 / 另存预设）
        profile_card = tk.Frame(
            page,
            bg=t.bg_subtle,
            padx=10,
            pady=6,
            bd=0,
            highlightthickness=1,
            highlightbackground=t.border,
        )
        self._reg_frame(profile_card, "bg_subtle", "border")
        profile_card.pack(fill=tk.X, pady=(0, 7))

        prof_head = tk.Frame(profile_card, bg=t.bg_subtle, bd=0, highlightthickness=0)
        self._reg_frame(prof_head, "bg_subtle")
        prof_head.pack(fill=tk.X, pady=(0, 4))

        lbl_prof = tk.Label(
            prof_head,
            text="多平台预设",
            bg=t.bg_subtle,
            fg=t.text_primary,
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        )
        self._reg_label(lbl_prof, "bg_subtle", "text_primary")
        lbl_prof.pack(side=tk.LEFT)

        lbl_prof_sub = tk.Label(
            prof_head,
            text="点击曲线可即时跳步复盘",
            bg=t.bg_subtle,
            fg=t.text_muted,
            font=(FONT_FAMILY, 8),
            anchor="e",
        )
        self._reg_label(lbl_prof_sub, "bg_subtle", "text_muted")
        lbl_prof_sub.pack(side=tk.RIGHT)

        self.combo_profile = ttk.Combobox(
            profile_card,
            textvariable=self.var_profile_name,
            values=self.profile_manager.list_profiles(),
            state="readonly",
            style="Salon.TCombobox",
        )
        self.combo_profile.pack(fill=tk.X, pady=(0, 5))

        prof_btns = tk.Frame(profile_card, bg=t.bg_subtle, bd=0, highlightthickness=0)
        self._reg_frame(prof_btns, "bg_subtle")
        prof_btns.pack(fill=tk.X)
        prof_btns.columnconfigure(0, weight=1, uniform="prof")
        prof_btns.columnconfigure(1, weight=1, uniform="prof")

        self.btn_load_profile = self._reg_widget(
            FlatButton(
                prof_btns,
                text="加载",
                command=self._on_load_profile,
                theme=t,
                variant="secondary",
                height=26,
                radius=7,
                font=(FONT_FAMILY, 8),
                bg_key="bg_subtle",
            )
        )
        self.btn_load_profile.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self.btn_save_profile = self._reg_widget(
            FlatButton(
                prof_btns,
                text="另存预设",
                command=self._on_save_profile_as,
                theme=t,
                variant="secondary",
                height=26,
                radius=7,
                font=(FONT_FAMILY, 8),
                bg_key="bg_subtle",
            )
        )
        self.btn_save_profile.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # 3) 拟人节奏开关（随机自然停顿 + ±2px 落点微抖动）
        self.sw_humanize = self._reg_widget(
            ToggleSwitch(
                page,
                text="拟人节奏",
                description="落子前加入随机自然停顿与 ±2px 落点微抖动",
                variable=self.var_humanize_delay,
                command=self._on_humanize_changed,
                theme=t,
                active_tone="accent",
                font=(FONT_FAMILY, 9),
                desc_font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.sw_humanize.pack(fill=tk.X, pady=(0, 2))

        return page

    def _build_tab_engine(self, parent: tk.Widget) -> tk.Frame:
        t = self._theme
        page = tk.Frame(parent, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(page, "bg_panel")

        # 底部保存配置按钮优先锁定在底部，保证任何高度均完整可见
        self.btn_save_engine_cfg = self._reg_widget(
            FlatButton(
                page,
                text="保存引擎配置",
                command=self._on_save_config,
                theme=t,
                variant="secondary",
                height=30,
                radius=8,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.btn_save_engine_cfg.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))

        # 引擎类型切换
        self.seg_engine_type = self._reg_widget(
            SegmentedControl(
                page,
                options=[("builtin", "内置 AI"), ("gomocup", "外接引擎")],
                variable=self.var_engine_type,
                command=self._on_engine_type_changed,
                theme=t,
                height=30,
                radius=8,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.seg_engine_type.pack(fill=tk.X, pady=(0, 6))

        # 内置搜索深度滑块
        self.scale_depth = self._reg_widget(
            CleanSlider(
                page,
                label="内置搜索深度",
                from_=2,
                to=6,
                variable=self.var_builtin_depth,
                command=self._on_depth_slider_changed,
                resolution=1,
                unit=" 层",
                theme=t,
                bg_key="bg_panel",
            )
        )
        self.scale_depth.pack(fill=tk.X, pady=(0, 5))

        # 外接 .exe 路径标题行 + 一键安装状态
        exe_head = tk.Frame(page, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(exe_head, "bg_panel")
        exe_head.pack(fill=tk.X, pady=(0, 3))

        self.lbl_rapfi_status = tk.Label(
            exe_head,
            text="",
            bg=t.bg_panel,
            fg=t.text_muted,
            font=(FONT_FAMILY, 8),
            anchor="e",
        )
        self._reg_label(self.lbl_rapfi_status, "bg_panel", "text_muted")
        self.lbl_rapfi_status.pack(side=tk.RIGHT, padx=(6, 0))

        lbl_exe = tk.Label(
            exe_head,
            text="外接 Gomocup 引擎路径 (.exe)",
            bg=t.bg_panel,
            fg=t.text_secondary,
            font=(FONT_FAMILY, 8),
            anchor="w",
        )
        self._reg_label(lbl_exe, "bg_panel", "text_secondary")
        lbl_exe.pack(side=tk.LEFT, fill=tk.X, expand=True)

        exe_row = tk.Frame(page, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(exe_row, "bg_panel")
        exe_row.pack(fill=tk.X, pady=(0, 6))

        self.entry_gomocup = tk.Entry(
            exe_row,
            textvariable=self.var_gomocup_path,
            relief=tk.FLAT,
            bd=0,
            highlightthickness=1,
            font=(MONO_FONT, 8),
        )
        self._style_entry(self.entry_gomocup)
        self.entry_gomocup.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6), ipady=5)
        self.entry_gomocup.bind("<FocusOut>", lambda _e: self._on_engine_param_changed())
        self.entry_gomocup.bind("<Return>", lambda _e: self._on_engine_param_changed())

        self.btn_browse_exe = self._reg_widget(
            FlatButton(
                exe_row,
                text="浏览",
                command=self._on_browse_gomocup,
                theme=t,
                variant="secondary",
                height=28,
                radius=7,
                padx=12,
                font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.btn_browse_exe.pack(side=tk.RIGHT)

        # 一键下载/配置 Rapfi 冠军引擎按钮
        self.btn_install_rapfi = self._reg_widget(
            FlatButton(
                page,
                text="一键下载/配置 Rapfi",
                command=self._on_install_rapfi,
                theme=t,
                variant="secondary",
                height=28,
                radius=7,
                font=(FONT_FAMILY, 8, "bold"),
                bg_key="bg_panel",
            )
        )
        self.btn_install_rapfi.pack(fill=tk.X, pady=(0, 7))

        # 思考时间 (ms)
        think_row = tk.Frame(page, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(think_row, "bg_panel")
        think_row.pack(fill=tk.X, pady=(0, 6))

        lbl_think = tk.Label(
            think_row,
            text="单步思考时间 (ms)",
            bg=t.bg_panel,
            fg=t.text_secondary,
            font=(FONT_FAMILY, 9),
            anchor="w",
        )
        self._reg_label(lbl_think, "bg_panel", "text_secondary")
        lbl_think.pack(side=tk.LEFT)

        self.spin_think_time = tk.Spinbox(
            think_row,
            from_=100,
            to=30000,
            increment=100,
            width=8,
            textvariable=self.var_think_time,
            command=self._on_engine_param_changed,
            relief=tk.FLAT,
            bd=0,
            highlightthickness=1,
            font=(MONO_FONT, 9),
        )
        self._style_spinbox(self.spin_think_time)
        self.spin_think_time.pack(side=tk.RIGHT, ipady=2)
        self.spin_think_time.bind("<FocusOut>", lambda _e: self._on_engine_param_changed())
        self.spin_think_time.bind("<Return>", lambda _e: self._on_engine_param_changed())

        # 对局规则下拉 (0 / 1 / 4)
        rule_row = tk.Frame(page, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(rule_row, "bg_panel")
        rule_row.pack(fill=tk.X, pady=(0, 4))

        lbl_rule = tk.Label(
            rule_row,
            text="对局规则",
            width=9,
            anchor="w",
            bg=t.bg_panel,
            fg=t.text_secondary,
            font=(FONT_FAMILY, 9),
        )
        self._reg_label(lbl_rule, "bg_panel", "text_secondary")
        lbl_rule.pack(side=tk.LEFT)

        self.combo_rule = ttk.Combobox(
            rule_row,
            textvariable=self.var_rule_label,
            values=[label for _, label in RULE_OPTIONS],
            state="readonly",
            style="Salon.TCombobox",
        )
        self.combo_rule.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.combo_rule.bind("<<ComboboxSelected>>", lambda _e: self._on_engine_param_changed())

        return page

    def _build_tab_vision(self, parent: tk.Widget) -> tk.Frame:
        t = self._theme
        page = tk.Frame(parent, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(page, "bg_panel")

        # 视觉页内容较多，使用无边框内部滚动容器保证任意窗口尺寸零裁切
        self._vision_canvas = tk.Canvas(
            page,
            bg=t.bg_panel,
            bd=0,
            highlightthickness=0,
        )
        self._reg_frame(self._vision_canvas, "bg_panel")
        v_scroll = ttk.Scrollbar(
            page,
            orient=tk.VERTICAL,
            command=self._vision_canvas.yview,
            style="Salon.Vertical.TScrollbar",
        )
        self._vision_canvas.configure(yscrollcommand=v_scroll.set)
        v_scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(4, 0))
        self._vision_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        body = tk.Frame(self._vision_canvas, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(body, "bg_panel")
        win_id = self._vision_canvas.create_window((0, 0), window=body, anchor="nw")

        body.bind(
            "<Configure>",
            lambda _e: self._vision_canvas.configure(scrollregion=self._vision_canvas.bbox("all")),
        )
        self._vision_canvas.bind(
            "<Configure>",
            lambda e: self._vision_canvas.itemconfigure(win_id, width=e.width),
        )
        self._bind_vision_mousewheel(self._vision_canvas)
        self._bind_vision_mousewheel(body)

        # 1) 识别模式分段切换
        self.seg_vision_mode = self._reg_widget(
            SegmentedControl(
                body,
                options=[("smart", "智能圆环"), ("luma", "亮度阈值"), ("color", "吸管采样")],
                variable=self.var_vision_mode,
                command=self._on_vision_mode_changed,
                theme=t,
                height=31,
                radius=8,
                font=(FONT_FAMILY, 9),
                bg_key="bg_panel",
            )
        )
        self.seg_vision_mode.pack(fill=tk.X, pady=(0, 6))

        self.lbl_vision_hint = tk.Label(
            body,
            text="智能圆环：自动避开中心红点/高光，免疫结算弹窗",
            bg=t.bg_panel,
            fg=t.text_muted,
            font=(FONT_FAMILY, 8),
            anchor="w",
            justify=tk.LEFT,
            wraplength=332,
        )
        self.lbl_vision_hint.pack(fill=tk.X, pady=(0, 8))

        # 2) 亮度滑块（仅亮度阈值模式可用）+ 自动校准
        self.scale_black_luma = self._reg_widget(
            CleanSlider(
                body,
                label="黑子亮度上限",
                from_=15,
                to=160,
                variable=self.var_black_luma,
                command=self._on_luma_slider_changed,
                resolution=1,
                theme=t,
                bg_key="bg_panel",
            )
        )
        self.scale_black_luma.pack(fill=tk.X, pady=(0, 6))

        self.scale_white_luma = self._reg_widget(
            CleanSlider(
                body,
                label="白子亮度下限",
                from_=110,
                to=250,
                variable=self.var_white_luma,
                command=self._on_luma_slider_changed,
                resolution=1,
                theme=t,
                bg_key="bg_panel",
            )
        )
        self.scale_white_luma.pack(fill=tk.X, pady=(0, 6))

        self.btn_auto_cal = self._reg_widget(
            FlatButton(
                body,
                text="自动校准亮度阈值",
                command=self._on_auto_calibrate_thresholds,
                theme=t,
                variant="secondary",
                height=29,
                radius=7,
                font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.btn_auto_cal.pack(fill=tk.X, pady=(0, 9))

        # 3) 三色吸管采样（黑 / 白 / 空）
        picker_row = tk.Frame(body, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(picker_row, "bg_panel")
        picker_row.pack(fill=tk.X, pady=(0, 9))
        picker_row.columnconfigure(0, weight=1, uniform="pick")
        picker_row.columnconfigure(1, weight=1, uniform="pick")
        picker_row.columnconfigure(2, weight=1, uniform="pick")

        self.swatch_black, self.btn_pick_black = self._build_color_picker_item(
            picker_row, 0, "采样黑子", lambda: self._on_pick_color("black")
        )
        self.swatch_white, self.btn_pick_white = self._build_color_picker_item(
            picker_row, 1, "采样白子", lambda: self._on_pick_color("white")
        )
        self.swatch_empty, self.btn_pick_empty = self._build_color_picker_item(
            picker_row, 2, "采样空盘", lambda: self._on_pick_color("empty")
        )

        # 4) 防抖帧数 + 双击间隔（双列紧凑排列）
        params_row = tk.Frame(body, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(params_row, "bg_panel")
        params_row.pack(fill=tk.X, pady=(0, 9))

        left_p = tk.Frame(params_row, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(left_p, "bg_panel")
        left_p.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))

        lbl_stable = tk.Label(
            left_p,
            text="防抖帧数",
            bg=t.bg_panel,
            fg=t.text_secondary,
            font=(FONT_FAMILY, 8),
        )
        self._reg_label(lbl_stable, "bg_panel", "text_secondary")
        lbl_stable.pack(side=tk.LEFT)

        self.spin_stable = tk.Spinbox(
            left_p,
            from_=1,
            to=10,
            width=4,
            textvariable=self.var_stable_frames,
            command=self._sync_config_from_ui,
            relief=tk.FLAT,
            bd=0,
            highlightthickness=1,
            font=(MONO_FONT, 9),
        )
        self._style_spinbox(self.spin_stable)
        self.spin_stable.pack(side=tk.RIGHT, ipady=2)
        self.spin_stable.bind("<FocusOut>", lambda _e: self._sync_config_from_ui())

        right_p = tk.Frame(params_row, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(right_p, "bg_panel")
        right_p.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 0))

        lbl_dci = tk.Label(
            right_p,
            text="双击间隔(s)",
            bg=t.bg_panel,
            fg=t.text_secondary,
            font=(FONT_FAMILY, 8),
        )
        self._reg_label(lbl_dci, "bg_panel", "text_secondary")
        lbl_dci.pack(side=tk.LEFT)

        self.spin_double_click_interval = tk.Spinbox(
            right_p,
            from_=0.10,
            to=0.60,
            increment=0.05,
            format="%.2f",
            width=5,
            textvariable=self.var_double_click_interval,
            command=self._sync_config_from_ui,
            relief=tk.FLAT,
            bd=0,
            highlightthickness=1,
            font=(MONO_FONT, 9),
        )
        self._style_spinbox(self.spin_double_click_interval)
        self.spin_double_click_interval.pack(side=tk.RIGHT, ipady=2)
        self.spin_double_click_interval.bind("<FocusOut>", lambda _e: self._sync_config_from_ui())
        self.spin_double_click_interval.bind("<Return>", lambda _e: self._sync_config_from_ui())

        # 5) 前台移开鼠标 + 辅助模式屏幕悬浮提示圈
        self.chk_move_away = self._reg_widget(
            ToggleSwitch(
                body,
                text="前台落子后移开鼠标",
                description="避免指针遮挡刚落下的棋子",
                variable=self.var_move_away,
                command=self._sync_config_from_ui,
                theme=t,
                active_tone="ink",
                font=(FONT_FAMILY, 9),
                desc_font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.chk_move_away.pack(fill=tk.X, pady=(0, 8))

        self.sw_overlay_hint = self._reg_widget(
            ToggleSwitch(
                body,
                text="辅助模式屏幕悬浮提示圈",
                description="在目标棋盘上直接叠加鼠标穿透朱砂提示圈",
                variable=self.var_show_overlay_hint,
                command=self._on_overlay_hint_changed,
                theme=t,
                active_tone="accent",
                font=(FONT_FAMILY, 9),
                desc_font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.sw_overlay_hint.pack(fill=tk.X, pady=(0, 9))

        # 6) 区域标定与窗口绑定信息槽
        region_box = tk.Frame(
            body,
            bg=t.bg_subtle,
            padx=10,
            pady=7,
            bd=0,
            highlightthickness=1,
            highlightbackground=t.border,
        )
        self._reg_frame(region_box, "bg_subtle", "border")
        region_box.pack(fill=tk.X, pady=(0, 9))

        self.lbl_region = tk.Label(
            region_box,
            text="区域: 尚未标定",
            bg=t.bg_subtle,
            fg=t.text_secondary,
            font=(MONO_FONT, 8),
            anchor="w",
        )
        self.lbl_region.pack(fill=tk.X)

        self.lbl_window_bind = tk.Label(
            region_box,
            text="未绑定 · 固定屏幕坐标模式",
            bg=t.bg_subtle,
            fg=t.text_muted,
            font=(FONT_FAMILY, 8),
            anchor="w",
        )
        self.lbl_window_bind.pack(fill=tk.X, pady=(2, 0))

        # 7) 解除窗口绑定 + 保存配置
        foot_row = tk.Frame(body, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(foot_row, "bg_panel")
        foot_row.pack(fill=tk.X, pady=(0, 4))
        foot_row.columnconfigure(0, weight=1, uniform="vfoot")
        foot_row.columnconfigure(1, weight=1, uniform="vfoot")

        self.btn_unbind_window = self._reg_widget(
            FlatButton(
                foot_row,
                text="解除窗口绑定",
                command=self._on_unbind_window,
                theme=t,
                variant="secondary",
                height=30,
                radius=7,
                font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.btn_unbind_window.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self.btn_save_cfg = self._reg_widget(
            FlatButton(
                foot_row,
                text="保存配置",
                command=self._on_save_config,
                theme=t,
                variant="secondary",
                height=30,
                radius=7,
                font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        self.btn_save_cfg.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        return page

    def _build_color_picker_item(
        self,
        parent: tk.Widget,
        col: int,
        label: str,
        command: Any,
    ) -> tuple[tk.Label, FlatButton]:
        t = self._theme
        box = tk.Frame(parent, bg=t.bg_panel, bd=0, highlightthickness=0)
        self._reg_frame(box, "bg_panel")
        padx = (0, 3) if col == 0 else ((3, 0) if col == 2 else (3, 3))
        box.grid(row=0, column=col, sticky="ew", padx=padx)

        swatch = tk.Label(
            box,
            text="",
            width=2,
            bg="#333333",
            relief=tk.FLAT,
            bd=0,
            highlightthickness=1,
            highlightbackground=t.border_strong,
        )
        swatch.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 4), pady=2)

        btn = self._reg_widget(
            FlatButton(
                box,
                text=label,
                command=command,
                theme=t,
                variant="secondary",
                height=28,
                radius=7,
                padx=6,
                font=(FONT_FAMILY, 8),
                bg_key="bg_panel",
            )
        )
        btn.pack(side=tk.LEFT, fill=tk.X, expand=True)
        return swatch, btn

    def _bind_vision_mousewheel(self, widget: tk.Widget) -> None:
        def _on_wheel(event: tk.Event) -> None:
            if event.delta and self.var_active_tab.get() == "vision" and not self._mini_mode:
                try:
                    self._vision_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                except tk.TclError:
                    pass

        widget.bind("<Enter>", lambda _e: self._vision_canvas.bind_all("<MouseWheel>", _on_wheel))
        widget.bind("<Leave>", lambda _e: self._vision_canvas.unbind_all("<MouseWheel>"))

    # ------------------------------------------------------------------
    # 三套东方美学主题循环切换 + 持久化（宣纸浅色 → 青瓷宋韵 → 墨砚深色）
    # ------------------------------------------------------------------
    def toggle_theme(self) -> None:
        self.set_theme(next_theme_name(self._theme_name))

    def set_theme(self, theme_name: str) -> None:
        theme = get_theme(theme_name)
        self._theme = theme
        self._theme_name = theme.name
        self.config.ui_theme = theme.name

        self.root.configure(bg=theme.bg_root)
        self._configure_ttk_styles()

        for frame, bg_key, border_key in self._surface_frames:
            try:
                kw: dict[str, Any] = {"bg": getattr(theme, bg_key)}
                if border_key is not None:
                    kw["highlightbackground"] = getattr(theme, border_key)
                frame.configure(**kw)
            except tk.TclError:
                pass

        for div, color_key in self._dividers:
            try:
                div.configure(bg=getattr(theme, color_key))
            except tk.TclError:
                pass

        for lbl, bg_key, fg_key in self._themed_labels:
            try:
                lbl.configure(bg=getattr(theme, bg_key), fg=getattr(theme, fg_key))
            except tk.TclError:
                pass

        for widget in self._themed_widgets:
            try:
                widget.apply_theme(theme)
            except tk.TclError:
                pass

        # 原生输入与文本控件同步配色
        self._style_entry(self.entry_gomocup, enabled=(self.var_engine_type.get() == "gomocup"))
        self._style_spinbox(self.spin_think_time)
        self._style_spinbox(self.spin_stable)
        self._style_spinbox(self.spin_double_click_interval)

        for swatch in (self.swatch_black, self.swatch_white, self.swatch_empty):
            try:
                swatch.configure(highlightbackground=theme.border_strong)
            except tk.TclError:
                pass

        try:
            self.log_text.configure(
                bg=theme.bg_input,
                fg=theme.text_primary,
                insertbackground=theme.text_primary,
            )
            self._configure_log_tags()
        except tk.TclError:
            pass

        self.btn_theme.set_text(self._theme_button_label())

        # 刷新动态着色状态
        self._draw_stone_counter_icons()
        self.lbl_status.configure(
            bg=theme.bg_root,
            fg=theme.warning if self._occluded else theme.text_secondary,
        )
        self._refresh_region_label()
        self._update_vision_field_states()
        self._update_action_field_states()
        self._refresh_auto_side_label(self._resolved_ai_color)
        self._refresh_status_pills()
        self._refresh_replay_controls()
        self._update_run_button(self._is_running_ui)
        self._sync_mini_bar()
        self._sync_hint_overlay()

    def _configure_log_tags(self) -> None:
        t = self._theme
        self.log_text.tag_configure("ts", foreground=t.text_muted)
        self.log_text.tag_configure("info", foreground=t.text_primary)
        self.log_text.tag_configure("success", foreground=t.success)
        self.log_text.tag_configure("warning", foreground=t.warning)
        self.log_text.tag_configure("error", foreground=t.danger)

    # ------------------------------------------------------------------
    # 分页切换
    # ------------------------------------------------------------------
    def set_tab(self, tab_key: str) -> None:
        if tab_key not in self._tab_frames:
            return
        if self.var_active_tab.get() != tab_key:
            self.var_active_tab.set(tab_key)
        for key, frame in self._tab_frames.items():
            if key == tab_key:
                frame.pack(fill=tk.BOTH, expand=True)
            else:
                frame.pack_forget()

    def _on_tab_changed(self, tab_key: Optional[str] = None) -> None:
        target = tab_key if isinstance(tab_key, str) else self.var_active_tab.get()
        self.set_tab(target)

    # ------------------------------------------------------------------
    # 复盘、手数显示与棋谱导出（SGF / PNG）
    # ------------------------------------------------------------------
    def _get_total_moves(self) -> int:
        rec_len = len(self.controller.current_record.moves)
        if rec_len > 0:
            return rec_len
        return max(self._move_count, len(self._move_numbers), len(self._winrate_history))

    def _get_winrate_series(self) -> list[float]:
        rec = self.controller.current_record
        if len(rec.moves) > 0:
            return rec.winrate_series()
        if self._winrate_history:
            return list(self._winrate_history)
        return []

    def _get_replay_view_state(
        self,
        step: int,
    ) -> tuple[list[list[int]], dict[tuple[int, int], int], Optional[tuple[int, int]], float, str]:
        """构造指定复盘手数对应的盘面、手数映射、最近落点、胜率与评估文字。"""
        rec = self.controller.current_record
        n = self.config.vision.board_size
        if len(rec.moves) > 0:
            clamped = max(0, min(len(rec.moves), int(step)))
            board = rec.board_at_step(clamped)
            nums = rec.move_numbers_at_step(clamped)
            if clamped >= 1:
                entry = rec.moves[clamped - 1]
                last_pos = (entry.x, entry.y)
                wr = float(entry.black_winrate)
                ev = entry.eval_text or "均势"
            else:
                last_pos = None
                wr = 0.5
                ev = "开局"
            return board, nums, last_pos, wr, ev

        # 兼容无 GameRecord 的直接快照回放（按 move_numbers 过滤还原）
        total = self._get_total_moves()
        clamped = max(0, min(total, int(step)))
        board = [[EMPTY] * n for _ in range(n)]
        nums: dict[tuple[int, int], int] = {}
        last_pos: Optional[tuple[int, int]] = None
        for (x, y), num in self._move_numbers.items():
            if 1 <= num <= clamped and 0 <= y < len(self._current_board) and 0 <= x < len(self._current_board[y]):
                board[y][x] = self._current_board[y][x]
                nums[(x, y)] = num
                if num == clamped:
                    last_pos = (x, y)
        if clamped >= 1 and clamped <= len(self._winrate_history):
            wr = float(self._winrate_history[clamped - 1])
            ev = f"第 {clamped} 手"
        else:
            wr = 0.5
            ev = "开局" if clamped == 0 else (self._eval_text or "均势")
        return board, nums, last_pos, wr, ev

    def set_replay_step(self, step_index: Optional[int], allow_last: bool = False) -> None:
        """进入指定手数复盘态，或传入 ``None`` 回到实时对局。"""
        total = self._get_total_moves()
        if step_index is None or total <= 0:
            self._replay_step = None
        else:
            clamped = max(0, min(total, int(step_index)))
            if not allow_last and clamped >= total:
                self._replay_step = None
            else:
                self._replay_step = clamped

        self._refresh_replay_controls()
        self._sync_analytics_widgets()
        self._sync_board_canvas()
        self._sync_hint_overlay()

    def _on_replay_first(self) -> None:
        if self._get_total_moves() <= 0:
            return
        self.set_replay_step(0)

    def _on_replay_prev(self) -> None:
        total = self._get_total_moves()
        if total <= 0:
            return
        cur = total if self._replay_step is None else self._replay_step
        self.set_replay_step(max(0, cur - 1))

    def _on_replay_next(self) -> None:
        total = self._get_total_moves()
        if total <= 0 or self._replay_step is None:
            return
        nxt = self._replay_step + 1
        if nxt >= total:
            self.set_replay_step(None)
        else:
            self.set_replay_step(nxt)

    def _on_replay_live(self) -> None:
        self.set_replay_step(None)

    def _on_chart_select_step(self, step_index: int) -> None:
        if self._get_total_moves() <= 0:
            return
        self.set_replay_step(int(step_index), allow_last=True)

    def set_show_move_numbers(self, enabled: bool) -> None:
        val = bool(enabled)
        if bool(self.var_show_move_numbers.get()) != val:
            self.var_show_move_numbers.set(val)
        self.config.show_move_numbers = val
        self.board_canvas.set_show_move_numbers(val)

    def _on_show_move_numbers_changed(self, val: Any = None) -> None:
        enabled = bool(self.var_show_move_numbers.get() if val is None else val)
        self.config.show_move_numbers = enabled
        self.board_canvas.set_show_move_numbers(enabled)

    def _refresh_replay_controls(self) -> None:
        t = self._theme
        total = self._get_total_moves()
        if self._replay_step is not None and total > 0:
            cur = max(0, min(total, self._replay_step))
            self.lbl_replay_step.configure(
                text=f"第 {cur} / {total} 手",
                bg=t.bg_root,
                fg=t.accent,
            )
            self.btn_replay_first.set_enabled(cur > 0)
            self.btn_replay_prev.set_enabled(cur > 0)
            self.btn_replay_next.set_enabled(True)
            self.btn_replay_live.set_enabled(True)
        else:
            self.lbl_replay_step.configure(
                text=f"第 {total} / {total} 手",
                bg=t.bg_root,
                fg=t.text_secondary,
            )
            has_moves = total > 0
            self.btn_replay_first.set_enabled(has_moves)
            self.btn_replay_prev.set_enabled(has_moves)
            self.btn_replay_next.set_enabled(False)
            self.btn_replay_live.set_enabled(False)

    def _sync_analytics_widgets(self) -> None:
        series = self._get_winrate_series()
        if self._replay_step is not None and self._get_total_moves() > 0:
            _, _, _, wr, ev = self._get_replay_view_state(self._replay_step)
            self.winrate_bar.set_winrate(wr, ev)
            self.winrate_chart.set_series(series, current_step=self._replay_step)
        else:
            self.winrate_bar.set_winrate(self._black_winrate, self._eval_text)
            self.winrate_chart.set_series(series, current_step=None)

    def _get_exportable_record(self) -> GameRecord:
        """获取当前可导出棋谱；若控制器记录为空但盘面有子则即时构造快照棋谱。"""
        rec = self.controller.current_record
        if len(rec.moves) > 0:
            return rec

        ecfg = self.config.engine
        temp = GameRecord(
            board_size=self.config.vision.board_size,
            winner=self._winner,
            engine_name=_format_engine_display_name(
                ecfg.engine_type, ecfg.gomocup_path, ecfg.builtin_depth
            ),
            rule=ecfg.rule,
        )
        if self._move_numbers:
            ordered = sorted(self._move_numbers.items(), key=lambda kv: kv[1])
            for idx, ((x, y), _step) in enumerate(ordered):
                if 0 <= y < len(self._current_board) and 0 <= x < len(self._current_board[y]):
                    color = self._current_board[y][x]
                    if color in (BLACK, WHITE):
                        wr = (
                            self._winrate_history[idx]
                            if idx < len(self._winrate_history)
                            else self._black_winrate
                        )
                        temp.add_move(x=x, y=y, color=color, black_winrate=wr, eval_text=self._eval_text)
        else:
            for y, row in enumerate(self._current_board):
                for x, val in enumerate(row):
                    if val in (BLACK, WHITE):
                        temp.add_move(x=x, y=y, color=val, black_winrate=self._black_winrate)
        return temp

    def _on_export_sgf(self) -> None:
        rec = self._get_exportable_record()
        if len(rec.moves) == 0:
            self._append_log("导出 SGF 跳过：当前棋盘尚无落子记录。", "warning")
            messagebox.showinfo("提示", "当前棋盘尚无落子记录，无法导出 SGF。", parent=self.root)
            return

        default_dir = PROJECT_ROOT / "records"
        default_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="导出 SGF 棋谱",
            initialdir=str(default_dir),
            initialfile=f"yilian_{stamp}.sgf",
            defaultextension=".sgf",
            filetypes=[("SGF 五子棋棋谱 (*.sgf)", "*.sgf"), ("所有文件 (*.*)", "*.*")],
        )
        if not path:
            return
        try:
            out = rec.export_sgf(Path(path))
            self._append_log(f"已导出 SGF 棋谱 ({len(rec.moves)} 手) -> {out.name}", "success")
        except Exception as exc:
            self._append_log(f"导出 SGF 失败: {exc}", "error")
            messagebox.showerror("导出失败", str(exc), parent=self.root)

    def _on_export_png(self) -> None:
        rec = self._get_exportable_record()
        default_dir = PROJECT_ROOT / "records"
        default_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="导出高清棋图 (PNG)",
            initialdir=str(default_dir),
            initialfile=f"yilian_board_{stamp}.png",
            defaultextension=".png",
            filetypes=[("PNG 图片 (*.png)", "*.png"), ("所有文件 (*.*)", "*.*")],
        )
        if not path:
            return
        try:
            out = rec.export_board_png(
                Path(path),
                step_index=self._replay_step,
                theme=self._theme_name,
            )
            self._append_log(f"已导出高清棋图 -> {out.name}", "success")
        except Exception as exc:
            self._append_log(f"导出高清棋图失败: {exc}", "error")
            messagebox.showerror("导出失败", str(exc), parent=self.root)

    # ------------------------------------------------------------------
    # 多平台预设管理（ProfileManager）
    # ------------------------------------------------------------------
    def _refresh_profile_list(self, select: Optional[str] = None) -> None:
        names = self.profile_manager.list_profiles()
        self.combo_profile.configure(values=names)
        target = select if select is not None else self.var_profile_name.get().strip()
        if target and target in names:
            self.var_profile_name.set(target)
        elif names:
            self.var_profile_name.set(names[0])

    def _apply_config_to_ui(self, apply_theme: bool = False) -> None:
        """将当前 ``self.config`` 全部字段反向同步回 UI 控件与显示。"""
        vcfg = self.config.vision
        ecfg = self.config.engine
        acfg = self.config.action

        self.var_vision_mode.set(vcfg.mode if vcfg.mode in ("smart", "luma", "color") else "smart")
        self.var_black_luma.set(int(vcfg.black_luma_max))
        self.var_white_luma.set(int(vcfg.white_luma_min))
        self.var_black_luma_text.set(str(int(vcfg.black_luma_max)))
        self.var_white_luma_text.set(str(int(vcfg.white_luma_min)))
        self.var_stable_frames.set(max(1, int(vcfg.stable_frames)))

        self.var_engine_type.set(ecfg.engine_type if ecfg.engine_type in ("builtin", "gomocup") else "builtin")
        depth = max(2, min(6, int(ecfg.builtin_depth)))
        self.var_builtin_depth.set(depth)
        self.var_depth_text.set(f"{depth} 层")
        self.var_gomocup_path.set(ecfg.gomocup_path)
        self.var_think_time.set(max(100, int(ecfg.think_time_ms)))
        self.var_rule_label.set(self._rule_code_to_label(ecfg.rule))

        raw_color = int(getattr(acfg, "ai_color", BLACK))
        ai_col = raw_color if raw_color in (AUTO_COLOR, BLACK, WHITE) else BLACK
        self.var_ai_color.set(ai_col)
        self._resolved_ai_color = EMPTY if ai_col == AUTO_COLOR else ai_col
        self.var_action_mode.set(acfg.mode if acfg.mode in ("auto", "assist") else "auto")
        self.var_move_away.set(bool(getattr(acfg, "move_away_after_click", True)))
        self.var_double_click.set(bool(getattr(acfg, "double_click_confirm", True)))
        self.var_background_mode.set(bool(getattr(acfg, "background_mode", True)))
        self.var_double_click_interval.set(
            max(0.10, min(0.60, round(float(getattr(acfg, "double_click_interval", 0.20)), 2)))
        )
        self.var_humanize_delay.set(bool(getattr(acfg, "humanize_delay", False)))
        self.var_show_overlay_hint.set(bool(getattr(acfg, "show_overlay_hint", False)))

        show_nums = bool(getattr(self.config, "show_move_numbers", True))
        self.var_show_move_numbers.set(show_nums)
        self.board_canvas.set_show_move_numbers(show_nums)

        if apply_theme:
            target_theme = str(getattr(self.config, "ui_theme", self._theme_name) or self._theme_name)
            if target_theme != self._theme_name:
                self.set_theme(target_theme)

        self._refresh_region_label()
        self._refresh_color_swatches()
        self._update_engine_field_states()
        self._update_vision_field_states()
        self._update_action_field_states()
        self._refresh_engine_summary()
        self._refresh_status_pills()
        self._sync_hint_overlay()

    def _on_load_profile(self) -> None:
        name = self.var_profile_name.get().strip()
        if not name:
            return
        loaded = self.profile_manager.load_profile(name)
        if loaded is None:
            self._append_log(f"加载预设失败：未找到「{name}」。", "warning")
            return

        # 若目标预设未包含有效棋盘标定区域，则保留当前已标定的区域与窗口绑定
        prev_region = self.config.region
        prev_theme = self._theme_name
        is_builtin_default = self.profile_manager.is_builtin(name)

        self.config.vision = loaded.vision
        self.config.engine = loaded.engine
        self.config.action = loaded.action
        self.config.show_move_numbers = loaded.show_move_numbers
        self.config.active_profile = name
        if loaded.region.is_valid:
            self.config.region = loaded.region
        else:
            self.config.region = prev_region

        if is_builtin_default:
            self.config.ui_theme = prev_theme
        else:
            self.config.ui_theme = loaded.ui_theme

        self._apply_config_to_ui(apply_theme=not is_builtin_default)
        self._append_log(f"已加载平台预设「{name}」。", "success")

    def _on_save_profile_as(self) -> None:
        cur_name = self.var_profile_name.get().strip()
        name = simpledialog.askstring(
            "另存为预设",
            "请输入新预设名称（如：腾讯欢乐五子棋）：",
            initialvalue=cur_name,
            parent=self.root,
        )
        if name is None:
            return
        name = name.strip()
        if not name:
            return
        self._sync_config_from_ui()
        self.config.active_profile = name
        try:
            saved = self.profile_manager.save_profile(name, self.config)
            self._refresh_profile_list(select=saved.stem)
            self._append_log(f"已保存当前配置为预设「{saved.stem}」。", "success")
        except Exception as exc:
            self._append_log(f"保存预设失败: {exc}", "error")
            messagebox.showerror("保存预设失败", str(exc), parent=self.root)

    # ------------------------------------------------------------------
    # 屏幕悬浮提示圈同步（辅助模式专属）
    # ------------------------------------------------------------------
    def _sync_hint_overlay(self) -> None:
        overlay = self._hint_overlay
        if overlay is None:
            return
        should_show = (
            not self._closing
            and self._is_running_ui
            and self.var_action_mode.get() == "assist"
            and bool(self.var_show_overlay_hint.get())
            and self._replay_step is None
            and not self._occluded
            and self._winner == EMPTY
            and self._recommended_screen_pos is not None
        )
        if should_show and self._recommended_screen_pos is not None:
            sx, sy = self._recommended_screen_pos
            try:
                overlay.show_at(int(sx), int(sy), radius=20, color=self._theme.accent)
            except Exception:
                pass
        else:
            try:
                overlay.hide()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 配置同步与 UI 状态刷新
    # ------------------------------------------------------------------
    def _sync_config_from_ui(self, *_args: Any) -> None:
        vcfg = self.config.vision
        ecfg = self.config.engine
        acfg = self.config.action

        vcfg.mode = self.var_vision_mode.get()
        vcfg.black_luma_max = int(round(self.var_black_luma.get()))
        vcfg.white_luma_min = int(round(self.var_white_luma.get()))
        try:
            vcfg.stable_frames = max(1, min(10, int(self.var_stable_frames.get())))
        except (tk.TclError, ValueError):
            pass

        ecfg.engine_type = self.var_engine_type.get()
        ecfg.builtin_depth = max(2, min(6, int(round(self.var_builtin_depth.get()))))
        ecfg.gomocup_path = self.var_gomocup_path.get().strip()
        try:
            ecfg.think_time_ms = max(100, min(60000, int(self.var_think_time.get())))
        except (tk.TclError, ValueError):
            pass
        ecfg.rule = self._rule_label_to_code(self.var_rule_label.get())

        raw_color = int(self.var_ai_color.get())
        acfg.ai_color = raw_color if raw_color in (AUTO_COLOR, BLACK, WHITE) else BLACK
        acfg.mode = self.var_action_mode.get()
        acfg.move_away_after_click = bool(self.var_move_away.get())
        setattr(acfg, "background_mode", bool(self.var_background_mode.get()))
        setattr(acfg, "double_click_confirm", bool(self.var_double_click.get()))
        setattr(acfg, "humanize_delay", bool(self.var_humanize_delay.get()))
        setattr(acfg, "show_overlay_hint", bool(self.var_show_overlay_hint.get()))
        try:
            dc_interval = float(self.var_double_click_interval.get())
        except (tk.TclError, ValueError):
            dc_interval = float(getattr(acfg, "double_click_interval", 0.20))
        dc_interval = max(0.10, min(0.60, round(dc_interval, 2)))
        setattr(acfg, "double_click_interval", dc_interval)

        self.config.ui_theme = self._theme_name
        self.config.show_move_numbers = bool(self.var_show_move_numbers.get())
        self.config.active_profile = self.var_profile_name.get().strip()

    def _refresh_region_label(self) -> None:
        t = self._theme
        r = self.config.region
        if r.is_valid:
            w = r.x2 - r.x1
            h = r.y2 - r.y1
            self.lbl_region.configure(
                text=f"棋盘区域: ({r.x1}, {r.y1}) → ({r.x2}, {r.y2})  [{w}×{h}]",
                bg=t.bg_subtle,
                fg=t.text_primary,
            )
        else:
            self.lbl_region.configure(
                text="棋盘区域: 尚未标定（请点击「标定棋盘」）",
                bg=t.bg_subtle,
                fg=t.warning,
            )

        hwnd = int(getattr(r, "window_hwnd", 0) or 0)
        title = str(getattr(r, "window_title", "") or "").strip()
        if r.is_valid and hwnd > 0:
            short_title = title if len(title) <= 14 else title[:13] + "…"
            display_name = short_title or f"HWND {hwnd}"
            full_name = title if len(title) <= 22 else title[:21] + "…"
            full_display = full_name or f"HWND {hwnd}"
            self.pill_window_bind.set_state(f"已绑定 · {display_name}", tone="success")
            self.lbl_window_bind.configure(
                text=f"窗口跟随: 已绑定「{full_display}」",
                bg=t.bg_subtle,
                fg=t.success,
            )
            self.btn_unbind_window.set_enabled(True)
        else:
            self.pill_window_bind.set_state("未绑定窗口", tone="neutral")
            self.lbl_window_bind.configure(
                text="窗口跟随: 固定屏幕坐标模式",
                bg=t.bg_subtle,
                fg=t.text_muted,
            )
            self.btn_unbind_window.set_enabled(False)

    def _refresh_color_swatches(self) -> None:
        vcfg = self.config.vision
        self.swatch_black.configure(bg=_rgb_to_hex(vcfg.black_rgb))
        self.swatch_white.configure(bg=_rgb_to_hex(vcfg.white_rgb))
        self.swatch_empty.configure(bg=_rgb_to_hex(vcfg.empty_rgb))

    def _refresh_engine_summary(self) -> None:
        ecfg = self.config.engine
        engine_name = _format_engine_display_name(
            ecfg.engine_type,
            ecfg.gomocup_path,
            ecfg.builtin_depth,
        )
        b_pct = int(round(max(0.0, min(1.0, self._black_winrate)) * 100.0))
        eval_lbl = (self._eval_text or "均势").strip()
        self.lbl_winrate_badge.configure(text=f"黑 {b_pct}% · {eval_lbl}")

        m = self._recommended_move
        if m is not None:
            n = self.config.vision.board_size
            coord = f"{chr(65 + m.x)}{n - m.y}"
            ms_part = f" · {m.elapsed_ms}ms" if m.elapsed_ms else ""
            self.lbl_engine_summary.configure(text=f"{engine_name} · {coord}{ms_part}")
            self.lbl_recommend.configure(text=coord)
            detail = str(getattr(m, "info", "") or "").strip()
            depth = int(getattr(m, "depth", 0) or 0)
            formatted_detail = _format_eval_detail(detail, depth=depth)
            if formatted_detail:
                self.lbl_eval_detail.configure(text=formatted_detail)
            elif depth > 0:
                self.lbl_eval_detail.configure(text=f"搜索深度 {depth} 层{ms_part}")
            else:
                self.lbl_eval_detail.configure(text=f"推荐落点 {coord}{ms_part}")
        else:
            self.lbl_engine_summary.configure(text=engine_name)
            self.lbl_recommend.configure(text="待命")
            think_ms = int(getattr(ecfg, "think_time_ms", 1200))
            self.lbl_eval_detail.configure(text=f"思考上限 {think_ms}ms · 等待评估")

    def _refresh_status_pills(self) -> None:
        # 1) 执棋状态胶囊
        mode_val = int(self.var_ai_color.get())
        if mode_val == BLACK:
            self.pill_side.set_state("执黑先手", tone="neutral")
        elif mode_val == WHITE:
            self.pill_side.set_state("执白后手", tone="neutral")
        else:
            if self._resolved_ai_color == BLACK:
                self.pill_side.set_state("本局执黑", tone="success")
            elif self._resolved_ai_color == WHITE:
                self.pill_side.set_state("本局执白", tone="accent")
            else:
                self.pill_side.set_state("自动执棋", tone="neutral")

        # 2) 运行 / 胜负 / 遮挡状态胶囊（同步兼顾 lbl_run_dot 语义色点）
        if self._occluded:
            self.lbl_winner.set_state("遮挡暂停", tone="warning")
        elif self._winner == BLACK:
            self.lbl_winner.set_state("黑棋胜", tone="success")
        elif self._winner == WHITE:
            self.lbl_winner.set_state("白棋胜", tone="accent")
        elif self._is_running_ui:
            self.lbl_winner.set_state("连线中", tone="success")
        elif self._black_count + self._white_count > 0:
            self.lbl_winner.set_state("对局中", tone="neutral")
        else:
            self.lbl_winner.set_state("就绪", tone="neutral")

    def _update_vision_field_states(self) -> None:
        t = self._theme
        mode = self.var_vision_mode.get()
        is_luma = mode == "luma"
        self.scale_black_luma.set_enabled(is_luma)
        self.scale_white_luma.set_enabled(is_luma)
        if hasattr(self, "btn_auto_cal"):
            self.btn_auto_cal.set_enabled(is_luma)

        if mode == "smart":
            self.lbl_vision_hint.configure(
                text="智能圆环：自动避开中心红点/高光，免疫结算弹窗",
                bg=t.bg_panel,
                fg=t.text_secondary,
            )
        elif mode == "luma":
            self.lbl_vision_hint.configure(
                text="亮度阈值：可拖动下方滑块微调黑白子亮度边界",
                bg=t.bg_panel,
                fg=t.text_muted,
            )
        else:
            self.lbl_vision_hint.configure(
                text="吸管采样：依次点击下方三色按钮采样黑子、白子与空盘",
                bg=t.bg_panel,
                fg=t.text_muted,
            )

    def _update_action_field_states(self) -> None:
        dc_enabled = bool(self.var_double_click.get())
        self.spin_double_click_interval.configure(state=tk.NORMAL if dc_enabled else tk.DISABLED)
        bg_enabled = bool(self.var_background_mode.get())
        has_hwnd = int(getattr(self.config.region, "window_hwnd", 0) or 0) > 0
        if hasattr(self, "chk_move_away"):
            self.chk_move_away.set_enabled(not (bg_enabled and has_hwnd))
        self._refresh_auto_side_label(self._resolved_ai_color)

    def _refresh_auto_side_label(self, resolved_color: int = EMPTY) -> None:
        t = self._theme
        mode_val = int(self.var_ai_color.get())
        acfg = self.config.action
        has_badge = (
            int(getattr(acfg, "my_badge_x", 0) or 0) > 0
            or int(getattr(acfg, "my_badge_rel_x", 0) or 0) != 0
        )

        if mode_val == AUTO_COLOR:
            if not self._auto_side_bar.winfo_ismapped():
                self._auto_side_bar.pack(fill=tk.X, pady=(0, 6), before=self._mode_row)
            self.btn_pick_badge.set_enabled(True)
            self.btn_clear_badge.set_enabled(has_badge)
            badge_tag = " · 已定位棋标" if has_badge else " · 自动探测"
            if resolved_color == BLACK:
                self.lbl_auto_side.configure(
                    text=f"本局执黑{badge_tag}", bg=t.bg_subtle, fg=t.success
                )
            elif resolved_color == WHITE:
                self.lbl_auto_side.configure(
                    text=f"本局执白{badge_tag}", bg=t.bg_subtle, fg=t.accent
                )
            else:
                self.lbl_auto_side.configure(
                    text=f"等待开局{badge_tag}", bg=t.bg_subtle, fg=t.text_secondary
                )
        else:
            self._auto_side_bar.pack_forget()
            self.btn_pick_badge.set_enabled(False)
            self.btn_clear_badge.set_enabled(False)
            fixed_name = "执黑先手" if mode_val == BLACK else "执白后手"
            self.lbl_auto_side.configure(
                text=f"当前固定: {fixed_name}", bg=t.bg_subtle, fg=t.text_muted
            )

        self._refresh_status_pills()

    def _update_engine_field_states(self) -> None:
        is_gomocup = self.var_engine_type.get() == "gomocup"
        self.scale_depth.set_enabled(not is_gomocup)
        self.entry_gomocup.configure(state=tk.NORMAL if is_gomocup else tk.DISABLED)
        self._style_entry(self.entry_gomocup, enabled=is_gomocup)
        self.btn_browse_exe.set_enabled(is_gomocup)
        self._refresh_engine_summary()

    def _update_run_button(self, running: bool) -> None:
        self._is_running_ui = bool(running)
        if running:
            self.btn_toggle_run.set_text("停止连线   F9")
            self.btn_toggle_run.set_variant("danger")
        else:
            self.btn_toggle_run.set_text("开始连线   F9")
            self.btn_toggle_run.set_variant("primary")
        self._refresh_status_pills()
        self._sync_mini_bar()
        self._sync_hint_overlay()

    def _sync_board_canvas(self) -> None:
        total = self._get_total_moves()
        if self._replay_step is not None and total > 0:
            board, nums, last_pos, _, _ = self._get_replay_view_state(self._replay_step)
            self.board_canvas.update_board(
                board=board,
                recommended_move=None,
                last_played=last_pos,
                winner=EMPTY,
                annotated_rgb=self._annotated_rgb,
                occluded=False,
                move_numbers=nums,
                replay_step=self._replay_step,
                total_steps=total,
            )
            return

        rec = self.controller.current_record
        live_nums = (
            rec.move_numbers_at_step(len(rec.moves))
            if len(rec.moves) > 0 and not self._move_numbers
            else self._move_numbers
        )
        self.board_canvas.update_board(
            board=self._current_board,
            recommended_move=self._recommended_move,
            last_played=self._last_played,
            winner=self._winner,
            annotated_rgb=self._annotated_rgb,
            occluded=self._occluded,
            move_numbers=live_nums,
            replay_step=None,
            total_steps=total,
        )

    def _draw_board(self) -> None:
        self._sync_board_canvas()

    # ------------------------------------------------------------------
    # UI 事件回调
    # ------------------------------------------------------------------
    def _on_luma_slider_changed(self, _val: Any = None) -> None:
        b_val = int(round(self.var_black_luma.get()))
        w_val = int(round(self.var_white_luma.get()))
        self.var_black_luma_text.set(str(b_val))
        self.var_white_luma_text.set(str(w_val))
        self._sync_config_from_ui()

    def _on_depth_slider_changed(self, _val: Any = None) -> None:
        depth = max(2, min(6, int(round(self.var_builtin_depth.get()))))
        self.var_depth_text.set(f"{depth} 层")
        self._sync_config_from_ui()
        self._refresh_engine_summary()

    def _on_vision_mode_changed(self, _val: Any = None) -> None:
        self._sync_config_from_ui()
        self._update_vision_field_states()

    def _on_engine_type_changed(self, _val: Any = None) -> None:
        self._sync_config_from_ui()
        self._update_engine_field_states()

    def _on_engine_param_changed(self, *_args: Any) -> None:
        self._sync_config_from_ui()
        self._refresh_engine_summary()

    def _on_action_mode_changed(self, _val: Any = None) -> None:
        self._sync_config_from_ui()
        self._sync_hint_overlay()

    def _on_double_click_changed(self, _val: Any = None) -> None:
        self._sync_config_from_ui()
        self._update_action_field_states()

    def _on_background_mode_changed(self, _val: Any = None) -> None:
        self._sync_config_from_ui()
        self._update_action_field_states()
        if self.var_background_mode.get():
            self._append_log("已开启「后台无感模式」：已绑定窗口时后台截屏与落子，不抢鼠标。", "success")
        else:
            self._append_log("已关闭后台无感模式，切换为前台鼠标点击。", "info")

    def _on_humanize_changed(self, _val: Any = None) -> None:
        self._sync_config_from_ui()
        if self.var_humanize_delay.get():
            self._append_log("已开启「拟人节奏」：落子前自动加入随机自然停顿与 ±2px 落点微抖动。", "success")
        else:
            self._append_log("已关闭拟人节奏，恢复即时精准落子。", "info")

    def _on_overlay_hint_changed(self, _val: Any = None) -> None:
        self._sync_config_from_ui()
        self._sync_hint_overlay()
        if self.var_show_overlay_hint.get():
            self._append_log("已开启「辅助模式屏幕悬浮提示圈」：辅助模式下将在目标棋盘叠加鼠标穿透红圈。", "success")
        else:
            self._append_log("已关闭屏幕悬浮提示圈。", "info")

    def _on_ai_color_changed(self, _val: Any = None) -> None:
        self._sync_config_from_ui()
        val = int(self.var_ai_color.get())
        self._resolved_ai_color = EMPTY if val == AUTO_COLOR else val
        self._refresh_auto_side_label(self._resolved_ai_color)

    def _on_view_mode_changed(self, val: Any = None) -> None:
        mode = str(val if val is not None else self.var_view_mode.get())
        self.set_perspective_mode(mode == "perspective")

    def set_perspective_mode(self, enabled: bool) -> None:
        self._perspective_mode = bool(enabled)
        target = "perspective" if self._perspective_mode else "board"
        if self.var_view_mode.get() != target:
            self.var_view_mode.set(target)
        self.board_canvas.set_perspective_mode(self._perspective_mode)

    def _on_toggle_perspective(self) -> None:
        self.set_perspective_mode(not self._perspective_mode)

    def _on_pick_my_badge(self) -> None:
        prompt = "【定位我方棋标】请点击下方「自己头像旁」的黑/白小棋子图标中心"

        def _picked(x: int, y: int) -> None:
            acfg = self.config.action
            acfg.my_badge_x = x
            acfg.my_badge_y = y
            acfg.my_badge_rel_x = 0
            acfg.my_badge_rel_y = 0
            hwnd = int(getattr(self.config.region, "window_hwnd", 0) or 0)
            if hwnd > 0:
                get_rect = _load_optional_symbol("core.window_binder", "get_window_rect")
                if callable(get_rect):
                    try:
                        rect = get_rect(hwnd)
                        if rect is not None:
                            acfg.my_badge_rel_x = x - rect[0]
                            acfg.my_badge_rel_y = y - rect[1]
                    except Exception:
                        pass
            self.var_ai_color.set(AUTO_COLOR)
            self._sync_config_from_ui()
            try:
                self.config.save(self.config_path)
            except Exception:
                pass
            self._refresh_auto_side_label(self._resolved_ai_color)
            self._append_log(f"已定位我方棋标坐标 ({x}, {y})，开局将 0 延迟自动识别执黑/执白。", "success")

        PointPickerOverlay(self.root, prompt, _picked)

    def _on_clear_my_badge(self) -> None:
        acfg = self.config.action
        acfg.my_badge_x = 0
        acfg.my_badge_y = 0
        acfg.my_badge_rel_x = 0
        acfg.my_badge_rel_y = 0
        try:
            self.config.save(self.config_path)
        except Exception:
            pass
        self._refresh_auto_side_label(self._resolved_ai_color)
        self._append_log("已清除我方棋标坐标，自动识别将使用开局通用探测模式。", "info")

    def _clear_window_binding(self) -> None:
        r = self.config.region
        setattr(r, "window_hwnd", 0)
        setattr(r, "window_title", "")
        setattr(r, "rel_x1", 0)
        setattr(r, "rel_y1", 0)
        setattr(r, "rel_x2", 0)
        setattr(r, "rel_y2", 0)

    def _on_unbind_window(self) -> None:
        hwnd = int(getattr(self.config.region, "window_hwnd", 0) or 0)
        self._clear_window_binding()
        try:
            self.config.save(self.config_path)
        except Exception:
            pass
        self._refresh_region_label()
        self._update_action_field_states()
        if hwnd > 0:
            self._append_log("已解除窗口绑定，切换回固定屏幕坐标模式。", "info")

    def _on_calibrate_board(self) -> None:
        if self.controller.is_running:
            self.controller.stop()
            self._update_run_button(False)
        self._append_log("进入全屏标定模式：请依次点击棋盘左上角与右下角交叉点（ESC 取消）。", "info")

        def _done(x1: int, y1: int, x2: int, y2: int) -> None:
            r = self.config.region
            r.x1 = x1
            r.y1 = y1
            r.x2 = x2
            r.y2 = y2
            self._clear_window_binding()

            bound_msg = ""
            bind_fn = _load_optional_symbol("core.window_binder", "bind_window_for_region")
            if callable(bind_fn):
                try:
                    binding = bind_fn(x1, y1, x2, y2)
                    if binding is not None:
                        hwnd = int(getattr(binding, "hwnd", getattr(binding, "window_hwnd", 0)) or 0)
                        title = str(getattr(binding, "title", getattr(binding, "window_title", "")) or "")
                        if hwnd > 0:
                            setattr(r, "window_hwnd", hwnd)
                            setattr(r, "window_title", title)
                            setattr(r, "rel_x1", int(getattr(binding, "rel_x1", 0)))
                            setattr(r, "rel_y1", int(getattr(binding, "rel_y1", 0)))
                            setattr(r, "rel_x2", int(getattr(binding, "rel_x2", 0)))
                            setattr(r, "rel_y2", int(getattr(binding, "rel_y2", 0)))
                            display_title = title.strip() or f"HWND {hwnd}"
                            bound_msg = f" | 已绑定窗口「{display_title}」"
                except Exception as exc:
                    self._append_log(f"自动绑定窗口失败，回退固定屏幕坐标模式: {exc}", "warning")

            try:
                self.config.save(self.config_path)
            except Exception:
                pass
            self._refresh_region_label()
            self._update_action_field_states()
            self._append_log(f"棋盘标定成功: ({x1}, {y1}) → ({x2}, {y2}){bound_msg}", "success")
            self._on_scan_preview()

        BoardCalibrationOverlay(self.root, self.config.vision.board_size, _done)

    def _on_pick_color(self, target: str) -> None:
        prompts = {
            "black": "【吸管采样】请点击棋盘上一颗「黑子」中心",
            "white": "【吸管采样】请点击棋盘上一颗「白子」中心",
            "empty": "【吸管采样】请点击棋盘上一处「空交叉点」",
        }
        names = {"black": "黑子", "white": "白子", "empty": "空棋盘"}

        def _picked(rgb: list[int]) -> None:
            if target == "black":
                self.config.vision.black_rgb = rgb
            elif target == "white":
                self.config.vision.white_rgb = rgb
            else:
                self.config.vision.empty_rgb = rgb
            self._refresh_color_swatches()
            if self.var_vision_mode.get() != "color":
                self.var_vision_mode.set("color")
                self._on_vision_mode_changed()
            self._append_log(f"已采样{names[target]} RGB = {rgb}（已切换为吸管采样模式）", "success")

        ColorPickerOverlay(self.root, prompts[target], _picked)

    def _has_auto_calibrate(self) -> bool:
        return callable(_load_optional_symbol("core.auto_detect", "auto_calibrate_thresholds"))

    def _on_auto_calibrate_thresholds(self) -> None:
        self._sync_config_from_ui()
        auto_cal = _load_optional_symbol("core.auto_detect", "auto_calibrate_thresholds")
        if not callable(auto_cal):
            self._append_log("未检测到自动校准模块，请手动微调滑块或使用吸管采样。", "warning")
            return
        if not self.config.region.is_valid:
            messagebox.showwarning("提示", "请先标定棋盘区域，再执行自动校准阈值。", parent=self.root)
            return
        try:
            vcfg = self.config.vision
            region = self.config.region
            pad = max(12, vcfg.patch_radius + 6)
            width_span = region.x2 - region.x1
            height_span = region.y2 - region.y1
            rgb = grab_screen_rgb(
                left=region.x1 - pad,
                top=region.y1 - pad,
                width=width_span + 2 * pad,
                height=height_span + 2 * pad,
            )
            black_max, white_min = auto_cal(
                rgb,
                pad,
                width_span,
                height_span,
                board_size=vcfg.board_size,
                patch_radius=vcfg.patch_radius,
            )
            self.var_black_luma.set(int(black_max))
            self.var_white_luma.set(int(white_min))
            self.var_black_luma_text.set(str(int(black_max)))
            self.var_white_luma_text.set(str(int(white_min)))
            self.var_vision_mode.set("luma")
            self._on_vision_mode_changed()
            self._append_log(
                f"自动校准阈值完成：黑子上限={int(black_max)}，白子下限={int(white_min)}",
                "success",
            )
            self._on_scan_preview()
        except Exception as exc:
            self._append_log(f"自动校准阈值失败: {exc}", "error")

    def _on_scan_preview(self) -> None:
        self._sync_config_from_ui()
        if not self.config.region.is_valid:
            self._append_log("单次扫描失败：尚未标定棋盘区域。", "warning")
            return
        try:
            res = self.controller.scan_preview_once()
            res_annotated = getattr(res, "annotated_rgb", None)
            if res_annotated is not None:
                self._annotated_rgb = res_annotated
                if self._perspective_mode:
                    self._sync_board_canvas()
            if getattr(res, "occluded", False):
                reason = str(getattr(res, "occlusion_reason", "") or "检测到弹窗或界面遮挡")
                self._append_log(f"扫描检测到遮挡：{reason}", "warning")
            else:
                self._append_log(
                    f"单次扫描完成：黑子 {res.black_count}，白子 {res.white_count}。",
                    "info",
                )
        except Exception as exc:
            self._append_log(f"单次扫描异常: {exc}", "error")

    def _on_browse_gomocup(self) -> None:
        initial_dir = PROJECT_ROOT / "engines"
        if not initial_dir.exists():
            initial_dir = PROJECT_ROOT
        path = filedialog.askopenfilename(
            parent=self.root,
            title="选择 Gomocup 协议引擎 (.exe)",
            initialdir=str(initial_dir),
            filetypes=[("可执行程序 (*.exe)", "*.exe"), ("所有文件 (*.*)", "*.*")],
        )
        if path:
            self.var_gomocup_path.set(path)
            self.var_engine_type.set("gomocup")
            self._on_engine_type_changed()
            self._append_log(f"已选择外接引擎: {path}", "info")

    def _on_install_rapfi(self) -> None:
        """在后台守护线程一键检测/下载并自动配置 Rapfi 引擎。"""
        if self._rapfi_installing:
            return
        self._rapfi_installing = True
        self.btn_install_rapfi.set_enabled(False)
        self.btn_install_rapfi.set_text("正在检测/下载 Rapfi...")
        self.lbl_rapfi_status.configure(text="准备中...", fg=self._theme.accent)
        self._append_log("开始检测本地或下载最新 Rapfi 引擎...", "info")

        def _worker() -> None:
            try:
                exe_path = rapfi_installer.download_and_install_rapfi(
                    on_progress=lambda msg: self._ui_queue.put(("rapfi_progress", str(msg))),
                )
                self._ui_queue.put(("rapfi_done", str(exe_path)))
            except Exception as exc:
                self._ui_queue.put(("rapfi_error", str(exc)))

        threading.Thread(target=_worker, name="RapfiInstaller", daemon=True).start()

    def _handle_rapfi_progress(self, message: str) -> None:
        text = str(message or "").strip()
        if not text:
            return
        self.btn_install_rapfi.set_text(_truncate_display(text, max_units=26.0))
        self.lbl_rapfi_status.configure(
            text=_truncate_display(text, max_units=16.0),
            fg=self._theme.accent,
        )
        self.lbl_status.configure(text=text, fg=self._theme.text_secondary)

    def _handle_rapfi_done(self, exe_path_str: str) -> None:
        self._rapfi_installing = False
        self.btn_install_rapfi.set_text("一键下载/配置 Rapfi")
        self.btn_install_rapfi.set_enabled(True)
        self.lbl_rapfi_status.configure(text="Rapfi 已就绪", fg=self._theme.success)

        self.var_gomocup_path.set(exe_path_str)
        self.var_engine_type.set("gomocup")
        self._on_engine_type_changed()
        try:
            self.config.save(self.config_path)
        except Exception as exc:
            self._append_log(f"Rapfi 配置保存失败: {exc}", "warning")
        exe_name = Path(exe_path_str).name
        self.lbl_status.configure(
            text=f"Rapfi 引擎已就绪 ({exe_name})",
            fg=self._theme.text_secondary,
        )
        self._append_log(
            f"Rapfi 引擎已自动配置完成并切换为外接引擎：{exe_name}（配置已保存）。",
            "success",
        )

    def _handle_rapfi_error(self, error_msg: str) -> None:
        self._rapfi_installing = False
        self.btn_install_rapfi.set_text("一键下载/配置 Rapfi")
        self.btn_install_rapfi.set_enabled(True)
        self.lbl_rapfi_status.configure(text="安装失败", fg=self._theme.danger)
        self._append_log(f"一键下载/配置 Rapfi 失败: {error_msg}", "error")

    def _on_toggle_run(self) -> None:
        if self.controller.is_running:
            self.controller.stop()
            self._recommended_screen_pos = None
            self._update_run_button(False)
            return

        self._sync_config_from_ui()
        try:
            self.controller.start()
            self._update_run_button(True)
        except Exception as exc:
            self._update_run_button(False)
            self._append_log(f"启动连线失败: {exc}", "error")
            messagebox.showerror("无法启动连线", str(exc), parent=self.root)

    def _on_toggle_action_mode(self) -> None:
        new_mode = "assist" if self.var_action_mode.get() == "auto" else "auto"
        self.var_action_mode.set(new_mode)
        self._sync_config_from_ui()
        self._sync_hint_overlay()
        label = "自动落子" if new_mode == "auto" else "辅助提示"
        self._append_log(f"已切换运行模式为：{label}", "info")

    def _on_save_config(self) -> None:
        self._sync_config_from_ui()
        try:
            self.config.save(self.config_path)
            self._append_log(f"配置已保存到 {self.config_path.name}", "success")
        except Exception as exc:
            self._append_log(f"保存配置失败: {exc}", "error")

    def _on_open_test_board(self) -> None:
        cmd = get_test_board_launch_cmd()
        if not is_frozen():
            test_board_script = PROJECT_ROOT / "test_board.py"
            if not test_board_script.exists():
                self._append_log(f"未找到测试棋盘文件: {test_board_script}", "warning")
                messagebox.showwarning("未找到文件", f"未找到 {test_board_script}", parent=self.root)
                return
        try:
            subprocess.Popen(cmd, cwd=str(PROJECT_ROOT))
            self._append_log("已启动本地模拟测试棋盘。", "success")
        except Exception as exc:
            self._append_log(f"启动测试棋盘失败: {exc}", "error")

    def _on_clear_log(self) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    # ------------------------------------------------------------------
    # 热键绑定（窗口内快捷键 + 可选全局热键 core.hotkeys）
    # ------------------------------------------------------------------
    def _bind_local_shortcuts(self) -> None:
        self.root.bind("<F8>", lambda _e: self._dispatch_hotkey_action("scan"))
        self.root.bind("<F9>", lambda _e: self._dispatch_hotkey_action("toggle_run"))
        self.root.bind("<F10>", lambda _e: self._dispatch_hotkey_action("toggle_mode"))

    def _init_global_hotkeys(self) -> None:
        mgr_cls = _load_optional_symbol("core.hotkeys", "GlobalHotkeyManager")
        if mgr_cls is None:
            return
        try:
            mgr = mgr_cls()
            callbacks = {
                "<f8>": lambda: self._ui_queue.put(("hotkey", "scan")),
                "<f9>": lambda: self._ui_queue.put(("hotkey", "toggle_run")),
                "<f10>": lambda: self._ui_queue.put(("hotkey", "toggle_mode")),
            }
            started = mgr.start(callbacks)
            self._hotkey_manager = mgr
            if started is False:
                self._append_log("全局热键监听未启动，已回退为窗口内快捷键 (F8/F9/F10)。", "warning")
            else:
                self._append_log("全局热键已启用：F8 扫描 · F9 启停 · F10 切换模式。", "info")
        except Exception as exc:
            self._hotkey_manager = None
            self._append_log(f"全局热键初始化跳过（使用窗口内 F8/F9/F10）: {exc}", "warning")

    def _dispatch_hotkey_action(self, action: str) -> None:
        """带防抖的热键分发，避免全局热键与窗口快捷键重复触发。"""
        now = time.monotonic()
        last = self._last_hotkey_ts.get(action, 0.0)
        if now - last < 0.25:
            return
        self._last_hotkey_ts[action] = now

        if action == "scan":
            self._on_scan_preview()
        elif action == "toggle_run":
            self._on_toggle_run()
        elif action == "toggle_mode":
            self._on_toggle_action_mode()

    # ------------------------------------------------------------------
    # 后台线程回调 -> 线程安全 UI 队列处理
    # ------------------------------------------------------------------
    def _on_controller_snapshot(self, snapshot: ControllerSnapshot) -> None:
        self._ui_queue.put(("snapshot", snapshot))

    def _on_controller_log(self, message: str) -> None:
        self._ui_queue.put(("log", message))

    def _schedule_queue_poll(self) -> None:
        if self._closing:
            return
        try:
            self._drain_ui_queue()
            self._after_id = self.root.after(50, self._schedule_queue_poll)
        except tk.TclError:
            pass

    def _drain_ui_queue(self) -> None:
        while not self._closing:
            try:
                kind, payload = self._ui_queue.get_nowait()
            except queue.Empty:
                break

            if kind == "snapshot":
                self._apply_snapshot(payload)
            elif kind == "log":
                level = "info"
                text = str(payload)
                if "异常" in text or "失败" in text or "急停" in text:
                    level = "error"
                elif "警告" in text or "遮挡" in text:
                    level = "warning"
                elif "已启动" in text or "落子" in text or "自动识别本局" in text:
                    level = "success"
                self._append_log(text, level)
            elif kind == "hotkey":
                self._dispatch_hotkey_action(str(payload))
            elif kind == "rapfi_progress":
                self._handle_rapfi_progress(str(payload))
            elif kind == "rapfi_done":
                self._handle_rapfi_done(str(payload))
            elif kind == "rapfi_error":
                self._handle_rapfi_error(str(payload))

    def _apply_snapshot(self, snap: ControllerSnapshot) -> None:
        prev_total_stones = self._black_count + self._white_count
        prev_move_count = self._move_count

        self._current_board = [row[:] for row in snap.board]
        self._recommended_move = snap.recommended_move
        self._recommended_screen_pos = getattr(snap, "recommended_screen_pos", None)
        self._last_played = snap.last_played
        self._winner = snap.winner
        self._black_count = snap.black_count
        self._white_count = snap.white_count
        self._resolved_ai_color = int(getattr(snap, "resolved_ai_color", EMPTY) or EMPTY)

        # V3.0 胜率、评估标签与手数同步
        self._black_winrate = float(getattr(snap, "black_winrate", 0.5))
        self._eval_text = str(getattr(snap, "eval_text", "均势") or "均势")
        snap_hist = getattr(snap, "winrate_history", None)
        if snap_hist is not None:
            self._winrate_history = [float(v) for v in snap_hist]
        snap_nums = getattr(snap, "move_numbers", None)
        if snap_nums is not None:
            self._move_numbers = dict(snap_nums)
        snap_count = int(getattr(snap, "move_count", 0) or 0)
        self._move_count = max(snap_count, len(self._move_numbers), len(self._winrate_history))

        # 棋局有新落子（或新开一局）时自动退出复盘态回到实况
        new_total_stones = self._black_count + self._white_count
        if (
            self._replay_step is not None
            and (new_total_stones != prev_total_stones or self._move_count != prev_move_count)
        ):
            self._replay_step = None

        occluded = bool(getattr(snap, "occluded", False))
        self._occluded = occluded
        annotated = getattr(snap, "annotated_rgb", None)
        if annotated is not None:
            self._annotated_rgb = annotated

        if occluded:
            status_text = snap.status_text or "检测到弹窗或遮挡，暂停等待遮挡解除..."
        else:
            status_text = snap.status_text
        self._status_text = status_text

        self.lbl_status.configure(
            text=status_text,
            fg=self._theme.warning if occluded else self._theme.text_secondary,
        )
        self.lbl_black_cnt.configure(text=f"黑 {snap.black_count}")
        self.lbl_white_cnt.configure(text=f"白 {snap.white_count}")

        self._update_run_button(snap.running)
        self._refresh_auto_side_label(self._resolved_ai_color)
        self._refresh_engine_summary()
        self._refresh_status_pills()
        self._refresh_replay_controls()
        self._sync_analytics_widgets()
        self._sync_board_canvas()
        self._sync_mini_bar()
        self._sync_hint_overlay()

    def _append_log(self, message: str, level: str = "info") -> None:
        if self._closing:
            return
        ts = datetime.now().strftime("%H:%M:%S")
        try:
            log_file = PROJECT_ROOT / "connector.log"
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(f"[{ts}] [{level.upper()}] {message}\n")
        except Exception:
            pass
        try:
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, f"[{ts}] ", "ts")
            self.log_text.insert(tk.END, f"{message}\n", level)
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # 生命周期与安全关闭
    # ------------------------------------------------------------------
    def on_close(self) -> None:
        if self._closing:
            return
        self._closing = True

        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

        try:
            self._vision_canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass

        if self._hint_overlay is not None:
            try:
                self._hint_overlay.hide()
                self._hint_overlay.destroy()
            except Exception:
                pass
            self._hint_overlay = None

        try:
            self.controller.stop()
        except Exception:
            pass

        if self._hotkey_manager is not None:
            try:
                self._hotkey_manager.stop()
            except Exception:
                pass
            self._hotkey_manager = None

        try:
            self._sync_config_from_ui()
            self.config.save(self.config_path)
        except Exception:
            pass

        self._preview_photo = None
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        self.root.mainloop()

    def mainloop(self) -> None:
        self.run()

    def destroy(self) -> None:
        self.on_close()
