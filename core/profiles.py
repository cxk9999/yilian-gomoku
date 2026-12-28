"""多平台配置预设管理模块（支持内置推荐模板、自定义保存/加载/删除与安全文件名清洗）。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional

from .config import ActionConfig, AppConfig, EngineConfig, VisionConfig
from .paths import get_app_dir

PROJECT_ROOT = get_app_dir()
DEFAULT_PROFILES_DIR = PROJECT_ROOT / "profiles"

_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def _build_wechat_template() -> AppConfig:
    """内置模板：微信小程序·欢乐五子棋（后台无感 + 双击确认 + 自动识色）。"""
    return AppConfig(
        vision=VisionConfig(
            board_size=15,
            mode="smart",
            stable_frames=2,
            poll_interval=0.25,
        ),
        engine=EngineConfig(
            engine_type="builtin",
            think_time_ms=1200,
            builtin_depth=4,
            rule=0,
        ),
        action=ActionConfig(
            mode="auto",
            ai_color=0,
            click_delay=0.12,
            post_click_wait=0.55,
            move_away_after_click=True,
            double_click_confirm=True,
            double_click_interval=0.20,
            background_mode=True,
            auto_color_wait=1.2,
            humanize_delay=False,
            show_overlay_hint=False,
        ),
        ui_theme="paper",
        show_move_numbers=True,
        active_profile="微信小程序·欢乐五子棋",
    )


def _build_local_board_template() -> AppConfig:
    """内置模板：本地测试棋盘（单击落子 + 快捷响应）。"""
    return AppConfig(
        vision=VisionConfig(
            board_size=15,
            mode="smart",
            stable_frames=2,
            poll_interval=0.20,
        ),
        engine=EngineConfig(
            engine_type="builtin",
            think_time_ms=1000,
            builtin_depth=4,
            rule=0,
        ),
        action=ActionConfig(
            mode="auto",
            ai_color=1,
            click_delay=0.08,
            post_click_wait=0.35,
            move_away_after_click=True,
            double_click_confirm=False,
            double_click_interval=0.15,
            background_mode=False,
            auto_color_wait=1.0,
            humanize_delay=False,
            show_overlay_hint=False,
        ),
        ui_theme="paper",
        show_move_numbers=True,
        active_profile="本地测试棋盘",
    )


BUILTIN_PROFILE_BUILDERS: dict[str, Callable[[], AppConfig]] = {
    "微信小程序·欢乐五子棋": _build_wechat_template,
    "本地测试棋盘": _build_local_board_template,
}


def sanitize_profile_name(name: str) -> str:
    """清洗预设名称为安全单层文件名（严格防止路径穿越与 Windows 保留名冲突）。"""
    if not isinstance(name, str):
        return ""
    cleaned = name.strip()
    if not cleaned:
        return ""

    # 剥离任何路径分隔符与目录穿越序列
    cleaned = cleaned.replace("\x00", "")
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("_", cleaned)
    while ".." in cleaned:
        cleaned = cleaned.replace("..", "_")
    cleaned = cleaned.strip(" ._")
    if not cleaned:
        return ""

    if len(cleaned) > 80:
        cleaned = cleaned[:80].rstrip(" ._")
    if not cleaned:
        return ""

    if cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


class ProfileManager:
    """多平台配置预设管理器。"""

    def __init__(self, profiles_dir: Optional[Path] = None):
        self.profiles_dir = Path(profiles_dir) if profiles_dir is not None else DEFAULT_PROFILES_DIR

    def _resolve_profile_path(self, name: str) -> Optional[Path]:
        safe = sanitize_profile_name(name)
        if not safe:
            return None
        base = self.profiles_dir.resolve()
        candidate = (base / f"{safe}.json").resolve()
        # 二次防线：确保解析后的目标文件严格位于 profiles_dir 之内
        if candidate.parent != base:
            return None
        return candidate

    def is_builtin(self, name: str) -> bool:
        """判断名称是否为内置推荐模板。"""
        return name.strip() in BUILTIN_PROFILE_BUILDERS

    def list_profiles(self) -> list[str]:
        """列出全部可用预设名称（内置推荐模板优先，其后按名称排序列出自定义预设）。"""
        names: list[str] = list(BUILTIN_PROFILE_BUILDERS.keys())
        seen = set(names)
        if self.profiles_dir.is_dir():
            custom = sorted(p.stem for p in self.profiles_dir.glob("*.json") if p.is_file())
            for stem in custom:
                if stem not in seen:
                    names.append(stem)
                    seen.add(stem)
        return names

    def save_profile(self, name: str, cfg: AppConfig) -> Path:
        """将配置保存为指定名称的预设文件并返回保存路径。"""
        target = self._resolve_profile_path(name)
        if target is None:
            raise ValueError(f"无效的预设名称: {name!r}")
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        cfg.save(target)
        return target

    def load_profile(self, name: str) -> Optional[AppConfig]:
        """加载指定名称的预设配置（用户已保存的同名文件优先于内置默认模板）。"""
        if not isinstance(name, str) or not name.strip():
            return None

        target = self._resolve_profile_path(name)
        if target is not None and target.is_file():
            return AppConfig.load(target)

        raw_name = name.strip()
        builder = BUILTIN_PROFILE_BUILDERS.get(raw_name)
        if builder is not None:
            return builder()

        return None

    def delete_profile(self, name: str) -> bool:
        """删除自定义预设文件；若不存在或名称无效返回 ``False``。"""
        target = self._resolve_profile_path(name)
        if target is None or not target.is_file():
            return False
        target.unlink()
        return True


__all__ = [
    "BUILTIN_PROFILE_BUILDERS",
    "DEFAULT_PROFILES_DIR",
    "ProfileManager",
    "sanitize_profile_name",
]
