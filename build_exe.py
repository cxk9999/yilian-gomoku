"""弈连 · 五子棋连线引擎 V3.0 Windows 独立 `.exe` 打包与发布脚本。

功能：
1. 使用 Pillow 绘制精致多尺寸 `.ico` 应用图标 `assets/yilian.ico`
   （温润榧木圆角底 + 棋盘交叉线 + 纯净黑白双子极简构图）。
2. 检查 PyInstaller 运行环境（缺失时给出清晰安装提示，支持 `--install` 自动安装）。
3. 调用 PyInstaller 构建 Windows 无控制台单文件独立程序 `dist/YilianGomoku.exe`。
4. 产出零隐私泄露的便携发布压缩包 `release_dist/YilianGomoku-v3.0.0-win64.zip`
   （仅含 `YilianGomoku.exe`、`LICENSE`、`使用说明.txt`、`engines/README.txt`）。

用法：
    python build_exe.py
    python build_exe.py --icon-only
    python build_exe.py --install
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Iterable

PROJECT_ROOT = Path(__file__).resolve().parent
APP_NAME = "YilianGomoku"
DEFAULT_VERSION = "3.0.0"
ICON_PATH = PROJECT_ROOT / "assets" / "yilian.ico"
DIST_DIR = PROJECT_ROOT / "dist"
BUILD_DIR = PROJECT_ROOT / "build"
RELEASE_DIR = PROJECT_ROOT / "release_dist"

# 动态导入或按需加载的模块，需显式告知 PyInstaller 收集
HIDDEN_IMPORTS: tuple[str, ...] = (
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "PIL._tkinter_finder",
    "core.paths",
    "core.auto_detect",
    "core.hotkeys",
    "core.window_binder",
    "core.opening_book",
    "core.eval_parser",
    "core.game_record",
    "core.profiles",
    "core.rapfi_installer",
    "ui.hint_overlay",
    "test_board",
)

# 排除开发环境中可能存在但本程序未使用的重型库，控制单文件体积
EXCLUDED_MODULES: tuple[str, ...] = (
    "matplotlib",
    "scipy",
    "pandas",
    "IPython",
    "jupyter",
    "notebook",
    "pytest",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "wx",
)

# 便携发布包中严禁出现的文件或敏感片段
FORBIDDEN_ZIP_TOKENS: tuple[str, ...] = (
    "config.json",
    "connector.log",
    "records/",
    "profiles/",
    "__pycache__",
    ".pytest_cache",
    ".bin",
    ".lz4",
)

USAGE_GUIDE_TEXT = """============================================================
  弈连 · 五子棋连线引擎 V3.0（Windows 免安装便携版）
============================================================

一、快速开始
1. 将本压缩包完整解压到任意非系统只读目录（例如 D:\\YilianGomoku）。
2. 双击运行 YilianGomoku.exe 启动主工作台（首次运行无需安装 Python）。
3. 数据持久化说明：配置文件 config.json、运行日志 connector.log、
   棋谱记录 records\\、情景预设 profiles\\ 均自动保存在 YilianGomoku.exe
   同级目录下，移动文件夹即可带走全部配置。

二、零风险本地演练（内置模拟测试棋盘）
- 在主界面点击「打开测试棋盘」，或使用命令行启动：
    YilianGomoku.exe --test-board
    YilianGomoku.exe --test-board --skin dark --opponent white

三、接入外接强力引擎（如 Rapfi / Yixin）
1. 推荐方式：打开弈连主界面 -> 切换到「引擎」页 -> 点击「一键下载/配置 Rapfi」，
   软件将自动识别本机 CPU 指令集（AVX2 / SSE）、下载官方 Rapfi 引擎并写入配置。
2. 手动方式：也可将符合 Gomocup 协议的 Windows 引擎可执行文件及配套权重放入同级
   engines\\ 目录（例如 engines\\rapfi\\pbrain-rapfi-windows-avx2.exe），随后在
   「引擎」页选择「外接引擎」并浏览选中对应 .exe 文件即可生效。

四、常用全局热键
- F8  ：单次扫描识别预览
- F9  ：一键启动 / 停止自动连线
- F10 ：切换「自动落子 / 辅助提示」模式

五、系统要求与合规说明
- 仅支持 Windows 10 / Windows 11（64 位）。
- 本软件仅供五子棋人机演练、复盘分析与技术学习交流使用，请遵守各平台
  使用规范。开源许可详见同级 LICENSE 文件。
"""

ENGINES_PLACEHOLDER_TEXT = """请将兼容 Gomocup 协议的 Windows 五子棋引擎文件（如 Rapfi / Yixin）放入此目录。

示例目录结构：
  engines\\
    rapfi\\
      pbrain-rapfi-windows-avx2.exe
      config.toml
      *.bin / *.bin.lz4（引擎配套 NNUE 权重文件）

放入后打开 YilianGomoku.exe -> 引擎设置 -> 选择「外接 Gomocup 引擎」并指定该 .exe 即可。
说明：本便携包默认内置纯 Python 轻量级 AI，不附带第三方引擎二进制与权重文件。
"""


def _lerp_channel(a: int, b: int, t: float) -> int:
    return max(0, min(255, int(round(a + (b - a) * t))))


def _lerp_rgb(c0: tuple[int, int, int], c1: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        _lerp_channel(c0[0], c1[0], t),
        _lerp_channel(c0[1], c1[1], t),
        _lerp_channel(c0[2], c1[2], t),
    )


def _draw_radial_stone(
    size: int,
    center: tuple[float, float],
    radius: float,
    inner_rgb: tuple[int, int, int],
    mid_rgb: tuple[int, int, int],
    outer_rgb: tuple[int, int, int],
    light_offset: tuple[float, float],
    rim_rgba: tuple[int, int, int, int],
    rim_width: int = 6,
) -> "Image.Image":
    """渲染单颗高质感渐变棋子图层（带柔和底影与自然光泽）。"""
    from PIL import Image, ImageDraw, ImageFilter

    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    cx, cy = center

    # 1. 柔和接触阴影
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    sx, sy = cx + radius * 0.11, cy + radius * 0.14
    sdraw.ellipse(
        (sx - radius * 0.98, sy - radius * 0.98, sx + radius * 0.98, sy + radius * 0.98),
        fill=(32, 20, 8, 92),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=radius * 0.14))
    layer.alpha_composite(shadow)

    # 2. 棋子径向渐变主体（限定在棋子包围盒内逐像素计算，速度快且无锯齿）
    pad = int(math.ceil(radius)) + 6
    x0 = max(0, int(cx) - pad)
    y0 = max(0, int(cy) - pad)
    x1 = min(size, int(cx) + pad)
    y1 = min(size, int(cy) + pad)
    box_w = x1 - x0
    box_h = y1 - y0

    stone_patch = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    px = stone_patch.load()
    lx = cx + light_offset[0] * radius
    ly = cy + light_offset[1] * radius
    max_light_dist = radius * 1.48

    for py_i in range(box_h):
        gy = y0 + py_i + 0.5
        dy_c = gy - cy
        dy_l = gy - ly
        for px_i in range(box_w):
            gx = x0 + px_i + 0.5
            dx_c = gx - cx
            dist_c = math.hypot(dx_c, dy_c)
            if dist_c > radius + 1.5:
                continue

            # 边缘抗锯齿透明过渡
            if dist_c <= radius - 1.0:
                alpha = 255
            else:
                alpha = max(0, min(255, int(round((radius + 1.0 - dist_c) * 127.5))))
            if alpha <= 0:
                continue

            dx_l = gx - lx
            t = min(1.0, math.hypot(dx_l, dy_l) / max_light_dist)
            if t < 0.42:
                rgb = _lerp_rgb(inner_rgb, mid_rgb, t / 0.42)
            else:
                rgb = _lerp_rgb(mid_rgb, outer_rgb, (t - 0.42) / 0.58)
            px[px_i, py_i] = (rgb[0], rgb[1], rgb[2], alpha)

    layer.alpha_composite(stone_patch, dest=(x0, y0))

    # 3. 精细外缘收边
    rim_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    rdraw = ImageDraw.Draw(rim_layer)
    rdraw.ellipse(
        (cx - radius, cy - radius, cx + radius, cy + radius),
        outline=rim_rgba,
        width=rim_width,
    )
    layer.alpha_composite(rim_layer)
    return layer


def render_icon_master(canvas_size: int = 1024) -> "Image.Image":
    """渲染 1024x1024 矢量感主图（温润榧木圆角底 + 交叉线 + 纯净黑白双子）。"""
    from PIL import Image, ImageDraw, ImageFilter

    s = canvas_size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    margin = int(s * 0.065)
    tile_box = (margin, margin, s - margin, s - margin)
    corner_r = int(s * 0.215)

    # 1. 底部温润投影
    drop = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ddraw = ImageDraw.Draw(drop)
    ddraw.rounded_rectangle(
        (margin + 6, margin + 22, s - margin + 6, s - margin + 22),
        radius=corner_r,
        fill=(44, 28, 12, 82),
    )
    drop = drop.filter(ImageFilter.GaussianBlur(radius=int(s * 0.028)))
    img.alpha_composite(drop)

    # 2. 榧木温润垂直渐变底板 + 极细自然木纹
    wood = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    wdraw = ImageDraw.Draw(wood)
    top_rgb = (232, 196, 138)     # 暖阳榧木高光
    mid_rgb = (213, 169, 102)     # 温润榧木主色
    bot_rgb = (188, 139, 73)      # 沉稳木底

    tile_h = max(1, (s - margin) - margin)
    for y in range(margin, s - margin + 1):
        t = (y - margin) / tile_h
        if t < 0.48:
            base = _lerp_rgb(top_rgb, mid_rgb, t / 0.48)
        else:
            base = _lerp_rgb(mid_rgb, bot_rgb, (t - 0.48) / 0.52)
        # 极克制的细微木纹起伏，保留手工温润感而非噪点
        grain = int(round(math.sin(y * 0.045) * 2.6 + math.sin(y * 0.13 + 0.8) * 1.4))
        rgb = (
            max(0, min(255, base[0] + grain)),
            max(0, min(255, base[1] + int(grain * 0.85))),
            max(0, min(255, base[2] + int(grain * 0.65))),
        )
        wdraw.line((margin, y, s - margin, y), fill=(*rgb, 255))

    # 圆角裁切蒙版
    mask = Image.new("L", (s, s), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle(tile_box, radius=corner_r, fill=255)
    wood.putalpha(mask)
    img.alpha_composite(wood)

    # 3. 棋盘内缘微高光与深胡桃木细边框（亮/暗任务栏均轮廓清晰）
    frame = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    fdraw = ImageDraw.Draw(frame)
    fdraw.rounded_rectangle(
        (margin + 10, margin + 10, s - margin - 10, s - margin - 10),
        radius=max(10, corner_r - 10),
        outline=(255, 245, 222, 95),
        width=8,
    )
    fdraw.rounded_rectangle(
        tile_box,
        radius=corner_r,
        outline=(118, 78, 36, 235),
        width=14,
    )
    img.alpha_composite(frame)

    # 4. 经典棋盘 2x2 交叉网格线（缩小至 16x16 依旧清晰可辨）
    grid = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grid)
    line_color = (86, 56, 26, 215)
    line_w = max(8, int(s * 0.0155))
    span_start = int(s * 0.145)
    span_end = int(s * 0.855)
    p1 = int(round(s * 0.365))
    p2 = int(round(s * 0.635))

    for coord in (p1, p2):
        gdraw.line((span_start, coord, span_end, coord), fill=line_color, width=line_w)
        gdraw.line((coord, span_start, coord, span_end), fill=line_color, width=line_w)

    # 右上与左下两个空交叉点轻微星位韵味
    star_r = int(s * 0.017)
    for sx, sy in ((p2, p1), (p1, p2)):
        gdraw.ellipse((sx - star_r, sy - star_r, sx + star_r, sy + star_r), fill=(82, 53, 24, 210))
    img.alpha_composite(grid)

    # 5. 左上墨玉黑子 & 右下温润白子
    stone_r = s * 0.156
    black_stone = _draw_radial_stone(
        size=s,
        center=(float(p1), float(p1)),
        radius=stone_r,
        inner_rgb=(84, 88, 98),
        mid_rgb=(30, 32, 38),
        outer_rgb=(11, 12, 16),
        light_offset=(-0.34, -0.36),
        rim_rgba=(10, 11, 14, 225),
        rim_width=6,
    )
    img.alpha_composite(black_stone)

    white_stone = _draw_radial_stone(
        size=s,
        center=(float(p2), float(p2)),
        radius=stone_r,
        inner_rgb=(255, 254, 250),
        mid_rgb=(245, 240, 229),
        outer_rgb=(210, 200, 182),
        light_offset=(-0.32, -0.35),
        rim_rgba=(150, 136, 114, 210),
        rim_width=6,
    )
    img.alpha_composite(white_stone)

    return img


def generate_icon(output_path: Path = ICON_PATH, preview_png: Path | None = None) -> Path:
    """生成 256x256 多尺寸 Windows `.ico` 应用图标。"""
    from PIL import Image

    output_path.parent.mkdir(parents=True, exist_ok=True)
    master = render_icon_master(1024)
    icon_256 = master.resize((256, 256), Image.Resampling.LANCZOS)

    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)]
    icon_256.save(output_path, format="ICO", sizes=sizes)

    if preview_png is not None:
        preview_png.parent.mkdir(parents=True, exist_ok=True)
        icon_256.save(preview_png, format="PNG")

    return output_path


def ensure_pyinstaller(*, auto_install: bool = False) -> bool:
    """检测 PyInstaller 是否可用；缺失时按需安装或输出友好提示。"""
    if importlib.util.find_spec("PyInstaller") is not None:
        return True

    if not auto_install:
        print(
            "[错误] 未检测到 PyInstaller。\n"
            "请先执行以下命令安装，或附加 --install 参数自动安装：\n"
            "    python -m pip install pyinstaller\n"
            "    python build_exe.py --install",
            file=sys.stderr,
        )
        return False

    print("[信息] 未检测到 PyInstaller，正在通过 pip 自动安装...")
    res = subprocess.run(
        [sys.executable, "-m", "pip", "install", "pyinstaller"],
        check=False,
    )
    if res.returncode != 0 or importlib.util.find_spec("PyInstaller") is None:
        print("[错误] PyInstaller 自动安装失败，请检查网络或手动安装。", file=sys.stderr)
        return False
    return True


def _validate_hidden_imports(modules: Iterable[str]) -> list[str]:
    """返回可正常收集的隐藏导入清单，若项目内模块缺失则提前预警。"""
    collected: list[str] = []
    missing_local: list[str] = []
    for mod in modules:
        if mod.startswith(("core.", "ui.")) or mod == "test_board":
            rel = Path(*mod.split(".")).with_suffix(".py")
            if not (PROJECT_ROOT / rel).is_file():
                missing_local.append(mod)
                continue
        collected.append(mod)
    if missing_local:
        print(
            f"[警告] 以下项目模块暂未找到，已跳过 hidden-import：{', '.join(missing_local)}",
            file=sys.stderr,
        )
    return collected


def build_exe(icon_path: Path = ICON_PATH) -> Path:
    """调用 PyInstaller 打包 Windows 无控制台单文件独立程序。"""
    if sys.platform != "win32":
        raise RuntimeError("本构建脚本仅支持在 Windows 10/11 (x64) 平台打包 .exe。")

    if not icon_path.is_file():
        raise FileNotFoundError(f"图标文件不存在：{icon_path}")

    hidden_imports = _validate_hidden_imports(HIDDEN_IMPORTS)
    add_data_arg = f"{icon_path};assets"

    cmd: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--windowed",
        "--clean",
        "--noconfirm",
        "--name",
        APP_NAME,
        "--icon",
        str(icon_path),
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR / "pyinstaller_work"),
        "--specpath",
        str(BUILD_DIR),
        "--add-data",
        add_data_arg,
    ]
    for mod in hidden_imports:
        cmd.extend(["--hidden-import", mod])
    for mod in EXCLUDED_MODULES:
        cmd.extend(["--exclude-module", mod])
    cmd.append(str(PROJECT_ROOT / "main.py"))

    print(f"[打包] 正在运行 PyInstaller 生成 {APP_NAME}.exe ...")
    result = subprocess.run(cmd, cwd=str(PROJECT_ROOT), check=False)
    if result.returncode != 0:
        raise RuntimeError(f"PyInstaller 打包失败，退出码：{result.returncode}")

    exe_path = DIST_DIR / f"{APP_NAME}.exe"
    if not exe_path.is_file():
        raise FileNotFoundError(f"未在预期路径找到打包产物：{exe_path}")
    return exe_path


def _read_license_text() -> str:
    license_path = PROJECT_ROOT / "LICENSE"
    if license_path.is_file():
        return license_path.read_text(encoding="utf-8")
    return (
        "MIT License\n\n"
        "Copyright (c) 2026 Yilian Gomoku Contributors\n\n"
        "Permission is hereby granted, free of charge, to any person obtaining a copy "
        "of this software and associated documentation files (the \"Software\"), to deal "
        "in the Software without restriction.\n"
    )


def create_release_zip(exe_path: Path, version: str = DEFAULT_VERSION) -> Path:
    """在 release_dist/ 生成零隐私泄露的干净便携发布包。"""
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = RELEASE_DIR / f"{APP_NAME}-v{version}-win64.zip"
    if zip_path.exists():
        zip_path.unlink()

    license_text = _read_license_text()

    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.write(exe_path, arcname=f"{APP_NAME}.exe")
        zf.writestr("LICENSE", license_text.encode("utf-8"))
        zf.writestr("使用说明.txt", USAGE_GUIDE_TEXT.encode("utf-8"))
        zf.writestr("engines/README.txt", ENGINES_PLACEHOLDER_TEXT.encode("utf-8"))

    # 构建后强制执行发布包洁净度校验，杜绝误夹带隐私文件
    with zipfile.ZipFile(zip_path, mode="r") as zf:
        names = zf.namelist()
        for name in names:
            low = name.lower()
            for forbidden in FORBIDDEN_ZIP_TOKENS:
                if forbidden in low:
                    raise RuntimeError(f"发布包洁净度校验失败，发现禁止项：{name}")

    return zip_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="弈连 · 五子棋连线引擎 V3.0 Windows .exe 封装与发布工具",
    )
    parser.add_argument(
        "--icon-only",
        action="store_true",
        help="仅生成 assets/yilian.ico 图标文件，不执行 PyInstaller 打包",
    )
    parser.add_argument(
        "--install",
        action="store_true",
        help="若未安装 PyInstaller，自动通过 pip 安装后再打包",
    )
    parser.add_argument(
        "--skip-zip",
        action="store_true",
        help="仅生成 dist/YilianGomoku.exe，不生成 release_dist 发布压缩包",
    )
    parser.add_argument(
        "--version",
        default=DEFAULT_VERSION,
        help=f"发布包版本号（默认：{DEFAULT_VERSION}）",
    )
    parser.add_argument(
        "--preview-icon-png",
        default="",
        help="可选：额外导出 256x256 图标 PNG 预览路径（仅用于本地视觉检查）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    preview_path = Path(args.preview_icon_png) if args.preview_icon_png else None
    icon_path = generate_icon(ICON_PATH, preview_png=preview_path)
    print(f"[图标] 已生成多尺寸图标：{icon_path} ({icon_path.stat().st_size:,} 字节)")

    if args.icon_only:
        return 0

    if not ensure_pyinstaller(auto_install=args.install):
        return 1

    exe_path = build_exe(icon_path)
    exe_mb = exe_path.stat().st_size / (1024 * 1024)
    print(f"[完成] 独立可执行文件：{exe_path} ({exe_mb:.2f} MB)")

    if not args.skip_zip:
        zip_path = create_release_zip(exe_path, version=args.version)
        zip_mb = zip_path.stat().st_size / (1024 * 1024)
        print(f"[发布] 便携压缩包：{zip_path} ({zip_mb:.2f} MB)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
