"""应用运行时路径解析模块（统一兼容源码态与 PyInstaller 单文件 .exe 态）。

规则说明：
- 持久化用户数据（`config.json`、`connector.log`、`engines/`、`records/`、`profiles/`）
  一律读写在 `get_app_dir()`（打包为 `.exe` 后为 `.exe` 同级目录，避免写入临时解压目录丢失数据）。
- 只读内嵌静态资源（如 `assets/yilian.ico`）从 `get_bundle_dir()` 读取（打包态为 `_MEIPASS`）。
- 外部子进程启动测试棋盘统一使用 `get_test_board_launch_cmd()`，避免 `.exe` 态误启动主窗口。
"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """返回当前是否处于 PyInstaller 等打包后的可执行文件运行环境。"""
    return bool(getattr(sys, "frozen", False))


def get_app_dir() -> Path:
    """返回持久化数据根目录：打包态为 `.exe` 所在目录，源码态为项目根目录。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_bundle_dir() -> Path:
    """返回内嵌静态资源根目录：打包态为 `_MEIPASS` 解压目录，源码态为项目根目录。"""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return get_app_dir()
    return Path(__file__).resolve().parent.parent


def get_asset_path(*parts: str) -> Path:
    """解析 `assets/` 下的静态资源路径，优先内嵌资源目录，其次回退到应用目录。"""
    bundle_candidate = get_bundle_dir().joinpath("assets", *parts)
    if bundle_candidate.exists():
        return bundle_candidate
    return get_app_dir().joinpath("assets", *parts)


def get_test_board_launch_cmd(*extra_args: str) -> list[str]:
    """返回启动本地模拟测试棋盘的子进程命令行参数列表。

    - 打包态：`[sys.executable, "--test-board", *extra_args]`
    - 源码态：`[sys.executable, str(get_app_dir() / "test_board.py"), *extra_args]`
    """
    if is_frozen():
        cmd = [sys.executable, "--test-board"]
    else:
        cmd = [sys.executable, str(get_app_dir() / "test_board.py")]
    if extra_args:
        cmd.extend(extra_args)
    return cmd
