"""弈连 · 五子棋连线引擎主程序入口（兼容源码态与 Windows 单文件 .exe）。"""

from __future__ import annotations

import argparse
import ctypes
import io
import sys
import traceback
from pathlib import Path
from typing import Any, Optional

# 源码态下确保项目根目录位于 sys.path 最前方，兼容任意工作目录启动
PROJECT_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
if not getattr(sys, "frozen", False) and str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.paths import get_app_dir, get_asset_path

APP_VERSION = "3.0.0"


def _enable_dpi_awareness() -> None:
    """启用 Windows DPI 感知，避免高分屏缩放导致坐标偏移。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _set_app_user_model_id() -> None:
    """设置 Windows AppUserModelID，让任务栏稳定显示自定义应用图标。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "Yilian.GomokuConnector.V3"
        )
    except Exception:
        pass


def _apply_window_icon(root: Any) -> None:
    """若存在 assets/yilian.ico，为 Tkinter 窗口设置应用图标。"""
    icon_path = get_asset_path("yilian.ico")
    if not icon_path.is_file():
        return
    try:
        root.iconbitmap(default=str(icon_path))
    except Exception:
        try:
            root.iconbitmap(str(icon_path))
        except Exception:
            pass


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="YilianGomoku",
        description="弈连 · 五子棋连线引擎 V3.0（Windows 桌面版）",
    )
    parser.add_argument(
        "--test-board",
        action="store_true",
        help="启动内置五子棋模拟测试棋盘（等价于运行 test_board.py）",
    )
    parser.add_argument(
        "--skin",
        choices=("wood", "green", "dark"),
        default="wood",
        help="测试棋盘皮肤主题（需配合 --test-board 使用）：wood / green / dark",
    )
    parser.add_argument(
        "--opponent",
        choices=("off", "white", "black"),
        default="off",
        help="测试棋盘内置陪练模式（需配合 --test-board 使用）：off / white / black",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"弈连 · 五子棋连线引擎 v{APP_VERSION}",
    )
    return parser


def _parse_args_safely(argv: Optional[list[str]] = None) -> argparse.Namespace:
    """在无控制台（--windowed）模式下也安全解析 --help / --version。"""
    parser = _build_arg_parser()
    if sys.stdout is not None and sys.stderr is not None:
        return parser.parse_args(argv)

    # 无控制台双击触发信息参数时，重定向输出到内存缓冲区并用弹窗展示
    buf_out = io.StringIO()
    buf_err = io.StringIO()
    orig_out, orig_err = sys.stdout, sys.stderr
    try:
        if sys.stdout is None:
            sys.stdout = buf_out  # type: ignore[assignment]
        if sys.stderr is None:
            sys.stderr = buf_err  # type: ignore[assignment]
        return parser.parse_args(argv)
    except SystemExit as exc:
        msg = (buf_out.getvalue() or buf_err.getvalue()).strip()
        if msg:
            _show_info_dialog("弈连 · 命令行说明", msg, is_error=bool(exc.code))
        raise
    finally:
        sys.stdout = orig_out
        sys.stderr = orig_err


def _show_info_dialog(title: str, message: str, *, is_error: bool = False) -> None:
    try:
        import tkinter as tk
        from tkinter import messagebox

        parent = getattr(tk, "_default_root", None)
        created_root = None
        try:
            if parent is None or not parent.winfo_exists():
                created_root = tk.Tk()
                created_root.withdraw()
                parent = created_root
        except Exception:
            created_root = tk.Tk()
            created_root.withdraw()
            parent = created_root

        try:
            if is_error:
                messagebox.showerror(title, message, parent=parent)
            else:
                messagebox.showinfo(title, message, parent=parent)
        finally:
            if created_root is not None:
                created_root.destroy()
    except Exception:
        stream = sys.stderr if is_error else sys.stdout
        if stream is not None:
            print(message, file=stream)


def _show_fatal_error(exc: BaseException) -> None:
    """捕获未处理异常，记录到应用同级日志并弹出友好错误框。"""
    tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    log_hint = ""
    try:
        log_path = get_app_dir() / "connector.log"
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n[FATAL] {type(exc).__name__}: {exc}\n{tb_text}\n")
        log_hint = f"\n\n详细日志已写入：{log_path.name}"
    except Exception:
        pass

    summary = (
        f"程序启动或运行过程中发生未预期错误：\n\n"
        f"{type(exc).__name__}: {exc}{log_hint}"
    )
    _show_info_dialog("弈连 · 运行异常", summary, is_error=True)


def main(argv: Optional[list[str]] = None) -> None:
    _enable_dpi_awareness()
    _set_app_user_model_id()

    args = _parse_args_safely(argv)

    try:
        if args.test_board:
            import test_board

            forwarded = ["--skin", args.skin, "--opponent", args.opponent]
            test_board.main(forwarded)
            return

        from ui.app import GomokuConnectorApp

        app = GomokuConnectorApp()
        _apply_window_icon(app.root)
        app.run()
    except SystemExit:
        raise
    except Exception as exc:
        _show_fatal_error(exc)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
