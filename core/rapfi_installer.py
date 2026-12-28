"""Rapfi 顶级五子棋引擎一键检测、下载、解压与自动配置模块。

支持：
1. Windows CPU 指令集检测（优先 AVX2，兼容 SSE 回退）；
2. 递归扫描本地 `engines/` 目录定位已安装的 Rapfi 可执行文件与配套权重；
3. 免 GitHub API 限流的 Releases `expanded_assets` 最新安装包地址解析（含兜底版本）；
4. 流式下载（带实时百分比进度回调）、系统 `tar -xf` 无黑框解压（失败回退 `py7zr`）并自动清理临时压缩包。
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from .paths import get_app_dir

PF_AVX2_INSTRUCTIONS_AVAILABLE = 40

LATEST_RELEASE_URL = "https://github.com/dotb1ue/rapfi/releases/latest"
FALLBACK_ARCHIVE_URL = (
    "https://github.com/dotb1ue/rapfi/releases/download/250615/Rapfi-engine.7z"
)
_USER_AGENT = "YilianGomoku/3.0 (Windows NT 10.0; Win64; x64)"

_TAG_FROM_URL_RE = re.compile(r"/releases/tag/([^/?#]+)")
_ARCHIVE_HREF_RE = re.compile(
    r'href=["\']((?:https://github\.com)?/dotb1ue/rapfi/releases/download/[^"\']*Rapfi-engine\.7z)["\']',
    re.IGNORECASE,
)


def _has_avx2_windows() -> bool:
    """检测当前 Windows CPU 是否支持 AVX2 指令集。"""
    if os.name != "nt":
        return False
    try:
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return False
        return bool(windll.kernel32.IsProcessorFeaturePresent(PF_AVX2_INSTRUCTIONS_AVAILABLE))
    except Exception:
        return False


def detect_best_rapfi_candidates() -> list[str]:
    """根据当前 CPU 指令集返回按优先级排序的 Rapfi Windows 可执行文件候选列表。"""
    if _has_avx2_windows():
        return [
            "pbrain-rapfi-windows-avx2.exe",
            "pbrain-rapfi-windows-sse.exe",
        ]
    return ["pbrain-rapfi-windows-sse.exe"]


def _has_companion_files(directory: Path) -> bool:
    """校验引擎所在目录是否包含配套 `config.toml` 或 `.bin` / `.bin.lz4` 权重文件。"""
    try:
        for item in directory.iterdir():
            if not item.is_file():
                continue
            name_lower = item.name.lower()
            if name_lower == "config.toml":
                return True
            if name_lower.endswith(".bin") or name_lower.endswith(".bin.lz4"):
                return True
    except OSError:
        return False
    return False


def find_installed_rapfi(engines_dir: Optional[Path] = None) -> Optional[Path]:
    """在指定目录（默认 `get_app_dir() / "engines"`）下递归查找最佳已安装 Rapfi 引擎。

    仅认可同目录下存在 `config.toml` 或 `.bin`/`.bin.lz4` 权重文件的有效安装。
    """
    root = Path(engines_dir) if engines_dir is not None else (get_app_dir() / "engines")
    if not root.is_dir():
        return None

    candidates = [c.lower() for c in detect_best_rapfi_candidates()]
    priority_map = {name: idx for idx, name in enumerate(candidates)}

    matched: list[tuple[int, int, str, Path]] = []
    for path in root.rglob("*.exe"):
        if not path.is_file():
            continue
        name_lower = path.name.lower()
        if not name_lower.startswith("pbrain-rapfi-windows-"):
            continue
        if not _has_companion_files(path.parent):
            continue

        if name_lower in priority_map:
            prio = priority_map[name_lower]
        elif "avx2" in name_lower:
            prio = len(candidates)
        elif "sse" in name_lower:
            prio = len(candidates) + 1
        else:
            prio = len(candidates) + 2

        try:
            depth = len(path.relative_to(root).parts)
        except ValueError:
            depth = 99
        matched.append((prio, depth, name_lower, path))

    if not matched:
        return None

    matched.sort(key=lambda item: (item[0], item[1], item[2]))
    return matched[0][3].resolve()


def resolve_latest_rapfi_archive_url(timeout: int = 15) -> str:
    """解析 Rapfi 最新 Release 的 `Rapfi-engine.7z` 下载链接（绕开 GitHub API 匿名限流）。

    若网络受限或页面结构解析失败，兜底返回已验证可用的 `FALLBACK_ARCHIVE_URL`。
    """
    headers = {"User-Agent": _USER_AGENT}
    try:
        req_latest = urllib.request.Request(LATEST_RELEASE_URL, headers=headers)
        with urllib.request.urlopen(req_latest, timeout=timeout) as resp:
            final_url = str(resp.geturl() or "")

        m_tag = _TAG_FROM_URL_RE.search(final_url)
        if not m_tag:
            return FALLBACK_ARCHIVE_URL

        tag = m_tag.group(1)
        expanded_url = f"https://github.com/dotb1ue/rapfi/releases/expanded_assets/{tag}"
        req_assets = urllib.request.Request(expanded_url, headers=headers)
        with urllib.request.urlopen(req_assets, timeout=timeout) as resp:
            html = resp.read().decode("utf-8", errors="ignore")

        m_href = _ARCHIVE_HREF_RE.search(html)
        if not m_href:
            return FALLBACK_ARCHIVE_URL

        href = m_href.group(1)
        if href.startswith("/"):
            return f"https://github.com{href}"
        return href
    except Exception:
        return FALLBACK_ARCHIVE_URL


def _extract_7z_archive(archive_path: Path, dest_dir: Path) -> None:
    """解压 `.7z` 压缩包：优先使用系统 `tar -xf`（Windows 11 原生支持 7z），失败回退 `py7zr`。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    tar_error: Optional[str] = None

    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            ["tar", "-xf", str(archive_path), "-C", str(dest_dir)],
            capture_output=True,
            text=True,
            timeout=120,
            creationflags=creationflags,
            check=False,
        )
        if proc.returncode == 0:
            return
        stderr = (proc.stderr or proc.stdout or "").strip()
        tar_error = f"tar 返回码 {proc.returncode}" + (f"（{stderr[:160]}）" if stderr else "")
    except FileNotFoundError:
        tar_error = "系统未找到 tar 命令"
    except subprocess.TimeoutExpired:
        tar_error = "tar 解压超时"
    except Exception as exc:
        tar_error = f"tar 执行异常（{exc}）"

    try:
        import py7zr  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            f"解压 Rapfi 安装包失败：{tar_error}，且未安装回退依赖 py7zr。"
            "请确认系统支持 7z 解压或手动解压 Rapfi-engine.7z 到 engines/rapfi/ 目录。"
        ) from exc

    try:
        with py7zr.SevenZipFile(archive_path, mode="r") as zf:
            zf.extractall(path=dest_dir)
    except Exception as exc:
        raise RuntimeError(
            f"解压 Rapfi 安装包失败（tar: {tar_error}；py7zr: {exc}）。"
        ) from exc


def download_and_install_rapfi(
    on_progress: Optional[Callable[[str], None]] = None,
    engines_dir: Optional[Path] = None,
    force: bool = False,
) -> Path:
    """一键下载、解压并自动配置 Rapfi 顶级五子棋引擎，返回最佳 `.exe` 路径。

    Parameters
    ----------
    on_progress:
        可选进度文本回调函数（例如更新 GUI 状态栏与日志）。
    engines_dir:
        引擎根目录，默认为 `get_app_dir() / "engines"`。
    force:
        为 `True` 时忽略已有本地安装强制重新下载覆盖。
    """

    def _emit(message: str) -> None:
        if on_progress is not None:
            on_progress(message)

    base_engines_dir = Path(engines_dir) if engines_dir is not None else (get_app_dir() / "engines")

    if not force:
        existing = find_installed_rapfi(base_engines_dir)
        if existing is not None:
            _emit("已检测到本地 Rapfi 引擎，自动配置完成")
            return existing

    _emit("正在获取 Rapfi 最新版本下载地址...")
    archive_url = resolve_latest_rapfi_archive_url()

    rapfi_dir = base_engines_dir / "rapfi"
    rapfi_dir.mkdir(parents=True, exist_ok=True)
    archive_path = rapfi_dir / "Rapfi-engine.7z"
    part_path = rapfi_dir / "Rapfi-engine.7z.part"

    try:
        headers = {"User-Agent": _USER_AGENT}
        req = urllib.request.Request(archive_url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                content_len_raw = resp.headers.get("Content-Length") if resp.headers else None
                total_bytes = int(content_len_raw) if (content_len_raw and content_len_raw.isdigit()) else 0

                downloaded = 0
                last_pct = -1
                last_emit_ts = 0.0
                chunk_size = 64 * 1024

                if total_bytes > 0:
                    total_mb = total_bytes / (1024 * 1024)
                    _emit(f"正在下载 Rapfi 0% (0.0/{total_mb:.1f} MB)")
                else:
                    _emit("正在下载 Rapfi (0.0 MB)")

                with open(part_path, "wb") as fh:
                    while True:
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        fh.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()

                        if total_bytes > 0:
                            pct = min(100, int(downloaded * 100 / total_bytes))
                            if pct != last_pct and (pct == 100 or pct - last_pct >= 2 or now - last_emit_ts >= 0.25):
                                last_pct = pct
                                last_emit_ts = now
                                _emit(
                                    f"正在下载 Rapfi {pct}% "
                                    f"({downloaded / (1024 * 1024):.1f}/{total_bytes / (1024 * 1024):.1f} MB)"
                                )
                        elif now - last_emit_ts >= 0.25:
                            last_emit_ts = now
                            _emit(f"正在下载 Rapfi ({downloaded / (1024 * 1024):.1f} MB)")

            if downloaded <= 0:
                raise RuntimeError("下载到的 Rapfi 安装包为空，请稍后重试。")

            part_path.replace(archive_path)
        except RuntimeError:
            raise
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RuntimeError(
                f"下载 Rapfi 引擎失败：{exc}。请检查网络或代理设置后重试。"
            ) from exc

        _emit("下载完成，正在解压 Rapfi 引擎与权重文件...")
        _extract_7z_archive(archive_path, rapfi_dir)
    finally:
        for tmp in (part_path, archive_path):
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    installed = find_installed_rapfi(rapfi_dir) or find_installed_rapfi(base_engines_dir)
    if installed is None:
        raise RuntimeError(
            "解压完成但未在 engines/rapfi/ 中检测到有效的 pbrain-rapfi-windows-*.exe 与配套权重文件。"
        )

    _emit(f"Rapfi 引擎已就绪：{installed.name}")
    return installed


__all__ = [
    "FALLBACK_ARCHIVE_URL",
    "LATEST_RELEASE_URL",
    "PF_AVX2_INSTRUCTIONS_AVAILABLE",
    "detect_best_rapfi_candidates",
    "download_and_install_rapfi",
    "find_installed_rapfi",
    "resolve_latest_rapfi_archive_url",
]
