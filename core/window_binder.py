"""目标窗口句柄绑定与屏幕坐标动态跟随模块。

模仿专业象棋连线器的窗口绑定体验：
标定棋盘后自动识别其所属顶层窗口句柄并记录相对偏移，
后续拖动目标窗口时自动换算出最新屏幕坐标；窗口最小化/隐藏/关闭时优雅提示。

仅使用 Python 标准库 ctypes 调用 Windows user32 API，非 Windows 平台优雅降级。
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np


@dataclass
class WindowBinding:
    """已绑定目标窗口及棋盘在窗口内的相对偏移。"""

    hwnd: int
    title: str
    rel_x1: int
    rel_y1: int
    rel_x2: int
    rel_y2: int


# Windows 常量
GA_ROOT = 2

# 桌面 / 任务栏等无效系统壳窗口类名，禁止绑定
_IGNORED_WINDOW_CLASSES = frozenset(
    {
        "Progman",
        "WorkerW",
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "NotifyIconOverflowWindow",
        "Windows.UI.Core.CoreWindow",
        "Button",
    }
)


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def _is_windows() -> bool:
    return sys.platform == "win32"


def _get_user32():
    """获取配置好基础签名的 user32 动态库；非 Windows 平台返回 None。"""
    if not _is_windows():
        return None
    try:
        user32 = ctypes.windll.user32
        return user32
    except Exception:
        return None


def _get_window_text(user32, hwnd: int) -> str:
    try:
        length = int(user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd)))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(ctypes.c_void_p(hwnd), buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def _get_class_name(user32, hwnd: int) -> str:
    try:
        buf = ctypes.create_unicode_buffer(256)
        copied = int(user32.GetClassNameW(ctypes.c_void_p(hwnd), buf, 256))
        if copied <= 0:
            return ""
        return buf.value.strip()
    except Exception:
        return ""


def _get_window_pid(user32, hwnd: int) -> int:
    try:
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def get_window_rect(hwnd: int) -> Optional[tuple[int, int, int, int]]:
    """获取指定窗口句柄的屏幕矩形 (left, top, right, bottom)。"""
    if not hwnd or hwnd <= 0:
        return None
    user32 = _get_user32()
    if user32 is None:
        return None
    try:
        if not user32.IsWindow(ctypes.c_void_p(hwnd)):
            return None
        rect = _RECT()
        ok = user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect))
        if not ok:
            return None
        left, top, right, bottom = (
            int(rect.left),
            int(rect.top),
            int(rect.right),
            int(rect.bottom),
        )
        if right <= left or bottom <= top:
            return None
        return (left, top, right, bottom)
    except Exception:
        return None


def bind_window_for_region(
    x1: int, y1: int, x2: int, y2: int
) -> Optional[WindowBinding]:
    """根据标定区域的中心点自动查找并绑定所属顶层目标窗口。

    过滤掉本程序自身窗口以及桌面/任务栏等无效系统窗口。
    非 Windows 平台或无法绑定时返回 None。
    """
    if x2 <= x1 or y2 <= y1:
        return None
    user32 = _get_user32()
    if user32 is None:
        return None

    try:
        cx = int(round((x1 + x2) / 2.0))
        cy = int(round((y1 + y2) / 2.0))

        # 显式指定 WindowFromPoint 的参数类型为按值传递的 _POINT，确保 64 位 Windows ABI 正确
        win_from_point = user32.WindowFromPoint
        try:
            win_from_point.argtypes = [_POINT]
            win_from_point.restype = ctypes.c_void_p
        except AttributeError:
            pass

        child_hwnd = win_from_point(_POINT(cx, cy))
        if not child_hwnd:
            return None

        get_ancestor = user32.GetAncestor
        try:
            get_ancestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            get_ancestor.restype = ctypes.c_void_p
        except AttributeError:
            pass
        root_hwnd = get_ancestor(ctypes.c_void_p(child_hwnd), GA_ROOT) or child_hwnd
        root_hwnd_int = int(root_hwnd)
        if root_hwnd_int <= 0:
            return None

        # 过滤桌面 / Shell 根窗口
        desktop_hwnd = int(user32.GetDesktopWindow() or 0)
        shell_hwnd = int(user32.GetShellWindow() or 0)
        if root_hwnd_int in (desktop_hwnd, shell_hwnd):
            return None

        # 过滤本程序自身窗口（例如标定遮罩或主窗口）
        if _get_window_pid(user32, root_hwnd_int) == os.getpid():
            return None

        # 过滤系统壳/桌面类名
        cls_name = _get_class_name(user32, root_hwnd_int)
        if cls_name in _IGNORED_WINDOW_CLASSES:
            return None

        if not user32.IsWindow(ctypes.c_void_p(root_hwnd_int)):
            return None

        rect = get_window_rect(root_hwnd_int)
        if rect is None:
            return None

        left, top, right, bottom = rect
        # 最小化窗口坐标通常为 (-32000, -32000)
        if left <= -30000 and top <= -30000:
            return None

        title = _get_window_text(user32, root_hwnd_int)
        if not title and cls_name in ("", "#32769"):
            return None

        return WindowBinding(
            hwnd=root_hwnd_int,
            title=title or cls_name or f"Window#{root_hwnd_int}",
            rel_x1=int(x1 - left),
            rel_y1=int(y1 - top),
            rel_x2=int(x2 - left),
            rel_y2=int(y2 - top),
        )
    except Exception:
        return None


def resolve_bound_region(
    binding: WindowBinding,
) -> tuple[Optional[tuple[int, int, int, int]], str]:
    """将已绑定的窗口偏移换算为当前最新屏幕坐标。

    返回:
        ((nx1, ny1, nx2, ny2), "ok")
        或 (None, "minimized" | "hidden" | "closed" | "invalid")
    """
    if (
        binding is None
        or not isinstance(binding.hwnd, int)
        or binding.hwnd <= 0
        or binding.rel_x2 <= binding.rel_x1
        or binding.rel_y2 <= binding.rel_y1
    ):
        return None, "invalid"

    user32 = _get_user32()
    if user32 is None:
        return None, "invalid"

    try:
        hwnd_ptr = ctypes.c_void_p(binding.hwnd)
        if not user32.IsWindow(hwnd_ptr):
            return None, "closed"

        if user32.IsIconic(hwnd_ptr):
            return None, "minimized"

        if not user32.IsWindowVisible(hwnd_ptr):
            return None, "hidden"

        rect = get_window_rect(binding.hwnd)
        if rect is None:
            return None, "invalid"

        left, top, _right, _bottom = rect
        if left <= -30000 and top <= -30000:
            return None, "minimized"

        nx1 = int(left + binding.rel_x1)
        ny1 = int(top + binding.rel_y1)
        nx2 = int(left + binding.rel_x2)
        ny2 = int(top + binding.rel_y2)
        if nx2 <= nx1 or ny2 <= ny1:
            return None, "invalid"

        return (nx1, ny1, nx2, ny2), "ok"
    except Exception:
        return None, "invalid"


# ------------------------------------------------------------------
# 后台无感连线支持：按标题重连、后台截图 (PrintWindow) 与后台点击 (PostMessage)
# ------------------------------------------------------------------
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001
PW_RENDERFULLCONTENT = 2


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def find_window_by_title(title: str) -> Optional[int]:
    """按精确窗口标题查找可见顶层窗口句柄（用于重启小程序后自动重连）。"""
    target = (title or "").strip()
    if not target:
        return None
    user32 = _get_user32()
    if user32 is None:
        return None

    matched: list[int] = []
    my_pid = os.getpid()

    try:
        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
                return True
            if _get_window_pid(user32, int(hwnd)) == my_pid:
                return True
            if _get_window_text(user32, int(hwnd)) == target:
                matched.append(int(hwnd))
                return False
            return True

        user32.EnumWindows(_enum_cb, 0)
        return matched[0] if matched else None
    except Exception:
        return None


def find_input_target_hwnd(top_hwnd: int) -> int:
    """查找目标顶层窗口中真正接收鼠标事件的画布子窗口句柄。

    针对微信小游戏/Chromium/Electron 优先返回 Chrome_RenderWidgetHostHWND；
    无匹配子窗口时返回 top_hwnd 本身。
    """
    if not top_hwnd or top_hwnd <= 0:
        return 0
    user32 = _get_user32()
    if user32 is None:
        return top_hwnd

    children: list[tuple[int, str]] = []
    try:
        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum_child(hwnd: int, _lparam: int) -> bool:
            cls = _get_class_name(user32, int(hwnd))
            children.append((int(hwnd), cls))
            return True

        user32.EnumChildWindows(ctypes.c_void_p(top_hwnd), _enum_child, 0)
    except Exception:
        return top_hwnd

    for ch_hwnd, cls in children:
        if "RenderWidgetHost" in cls:
            return ch_hwnd
    for ch_hwnd, cls in children:
        if "WebView" in cls or "Render" in cls:
            return ch_hwnd
    return top_hwnd


def capture_window_rgb(top_hwnd: int) -> Optional[np.ndarray]:
    """通过 Win32 PrintWindow(PW_RENDERFULLCONTENT) 后台截取完整窗口 RGB 图像。

    只要目标窗口未被最小化，即使被其他窗口遮挡也能清晰抓到画面。
    """
    if not top_hwnd or top_hwnd <= 0:
        return None
    user32 = _get_user32()
    if user32 is None:
        return None

    try:
        gdi32 = ctypes.windll.gdi32
    except Exception:
        return None

    hwnd_ptr = ctypes.c_void_p(top_hwnd)
    if not user32.IsWindow(hwnd_ptr) or user32.IsIconic(hwnd_ptr):
        return None

    rect = get_window_rect(top_hwnd)
    if rect is None:
        return None
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    if w <= 0 or h <= 0:
        return None

    hdc_win = None
    hdc_mem = None
    hbmp = None
    old_obj = None
    try:
        hdc_win = user32.GetWindowDC(hwnd_ptr)
        if not hdc_win:
            return None
        hdc_mem = gdi32.CreateCompatibleDC(ctypes.c_void_p(hdc_win))
        if not hdc_mem:
            return None
        hbmp = gdi32.CreateCompatibleBitmap(ctypes.c_void_p(hdc_win), w, h)
        if not hbmp:
            return None
        old_obj = gdi32.SelectObject(ctypes.c_void_p(hdc_mem), ctypes.c_void_p(hbmp))

        ok = user32.PrintWindow(hwnd_ptr, ctypes.c_void_p(hdc_mem), PW_RENDERFULLCONTENT)
        if not ok:
            ok = user32.PrintWindow(hwnd_ptr, ctypes.c_void_p(hdc_mem), 0)
        if not ok:
            return None

        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h  # 自上而下
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        buf = ctypes.create_string_buffer(w * h * 4)
        lines = gdi32.GetDIBits(
            ctypes.c_void_p(hdc_mem),
            ctypes.c_void_p(hbmp),
            0,
            h,
            buf,
            ctypes.byref(bmi),
            0,
        )
        if lines <= 0:
            return None

        bgra = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 4))
        return cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB)
    except Exception:
        return None
    finally:
        try:
            if hdc_mem and old_obj:
                gdi32.SelectObject(ctypes.c_void_p(hdc_mem), ctypes.c_void_p(old_obj))
        except Exception:
            pass
        try:
            if hbmp:
                gdi32.DeleteObject(ctypes.c_void_p(hbmp))
        except Exception:
            pass
        try:
            if hdc_mem:
                gdi32.DeleteDC(ctypes.c_void_p(hdc_mem))
        except Exception:
            pass
        try:
            if hdc_win:
                user32.ReleaseDC(hwnd_ptr, ctypes.c_void_p(hdc_win))
        except Exception:
            pass


def post_background_click(
    top_hwnd: int,
    screen_x: int,
    screen_y: int,
    hold_sec: float = 0.055,
) -> bool:
    """向目标窗口后台发送虚拟鼠标左键点击，不移动物理鼠标、不抢输入焦点。"""
    if not top_hwnd or top_hwnd <= 0:
        return False
    user32 = _get_user32()
    if user32 is None:
        return False

    try:
        if not user32.IsWindow(ctypes.c_void_p(top_hwnd)):
            return False
        target_hwnd = find_input_target_hwnd(top_hwnd)
        if not target_hwnd:
            return False

        pt = _POINT(int(screen_x), int(screen_y))
        if not user32.ScreenToClient(ctypes.c_void_p(target_hwnd), ctypes.byref(pt)):
            return False

        lparam = ((int(pt.y) & 0xFFFF) << 16) | (int(pt.x) & 0xFFFF)
        tgt_ptr = ctypes.c_void_p(target_hwnd)

        user32.PostMessageW(tgt_ptr, WM_MOUSEMOVE, 0, lparam)
        time.sleep(0.02)
        user32.PostMessageW(tgt_ptr, WM_LBUTTONDOWN, MK_LBUTTON, lparam)
        if hold_sec > 0:
            time.sleep(hold_sec)
        user32.PostMessageW(tgt_ptr, WM_LBUTTONUP, 0, lparam)
        return True
    except Exception:
        return False
