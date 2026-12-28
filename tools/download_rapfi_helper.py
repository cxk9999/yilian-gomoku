"""外接顶级五子棋引擎（Rapfi）本地检查与配置助手 CLI。

功能：
1. 扫描项目 `engines/` 目录，检查是否已放置 Gomocup 引擎 (.exe) 及配套权重文件。
2. 检测本机操作系统、CPU 架构与指令集（x64 / AVX2 / AVX-512），给出推荐构建版本建议。
3. 通过标准库 `urllib.request` 查询 GitHub 最新 Releases 列表，提供明确下载与放置指引；
   若网络受限或无法访问 GitHub，优雅回退并给出手动下载链接与离线配置步骤。
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENGINES_DIR = PROJECT_ROOT / "engines"

# Rapfi 官方主仓库与历史/常见查询路径
PRIMARY_GITHUB_REPO = "dhbloo/rapfi"
FALLBACK_GITHUB_REPOS = ("dotb1ue/rapfi",)
RAPFI_RELEASES_URL = "https://github.com/dhbloo/rapfi/releases"
RAPFI_NETWORKS_URL = "https://github.com/dhbloo/rapfi-networks"
YIXIN_INFO_URL = "https://github.com/accreator/Yixin-Board"

# Windows IsProcessorFeaturePresent 常量
_PF_XMMI64_INSTRUCTIONS_AVAILABLE = 10  # SSE2
_PF_AVX_INSTRUCTIONS_AVAILABLE = 39     # AVX
_PF_AVX2_INSTRUCTIONS_AVAILABLE = 40    # AVX2
_PF_AVX512F_INSTRUCTIONS_AVAILABLE = 41 # AVX-512F

_WEIGHT_EXTENSIONS = {".bin", ".lz4", ".onnx", ".nnue", ".dat"}
_CONFIG_FILENAMES = {"config.toml", "config.ini"}


def _configure_utf8_stdout() -> None:
    """在 Windows 控制台下尽量切换到 UTF-8 输出，避免中文乱码。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def detect_cpu_info() -> dict[str, Any]:
    """检测本机 CPU 架构与常用向量指令集（纯标准库实现）。"""
    machine = (platform.machine() or "").strip()
    machine_lower = machine.lower()
    is_64bit = sys.maxsize > 2**32
    is_arm = "arm" in machine_lower or "aarch64" in machine_lower
    is_x64 = is_64bit and not is_arm

    avx: Optional[bool] = None
    avx2: Optional[bool] = None
    avx512: Optional[bool] = None
    sse2: Optional[bool] = None

    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            is_present = kernel32.IsProcessorFeaturePresent
            is_present.argtypes = [ctypes.c_uint32]
            is_present.restype = ctypes.c_int

            sse2 = bool(is_present(_PF_XMMI64_INSTRUCTIONS_AVAILABLE))
            avx = bool(is_present(_PF_AVX_INSTRUCTIONS_AVAILABLE))
            avx2 = bool(is_present(_PF_AVX2_INSTRUCTIONS_AVAILABLE))
            avx512 = bool(is_present(_PF_AVX512F_INSTRUCTIONS_AVAILABLE))
        except Exception:
            pass

    if is_arm:
        recommended_build = "arm64 / neon"
        advice = "检测到 ARM64 架构，请选择 ARM64 版本或使用 x64 兼容层（generic/sse）版本。"
    elif not is_64bit:
        recommended_build = "x86 / 32-bit"
        advice = "当前为 32 位环境，多数新版 Rapfi 仅提供 64 位版本，建议切换至 64 位 Windows 与 Python。"
    elif avx512:
        recommended_build = "avx512 (兼容 avx2)"
        advice = "本机已确认支持 AVX-512 与 AVX2，优先推荐下载 windows-x64-avx512 或 avx2 版本，速度最快。"
    elif avx2:
        recommended_build = "avx2"
        advice = "本机已确认支持 AVX2，推荐下载含 avx2 / bmi2 标识的 Windows x64 版本。"
    else:
        recommended_build = "avx2 (若启动闪退则换 sse / generic)"
        advice = (
            "系统 API 未直接检出 AVX2 标志（旧版 Win10 可能无法通过该 API 检测）。"
            "2014 年后的 Intel 4代+ / AMD Ryzen 均支持 AVX2，建议先尝试 avx2 版，若启动闪退再换 sse/generic 版。"
        )

    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "machine": machine or "unknown",
        "processor": platform.processor() or "unknown",
        "is_64bit": is_64bit,
        "is_x64": is_x64,
        "is_arm": is_arm,
        "sse2": sse2,
        "avx": avx,
        "avx2": avx2,
        "avx512": avx512,
        "recommended_build": recommended_build,
        "advice": advice,
    }


def scan_local_engines(engines_dir: Path = DEFAULT_ENGINES_DIR) -> dict[str, Any]:
    """扫描 engines/ 目录，识别已存在的 Gomocup 可执行文件及权重/配置文件。"""
    engines_dir = Path(engines_dir)
    result: dict[str, Any] = {
        "engines_dir": str(engines_dir),
        "exists": engines_dir.exists(),
        "executables": [],
        "gomocup_candidates": [],
        "weight_files": [],
        "config_files": [],
    }

    if not engines_dir.exists():
        return result

    for path in sorted(engines_dir.rglob("*")):
        if not path.is_file():
            continue
        name_lower = path.name.lower()
        suffix_lower = path.suffix.lower()
        rel = str(path.relative_to(engines_dir))

        if suffix_lower == ".exe":
            result["executables"].append(rel)
            if (
                name_lower.startswith("pbrain-")
                or "rapfi" in name_lower
                or "yixin" in name_lower
                or "gomoku" in name_lower
            ):
                result["gomocup_candidates"].append(rel)
        elif suffix_lower in _WEIGHT_EXTENSIONS or name_lower.endswith(".bin.lz4"):
            result["weight_files"].append(rel)
        elif name_lower in _CONFIG_FILENAMES:
            result["config_files"].append(rel)

    return result


def fetch_github_releases(
    repo: str = PRIMARY_GITHUB_REPO,
    limit: int = 3,
    timeout: float = 6.0,
) -> tuple[str, list[dict[str, Any]]]:
    """使用标准库 urllib.request 查询 GitHub Releases 列表。

    返回 (实际命中的仓库名, releases 列表)。若所有候选仓库均请求失败则抛出异常。
    """
    candidates = [repo]
    if repo == PRIMARY_GITHUB_REPO:
        candidates.extend(FALLBACK_GITHUB_REPOS)
    elif repo in FALLBACK_GITHUB_REPOS:
        candidates.append(PRIMARY_GITHUB_REPO)

    last_error: Optional[Exception] = None
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "GomokuConnector-RapfiHelper/1.0",
    }

    for candidate in candidates:
        url = f"https://api.github.com/repos/{candidate}/releases?per_page={max(1, int(limit))}"
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                data = json.loads(raw)
                if isinstance(data, list):
                    return candidate, data
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = exc
            continue

    raise RuntimeError(f"无法从 GitHub 获取 Releases（最后错误: {last_error}）")


def select_recommended_assets(
    assets: list[dict[str, Any]],
    cpu_info: dict[str, Any],
    max_items: int = 5,
) -> list[dict[str, Any]]:
    """按本机平台筛选并排序最值得下载的 Windows 引擎附件。"""
    scored: list[tuple[int, dict[str, Any]]] = []
    prefer_avx512 = bool(cpu_info.get("avx512"))
    prefer_avx2 = bool(cpu_info.get("avx2")) or bool(cpu_info.get("is_x64"))
    is_arm = bool(cpu_info.get("is_arm"))

    for asset in assets:
        name = str(asset.get("name", ""))
        lower = name.lower()
        score = 0

        if any(k in lower for k in ("win", "windows", "msvc", ".exe")):
            score += 30
        elif any(k in lower for k in ("linux", "macos", "darwin", "android", "wasm")):
            score -= 40

        if is_arm:
            if "arm" in lower or "aarch64" in lower:
                score += 25
        else:
            if "x64" in lower or "x86_64" in lower or "amd64" in lower or "win64" in lower:
                score += 15
            if prefer_avx512 and "avx512" in lower:
                score += 20
            elif prefer_avx2 and "avx2" in lower:
                score += 18
            elif "sse" in lower or "generic" in lower:
                score += 8

        if lower.endswith((".zip", ".7z", ".exe")):
            score += 5

        scored.append((score, asset))

    scored.sort(key=lambda item: item[0], reverse=True)
    # 优先返回得分 > 0 的附件；若全部分数较低，则原样截取前几个
    positive = [a for s, a in scored if s > 0]
    chosen = positive if positive else [a for _, a in scored]
    return chosen[:max_items]


def _format_size(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "未知大小"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="五子棋连线引擎 - 外接顶级引擎 (Rapfi) 检查与配置助手",
    )
    parser.add_argument(
        "--engines-dir",
        type=Path,
        default=DEFAULT_ENGINES_DIR,
        help=f"本地引擎目录路径（默认: {DEFAULT_ENGINES_DIR}）",
    )
    parser.add_argument(
        "--repo",
        type=str,
        default=PRIMARY_GITHUB_REPO,
        help=f"GitHub 仓库名（默认: {PRIMARY_GITHUB_REPO}，也兼容 dotb1ue/rapfi 自动回退）",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=3,
        help="最多展示的 Release 版本数量（默认: 3）",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=6.0,
        help="查询 GitHub API 的超时时间（秒，默认: 6.0）",
    )
    parser.add_argument(
        "--offline",
        "--no-network",
        dest="offline",
        action="store_true",
        help="离线模式：不请求 GitHub，仅检查本地目录与 CPU 架构并打印手动配置指引",
    )
    parser.add_argument(
        "--init-dir",
        action="store_true",
        help="若 engines/ 目录不存在则自动创建",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    _configure_utf8_stdout()
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    engines_dir: Path = args.engines_dir
    if args.init_dir and not engines_dir.exists():
        engines_dir.mkdir(parents=True, exist_ok=True)
        print(f"[已创建] 引擎目录: {engines_dir}\n")

    print("=" * 64)
    print("        外接顶级五子棋引擎 (Rapfi / Gomocup) 配置助手")
    print("=" * 64)

    # 1. 扫描本地 engines/ 目录
    local = scan_local_engines(engines_dir)
    print(f"\n[1/3] 检查本地引擎目录: {local['engines_dir']}")
    if not local["exists"]:
        print("  - 状态：目录尚未创建（可使用 --init-dir 参数自动创建，或手动新建 engines 文件夹）。")
    else:
        exes = local["executables"]
        candidates = local["gomocup_candidates"]
        weights = local["weight_files"]
        configs = local["config_files"]
        if candidates:
            print(f"  - 已发现 {len(candidates)} 个疑似 Gomocup 引擎：")
            for item in candidates:
                print(f"      * {engines_dir / item}")
        elif exes:
            print(f"  - 发现 {len(exes)} 个可执行文件（请确认是否支持 Gomocup 协议）：")
            for item in exes:
                print(f"      * {engines_dir / item}")
        else:
            print("  - 状态：目录为空，尚未放入任何 Gomocup 引擎 (.exe)。")

        if weights:
            print(f"  - 检测到权重文件 ({len(weights)} 个)：{', '.join(weights[:4])}")
        else:
            print("  - 提醒：未检测到神经网络权重文件（如 *.bin.lz4 / *.bin），Rapfi 需配套权重才能正常启动！")
        if configs:
            print(f"  - 检测到引擎配置文件：{', '.join(configs[:4])}")

    # 2. CPU 架构与指令集检测
    cpu = detect_cpu_info()
    print("\n[2/3] 本机 CPU 架构与指令集检测")
    print(f"  - 系统环境：{cpu['os']} {cpu['os_release']} | 架构：{cpu['machine']} ({'64位' if cpu['is_64bit'] else '32位'})")
    if cpu["processor"] and cpu["processor"] != "unknown":
        print(f"  - 处理器标识：{cpu['processor']}")
    if cpu["avx2"] is not None or cpu["avx512"] is not None:
        avx2_str = "支持" if cpu["avx2"] else "未检出"
        avx512_str = "支持" if cpu["avx512"] else "未检出"
        print(f"  - 向量指令集探测：AVX2={avx2_str} | AVX-512={avx512_str}")
    print(f"  - 推荐下载构建：{cpu['recommended_build']}")
    print(f"  - 选择建议：{cpu['advice']}")

    # 3. 查询 GitHub 最新 Releases
    print("\n[3/3] 获取 Rapfi 最新 Releases 信息")
    if args.offline:
        print("  - 当前为离线模式（--offline），跳过在线查询。")
        _print_manual_download_guide(engines_dir)
        return 0

    try:
        hit_repo, releases = fetch_github_releases(
            repo=args.repo,
            limit=args.limit,
            timeout=args.timeout,
        )
        if not releases:
            print(f"  - 仓库 {hit_repo} 未返回任何 Release 条目。")
            _print_manual_download_guide(engines_dir)
            return 0

        print(f"  - 已成功获取 GitHub 仓库 `{hit_repo}` 最新 {len(releases)} 个发布版本：")
        for idx, rel in enumerate(releases, start=1):
            tag = rel.get("tag_name") or rel.get("name") or "未知版本"
            pub = str(rel.get("published_at") or "")[:10]
            html_url = rel.get("html_url") or RAPFI_RELEASES_URL
            print(f"\n  ({idx}) {tag}  (发布日期: {pub or '未知'})")
            print(f"      发布页: {html_url}")

            assets = rel.get("assets") or []
            recommended = select_recommended_assets(assets, cpu, max_items=4)
            if recommended:
                print("      推荐下载文件：")
                for asset in recommended:
                    a_name = asset.get("name", "unknown")
                    a_size = _format_size(int(asset.get("size") or 0))
                    a_url = asset.get("browser_download_url", "")
                    print(f"        - {a_name} ({a_size})")
                    if a_url:
                        print(f"          {a_url}")
            else:
                print("      （该 Release 未附带二进制附件，请打开上方发布页查看说明）")

    except Exception as exc:
        print(f"  - [提示] 在线查询失败：{exc}")
        print("  - 这通常是由于本地网络无法直连 GitHub API 或触发速率限制，不影响手动下载配置。")

    _print_manual_download_guide(engines_dir)
    return 0


def _print_manual_download_guide(engines_dir: Path) -> None:
    print("\n" + "-" * 64)
    print("手动下载与放置指引：")
    print(f"  1. Rapfi 引擎发布页（官方主仓库）：{RAPFI_RELEASES_URL}")
    print(f"  2. Rapfi NNUE 神经网络权重仓库：{RAPFI_NETWORKS_URL}")
    print(f"     （注：也可使用老牌开源强引擎 Yixin 弈心，参考 {YIXIN_INFO_URL}）")
    print("  3. 将下载解压后的引擎文件整体放入项目 engines 目录，推荐结构：")
    print(f"       {engines_dir / 'rapfi' / 'pbrain-rapfi-windows-x64-avx2.exe'}")
    print(f"       {engines_dir / 'rapfi' / 'config.toml'}")
    print(f"       {engines_dir / 'rapfi' / '<对应的权重文件>.bin.lz4'}")
    print("     ⚠️ 关键：引擎 .exe 必须与权重文件、config.toml 放在同一文件夹下！")
    print("  4. 启动主程序（双击 start.bat 或运行 python main.py）：")
    print("     在右侧【AI 引擎设置】中切换到“外接 Gomocup 引擎”，点击浏览选择上述 .exe 文件，")
    print("     保存配置并点击【开始连线】即可接入顶级棋力！")
    print("-" * 64)


if __name__ == "__main__":
    raise SystemExit(main())
