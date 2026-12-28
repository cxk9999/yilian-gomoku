"""全局热键管理模块：基于 pynput 在后台安全监听系统级快捷键。

默认常用热键示例：
- `<f8>` : 单次扫描预览
- `<f9>` : 开始 / 停止连线
- `<f10>`: 切换自动落子 / 辅助提示模式

所有注册、监听、回调与停止过程均进行异常安全捕获，即使在无权限、
缺少依赖或受限桌面环境下也不会导致主程序崩溃。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional

try:
    from pynput import keyboard as _pynput_keyboard
except Exception:  # pragma: no cover - 兼容未安装 pynput 或无显示后端环境
    _pynput_keyboard = None  # type: ignore


DEFAULT_HOTKEY_SCAN = "<f8>"
DEFAULT_HOTKEY_TOGGLE = "<f9>"
DEFAULT_HOTKEY_MODE = "<f10>"

_SPECIAL_KEY_NAMES = {
    *{f"f{i}" for i in range(1, 25)},
    "ctrl",
    "ctrl_l",
    "ctrl_r",
    "alt",
    "alt_l",
    "alt_r",
    "alt_gr",
    "shift",
    "shift_l",
    "shift_r",
    "cmd",
    "cmd_l",
    "cmd_r",
    "esc",
    "space",
    "enter",
    "tab",
    "backspace",
    "delete",
    "insert",
    "home",
    "end",
    "page_up",
    "page_down",
    "up",
    "down",
    "left",
    "right",
    "pause",
}


def normalize_hotkey(hotkey: str) -> str:
    """将热键字符串规范为 pynput GlobalHotKeys 可识别的格式。

    例如：
    - "F8" / "<F8>" / "<f8>" -> "<f8>"
    - "Ctrl+Shift+F9" -> "<ctrl>+<shift>+<f9>"
    """
    parts = [p.strip().lower() for p in hotkey.split("+") if p.strip()]
    normalized: list[str] = []
    for part in parts:
        if part.startswith("<") and part.endswith(">"):
            normalized.append(part)
        elif part in _SPECIAL_KEY_NAMES:
            normalized.append(f"<{part}>")
        else:
            normalized.append(part)
    return "+".join(normalized)


class GlobalHotkeyManager:
    """线程安全、异常隔离的全局热键后台监听器。"""

    def __init__(
        self,
        on_error: Optional[Callable[[str], None]] = None,
        debounce_sec: float = 0.2,
    ):
        """初始化全局热键管理器。

        Args:
            on_error: 可选的错误日志回调函数，接收错误描述字符串。
            debounce_sec: 同一热键触发防抖间隔（秒），防止按住按键重复触发。
        """
        self._on_error = on_error
        self._debounce_sec = max(0.0, float(debounce_sec))
        self._lock = threading.RLock()
        self._listener: Optional[Any] = None
        self._running = False
        self._callbacks: dict[str, Callable[[], None]] = {}
        self._last_trigger_ts: dict[str, float] = {}
        self._last_error: Optional[str] = None

    @property
    def is_running(self) -> bool:
        """当前后台热键监听是否正在运行。"""
        with self._lock:
            return self._running

    @property
    def last_error(self) -> Optional[str]:
        """最近一次启动或回调过程中捕获的错误信息（无错误时为 None）。"""
        with self._lock:
            return self._last_error

    @property
    def registered_hotkeys(self) -> list[str]:
        """返回当前已注册的热键列表。"""
        with self._lock:
            return list(self._callbacks.keys())

    def _report_error(self, message: str) -> None:
        with self._lock:
            self._last_error = message
        if self._on_error is not None:
            try:
                self._on_error(message)
            except Exception:
                pass

    def _wrap_callback(
        self,
        hotkey: str,
        callback: Callable[[], None],
    ) -> Callable[[], None]:
        """包装回调：增加防抖并安全捕获所有异常，避免监听线程崩溃。"""

        def _safe_runner() -> None:
            now = time.monotonic()
            with self._lock:
                last_ts = self._last_trigger_ts.get(hotkey, 0.0)
                if self._debounce_sec > 0.0 and (now - last_ts) < self._debounce_sec:
                    return
                self._last_trigger_ts[hotkey] = now
            try:
                callback()
            except Exception as exc:
                self._report_error(f"全局热键 {hotkey} 回调执行异常: {exc}")

        return _safe_runner

    def start(self, callbacks: dict[str, Callable[[], None]]) -> bool:
        """启动后台全局热键监听。

        若先前已在监听，会先安全停止旧监听器后再重新注册。

        Args:
            callbacks: 热键到无参回调的映射，例如：
                {
                    "<f8>": on_scan,
                    "<f9>": on_toggle_run,
                    "<f10>": on_toggle_mode,
                }

        Returns:
            启动成功返回 True；环境不支持、参数无效或权限受限时安全返回 False。
        """
        with self._lock:
            self.stop()
            self._last_error = None

            if _pynput_keyboard is None:
                self._report_error("未检测到可用的 pynput.keyboard，已跳过全局热键监听")
                return False

            if not callbacks or not isinstance(callbacks, dict):
                self._report_error("未提供有效的热键回调映射")
                return False

            wrapped_map: dict[str, Callable[[], None]] = {}
            for raw_key, fn in callbacks.items():
                if not isinstance(raw_key, str) or not raw_key.strip() or not callable(fn):
                    continue
                norm_key = normalize_hotkey(raw_key)
                if norm_key:
                    wrapped_map[norm_key] = self._wrap_callback(norm_key, fn)

            if not wrapped_map:
                self._report_error("没有可注册的有效热键回调函数")
                return False

            try:
                listener = _pynput_keyboard.GlobalHotKeys(wrapped_map)
                listener.daemon = True
                listener.start()
                self._listener = listener
                self._callbacks = wrapped_map
                self._running = True
                return True
            except Exception as exc:
                self._listener = None
                self._callbacks = {}
                self._running = False
                self._report_error(f"启动全局热键监听失败: {exc}")
                return False

    def stop(self) -> None:
        """安全停止后台全局热键监听（幂等，可重复调用）。"""
        listener_to_join: Optional[Any] = None
        with self._lock:
            listener = self._listener
            self._listener = None
            self._callbacks = {}
            self._last_trigger_ts.clear()
            self._running = False

            if listener is not None:
                try:
                    listener.stop()
                    listener_to_join = listener
                except Exception as exc:
                    self._report_error(f"停止全局热键监听时发生异常: {exc}")

        if listener_to_join is not None:
            try:
                if (
                    isinstance(listener_to_join, threading.Thread)
                    and listener_to_join is not threading.current_thread()
                    and listener_to_join.is_alive()
                ):
                    listener_to_join.join(timeout=0.5)
            except Exception:
                pass

    def __enter__(self) -> "GlobalHotkeyManager":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()
