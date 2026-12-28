"""配置管理模块：负责读写 config.json 及维护默认参数。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Optional, TypeVar

from .paths import get_app_dir

DEFAULT_CONFIG_PATH = get_app_dir() / "config.json"
VALID_UI_THEMES = ("paper", "celadon", "ink")

_T = TypeVar("_T")


def _construct_dataclass(dc_cls: type[_T], data: Any) -> _T:
    """过滤未知字段并补齐默认值，安全构造 dataclass（向后/向前兼容 config.json）。"""
    if not isinstance(data, dict):
        return dc_cls()
    known_fields = {f.name for f in fields(dc_cls)}
    filtered = {k: v for k, v in data.items() if k in known_fields}
    return dc_cls(**filtered)


@dataclass
class BoardRegion:
    """棋盘左上角与右下角交叉点的屏幕像素坐标及可选窗口绑定信息。"""
    x1: int = 0
    y1: int = 0
    x2: int = 0
    y2: int = 0
    window_hwnd: int = 0
    window_title: str = ""
    rel_x1: int = 0
    rel_y1: int = 0
    rel_x2: int = 0
    rel_y2: int = 0

    @property
    def is_valid(self) -> bool:
        return self.x2 - self.x1 >= 100 and self.y2 - self.y1 >= 100


@dataclass
class VisionConfig:
    """棋盘视觉识别参数。"""
    board_size: int = 15
    mode: str = "smart"  # "smart"（智能圆环推荐）| "luma"（亮度阈值）| "color"（RGB采样距离）
    black_luma_max: int = 85
    white_luma_min: int = 185
    # RGB 采样参考色（仅 color 模式启用，可通过吸管校准自动采集）
    black_rgb: list[int] = field(default_factory=lambda: [30, 30, 30])
    white_rgb: list[int] = field(default_factory=lambda: [235, 235, 235])
    empty_rgb: list[int] = field(default_factory=lambda: [210, 175, 115])
    color_margin: float = 1.15  # 棋子颜色必须比空位更接近多少倍才判定
    patch_radius: int = 4       # 采样半径（像素），取中心区域均值
    stable_frames: int = 2      # 连续 N 帧识别一致才确认盘面变化（防抖）
    poll_interval: float = 0.25 # 轮询间隔（秒）


@dataclass
class EngineConfig:
    """AI 引擎配置。"""
    engine_type: str = "builtin"  # "builtin"（内置AI）或 "gomocup"（外接Rapfi/Yixin）
    gomocup_path: str = ""
    think_time_ms: int = 1200
    builtin_depth: int = 4
    rule: int = 0  # 0=无禁手自由规则, 1=标准五子棋, 4=Renju禁手


@dataclass
class ActionConfig:
    """落子与连线操作配置。"""
    mode: str = "auto"         # "auto"（自动点击）或 "assist"（仅提示不点击）
    ai_color: int = 1          # 0=自动识别先手/后手, 1=执黑先手, 2=执白后手
    click_delay: float = 0.12  # 落子前轻微延迟（更自然，防动画冲突）
    post_click_wait: float = 0.55
    move_away_after_click: bool = True  # 点击后移开鼠标避免遮挡棋子
    double_click_confirm: bool = True   # 微信小程序专用：双击同一个交叉点确认落子
    double_click_interval: float = 0.20 # 两次点击之间的间隔秒数
    background_mode: bool = True        # 后台无感模式：PrintWindow 后台截屏 + PostMessage 不抢鼠标
    auto_color_wait: float = 1.2        # 自动识别模式无棋标时，空盘观察对手先手的秒数
    my_badge_x: int = 0                 # 可选：我方头像旁黑白棋子图标屏幕 X（0=未设置）
    my_badge_y: int = 0                 # 可选：我方头像旁黑白棋子图标屏幕 Y（0=未设置）
    my_badge_rel_x: int = 0             # 绑定窗口时我方棋标相对窗口左上角 X 偏移
    my_badge_rel_y: int = 0             # 绑定窗口时我方棋标相对窗口左上角 Y 偏移
    humanize_delay: bool = False        # 拟人化落子节奏：落子前增加随机自然停顿与微抖动
    humanize_min_sec: float = 0.35      # 拟人化停顿最小时长（秒）
    humanize_max_sec: float = 1.15      # 拟人化停顿最大时长（秒）
    humanize_jitter_px: int = 2         # 拟人化点击像素微抖动半径
    show_overlay_hint: bool = False     # 辅助模式下在目标棋盘上显示鼠标穿透悬浮提示圈


@dataclass
class AppConfig:
    region: BoardRegion = field(default_factory=BoardRegion)
    vision: VisionConfig = field(default_factory=VisionConfig)
    engine: EngineConfig = field(default_factory=EngineConfig)
    action: ActionConfig = field(default_factory=ActionConfig)
    ui_theme: str = "paper"             # 界面主题："paper" | "celadon" | "ink"
    show_move_numbers: bool = True      # 是否在棋盘棋子上显示手数编号
    active_profile: str = ""            # 当前激活的平台预设名称

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save(self, path: Optional[Path] = None) -> None:
        target = Path(path) if path is not None else DEFAULT_CONFIG_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def from_dict(cls, raw: Any) -> "AppConfig":
        """从字典安全构造 AppConfig，向后兼容旧版 config.json 并校验顶层标量字段。"""
        if not isinstance(raw, dict):
            return cls()

        raw_theme = raw.get("ui_theme", "paper")
        if isinstance(raw_theme, str) and raw_theme.strip().lower() in VALID_UI_THEMES:
            ui_theme = raw_theme.strip().lower()
        else:
            ui_theme = "paper"

        raw_show_nums = raw.get("show_move_numbers", True)
        show_move_numbers = raw_show_nums if isinstance(raw_show_nums, bool) else True

        raw_profile = raw.get("active_profile", "")
        active_profile = raw_profile if isinstance(raw_profile, str) else ""

        return cls(
            region=_construct_dataclass(BoardRegion, raw.get("region", {})),
            vision=_construct_dataclass(VisionConfig, raw.get("vision", {})),
            engine=_construct_dataclass(EngineConfig, raw.get("engine", {})),
            action=_construct_dataclass(ActionConfig, raw.get("action", {})),
            ui_theme=ui_theme,
            show_move_numbers=show_move_numbers,
            active_profile=active_profile,
        )

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "AppConfig":
        target = Path(path) if path is not None else DEFAULT_CONFIG_PATH
        if not target.exists():
            return cls()
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            return cls.from_dict(raw)
        except Exception:
            return cls()
