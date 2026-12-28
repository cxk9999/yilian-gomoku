"""屏幕棋盘捕获与视觉识别模块。

支持三种识别模式：
1. 智能圆环识别模式 (smart · 推荐)：象棋连线器级圆环采样 + 自适应背景估计 +
   亮度/饱和度/外缘对比度三重识别 + 弹窗遮挡免疫，自动避开棋子中心红点/高光/序号。
2. 亮度阈值模式 (luma)：适合常规木色/浅色棋盘配黑白子，简单稳健。
3. RGB 采样距离模式 (color)：通过吸管采集“黑子 / 白子 / 空棋盘”的真实颜色，
   按欧氏色彩距离归类，兼容任意主题。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np

from .config import BoardRegion, VisionConfig
from .engine_base import BLACK, EMPTY, WHITE

try:
    import mss
except ImportError:
    mss = None  # type: ignore

from PIL import ImageGrab


@dataclass
class BoardScanResult:
    """一次棋盘视觉扫描的结果。"""

    board: list[list[int]]
    black_count: int
    white_count: int
    avg_luma_grid: list[list[float]]
    occluded: bool = False
    occlusion_reason: str = ""
    annotated_rgb: Optional[np.ndarray] = None


def grab_screen_rgb(left: int, top: int, width: int, height: int) -> np.ndarray:
    """截取指定屏幕区域并返回 RGB 格式 numpy 数组 (H, W, 3)。"""
    width = max(1, int(width))
    height = max(1, int(height))
    left = int(left)
    top = int(top)

    if mss is not None:
        sct_cls = getattr(mss, "MSS", mss.mss)
        with sct_cls() as sct:
            raw = sct.grab({"left": left, "top": top, "width": width, "height": height})
            bgra = np.asarray(raw, dtype=np.uint8)
            return cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB)

    img = ImageGrab.grab(bbox=(left, top, left + width, top + height))
    return np.asarray(img.convert("RGB"), dtype=np.uint8)


def sample_pixel_rgb(x: int, y: int, radius: int = 3) -> list[int]:
    """采集屏幕 (x, y) 周围小区域的平均 RGB 颜色（用于吸管校准）。"""
    size = radius * 2 + 1
    patch = grab_screen_rgb(x - radius, y - radius, size, size)
    mean_rgb = patch.reshape(-1, 3).mean(axis=0)
    return [int(round(v)) for v in mean_rgb]


def draw_annotated_board(
    rgb_img: np.ndarray,
    pad: int,
    width_span: float,
    height_span: float,
    board: list[list[int]],
    occluded: bool = False,
    occlusion_reason: str = "",
) -> np.ndarray:
    """在截取的棋盘 RGB 图上绘制识别结果透视标注。

    - 黑子：亮绿圆圈
    - 白子：亮蓝圆圈
    - 空位：微小灰点
    - 遮挡状态：橙红色外框与顶部警示标记
    """
    canvas = np.ascontiguousarray(rgb_img.copy(), dtype=np.uint8)
    n = len(board)
    if n < 2:
        return canvas

    h, w, _ = canvas.shape
    dx = width_span / (n - 1)
    dy = height_span / (n - 1)
    step = min(dx, dy)

    stone_r = max(5, int(round(0.36 * step)))
    thick = max(2, int(round(step * 0.07)))
    dot_r = max(1, int(round(step * 0.06)))

    for row in range(n):
        for col in range(n):
            px = int(round(pad + col * dx))
            py = int(round(pad + row * dy))
            if not (0 <= px < w and 0 <= py < h):
                continue

            val = board[row][col]
            if val == BLACK:
                # 亮绿圈标黑子
                cv2.circle(canvas, (px, py), stone_r, (0, 235, 95), thick, cv2.LINE_AA)
                cv2.circle(canvas, (px, py), max(1, dot_r), (0, 235, 95), -1, cv2.LINE_AA)
            elif val == WHITE:
                # 亮蓝圈标白子
                cv2.circle(canvas, (px, py), stone_r, (35, 145, 255), thick, cv2.LINE_AA)
                cv2.circle(canvas, (px, py), max(1, dot_r), (35, 145, 255), -1, cv2.LINE_AA)
            else:
                # 微小灰点标空位
                cv2.circle(canvas, (px, py), dot_r, (150, 155, 165), -1, cv2.LINE_AA)

    if occluded:
        cv2.rectangle(canvas, (2, 2), (max(2, w - 3), max(2, h - 3)), (255, 110, 30), 4)
        banner_h = min(32, max(20, h // 12))
        overlay = canvas.copy()
        cv2.rectangle(overlay, (0, 0), (w, banner_h), (180, 60, 20), -1)
        cv2.addWeighted(overlay, 0.72, canvas, 0.28, 0.0, dst=canvas)
        label = "OCCLUDED" if not occlusion_reason else "OCCLUDED - PAUSED"
        cv2.putText(
            canvas,
            label,
            (10, int(banner_h * 0.72)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )

    return canvas


def _build_annulus_offsets(r_in: float, r_out: float) -> tuple[np.ndarray, np.ndarray]:
    """预计算圆环 [r_in, r_out] 内的相对整数坐标偏移 (oy, ox)。"""
    bound = max(1, int(np.ceil(r_out)))
    ys, xs = np.mgrid[-bound : bound + 1, -bound : bound + 1]
    dist2 = ys * ys + xs * xs
    mask = (dist2 >= r_in * r_in) & (dist2 <= r_out * r_out)
    if not np.any(mask):
        # 极小步长兜底，至少保留一圈像素
        mask = (dist2 >= 1) & (dist2 <= max(2.0, r_out * r_out))
    return ys[mask].astype(np.int32), xs[mask].astype(np.int32)


def _sample_points_at(
    py: int,
    px: int,
    oy: np.ndarray,
    ox: np.ndarray,
    h: int,
    w: int,
    max_r: int,
) -> tuple[np.ndarray, np.ndarray]:
    """按偏移采样图像坐标，边界点自动裁剪到有效图像范围。"""
    ys = py + oy
    xs = px + ox
    if py - max_r >= 0 and py + max_r < h and px - max_r >= 0 and px + max_r < w:
        return ys, xs
    valid = (ys >= 0) & (ys < h) & (xs >= 0) & (xs < w)
    return ys[valid], xs[valid]


def _estimate_cell_centers(
    rgb_f: np.ndarray,
    gray_f: np.ndarray,
    pad: int,
    dx: float,
    dy: float,
    n: int,
) -> tuple[np.ndarray, np.ndarray]:
    """采集 (n-1)x(n-1) 个格心区域（位于四颗相邻棋子之间，恒为棋盘底色参考）。"""
    h, w, _ = rgb_f.shape
    step = min(dx, dy)
    cr = max(1, min(5, int(round(0.11 * step))))

    cell_rgb = np.zeros((n - 1, n - 1, 3), dtype=np.float32)
    cell_luma = np.zeros((n - 1, n - 1), dtype=np.float32)

    for row in range(n - 1):
        cy = int(round(pad + (row + 0.5) * dy))
        y0, y1 = max(0, cy - cr), min(h, cy + cr + 1)
        for col in range(n - 1):
            cx = int(round(pad + (col + 0.5) * dx))
            x0, x1 = max(0, cx - cr), min(w, cx + cr + 1)
            patch_rgb = rgb_f[y0:y1, x0:x1]
            patch_gray = gray_f[y0:y1, x0:x1]
            if patch_gray.size > 0:
                cell_rgb[row, col] = np.median(patch_rgb.reshape(-1, 3), axis=0)
                cell_luma[row, col] = float(np.median(patch_gray))
            else:
                cell_rgb[row, col] = (128.0, 128.0, 128.0)
                cell_luma[row, col] = 128.0

    return cell_rgb, cell_luma


def _measure_grid_line_coverage(
    gray_f: np.ndarray,
    pad: int,
    dx: float,
    dy: float,
    n: int,
) -> float:
    """检测内部网格线段中点的线条特征覆盖率，用于识别纯色弹窗/遮罩/非棋盘画面。"""
    h, w = gray_f.shape
    step = min(dx, dy)
    half_len = max(1, min(3, int(round(0.06 * step))))
    band_r = max(2, min(4, int(round(0.10 * step))))
    flank = max(band_r + 2, int(round(0.26 * step)))

    hits = 0
    total = 0

    # 水平内部网格线段中点
    for row in range(1, n - 1):
        py = int(round(pad + row * dy))
        if py - flank - 1 < 0 or py + flank + 2 > h:
            continue
        for col in range(n - 1):
            mx = int(round(pad + (col + 0.5) * dx))
            x0, x1 = max(0, mx - half_len), min(w, mx + half_len + 1)
            if x1 <= x0:
                continue
            profile = gray_f[py - band_r : py + band_r + 1, x0:x1].mean(axis=1)
            flank_top = float(gray_f[py - flank - 1 : py - flank + 2, x0:x1].mean())
            flank_bot = float(gray_f[py + flank - 1 : py + flank + 2, x0:x1].mean())
            flank_avg = 0.5 * (flank_top + flank_bot)
            flank_diff = abs(flank_top - flank_bot)
            peak_dev = float(np.max(np.abs(profile - flank_avg)))
            total += 1
            if peak_dev >= 8.0 and peak_dev > flank_diff * 0.8 + 4.0:
                hits += 1

    # 垂直内部网格线段中点
    for col in range(1, n - 1):
        px = int(round(pad + col * dx))
        if px - flank - 1 < 0 or px + flank + 2 > w:
            continue
        for row in range(n - 1):
            my = int(round(pad + (row + 0.5) * dy))
            y0, y1 = max(0, my - half_len), min(h, my + half_len + 1)
            if y1 <= y0:
                continue
            profile = gray_f[y0:y1, px - band_r : px + band_r + 1].mean(axis=0)
            flank_left = float(gray_f[y0:y1, px - flank - 1 : px - flank + 2].mean())
            flank_right = float(gray_f[y0:y1, px + flank - 1 : px + flank + 2].mean())
            flank_avg = 0.5 * (flank_left + flank_right)
            flank_diff = abs(flank_left - flank_right)
            peak_dev = float(np.max(np.abs(profile - flank_avg)))
            total += 1
            if peak_dev >= 8.0 and peak_dev > flank_diff * 0.8 + 4.0:
                hits += 1

    if total == 0:
        return 1.0
    return hits / float(total)


def _recognize_smart(
    rgb_img: np.ndarray,
    pad: int,
    width_span: float,
    height_span: float,
    cfg: VisionConfig,
) -> BoardScanResult:
    """象棋级 smart 模式：圆环避标记采样 + 自适应底色 + 饱和度/外缘对比度 + 遮挡免疫。"""
    n = cfg.board_size
    h, w, _ = rgb_img.shape
    dx = width_span / max(1, n - 1)
    dy = height_span / max(1, n - 1)
    step = min(dx, dy)

    rgb_f = rgb_img.astype(np.float32)
    gray_u8 = cv2.cvtColor(rgb_img, cv2.COLOR_RGB2GRAY)
    gray_f = gray_u8.astype(np.float32)
    hsv_u8 = cv2.cvtColor(rgb_img, cv2.COLOR_RGB2HSV)
    sat_f = hsv_u8[:, :, 1].astype(np.float32)

    # 1. 预计算圆环与外缘采样模板
    # 主体圆环 0.16*step ~ 0.37*step：精确避开中心红点/绿框/序号/高光，同时避开最外边缘
    r_in = max(2.0, 0.16 * step)
    r_out = max(r_in + 1.5, 0.37 * step)
    ring_oy, ring_ox = _build_annulus_offsets(r_in, r_out)
    ring_max_r = int(np.ceil(r_out))

    # 外缘对比带 0.38*step ~ 0.48*step：真棋子存在明显边界跳变
    rim_in = max(r_out + 0.3, 0.38 * step)
    rim_out = max(rim_in + 1.5, 0.48 * step)
    rim_oy, rim_ox = _build_annulus_offsets(rim_in, rim_out)
    rim_max_r = int(np.ceil(rim_out))

    # 2. 自适应棋盘底色估计（格心主簇 + 交叉点对照）
    cell_rgb, cell_luma = _estimate_cell_centers(rgb_f, gray_f, pad, dx, dy, n)
    flat_cell_rgb = cell_rgb.reshape(-1, 3)
    flat_cell_luma = cell_luma.reshape(-1)

    bg_rgb = np.median(flat_cell_rgb, axis=0).astype(np.float32)
    bg_luma = float(np.median(flat_cell_luma))
    bg_cmax = float(np.max(bg_rgb))
    bg_cmin = float(np.min(bg_rgb))
    bg_sat = ((bg_cmax - bg_cmin) / bg_cmax * 255.0) if bg_cmax > 1.0 else 0.0

    # 评估格心一致性（检测半屏/居中弹窗等局部遮挡）
    cell_dists = np.linalg.norm(flat_cell_rgb - bg_rgb, axis=1)
    cell_outlier_ratio = float(np.mean(cell_dists > 48.0))

    # 评估棋盘网格线覆盖率（检测全白/全黑/纯色弹窗及非棋盘界面）
    grid_line_ratio = _measure_grid_line_coverage(gray_f, pad, dx, dy, n)

    # 先提取所有 225 个交叉点的基础特征并记录 luma_grid
    luma_grid = [[0.0] * n for _ in range(n)]
    board = [[EMPTY] * n for _ in range(n)]

    # 提前判定明显全屏/半屏遮挡，避免对弹窗乱报上百颗棋子
    occluded = False
    occlusion_reason = ""
    if grid_line_ratio < 0.28:
        occluded = True
        if bg_luma >= 225.0 and bg_sat <= 25.0:
            occlusion_reason = "检测到纯白弹窗或结算界面遮挡"
        elif bg_luma <= 35.0:
            occlusion_reason = "检测到全黑遮罩或界面遮挡"
        else:
            occlusion_reason = "检测到弹窗或界面遮挡"
    elif cell_outlier_ratio >= 0.22:
        occluded = True
        occlusion_reason = "检测到弹窗或界面部分遮挡"
    elif grid_line_ratio < 0.55 and cell_outlier_ratio >= 0.12:
        occluded = True
        occlusion_reason = "检测到弹窗或界面遮挡"

    black_cnt = 0
    white_cnt = 0

    for row in range(n):
        py = int(round(pad + row * dy))
        for col in range(n):
            px = int(round(pad + col * dx))
            rys, rxs = _sample_points_at(py, px, ring_oy, ring_ox, h, w, ring_max_r)
            if rys.size == 0:
                luma_grid[row][col] = bg_luma
                continue

            ring_luma_vals = gray_f[rys, rxs]
            ring_rgb_vals = rgb_f[rys, rxs]
            ring_sat_vals = sat_f[rys, rxs]

            # 1) 亮度截尾统计（20%~80%）用于一般评估与 luma_grid
            k = ring_luma_vals.size
            if k >= 10:
                order = np.argsort(ring_luma_vals)
                lo = int(k * 0.20)
                hi = max(lo + 1, int(k * 0.80))
                core_idx = order[lo:hi]
                core_luma = ring_luma_vals[core_idx]
                core_rgb = ring_rgb_vals[core_idx]
                core_sat = ring_sat_vals[core_idx]
            else:
                core_luma = ring_luma_vals
                core_rgb = ring_rgb_vals
                core_sat = ring_sat_vals

            # 2) 低饱和度半数子集（取饱和度最低的 50% 像素）：
            #    自动剔除棋子上的大红十字/红点/绿选框/步数序号等彩色标记，还原真实黑白子本体！
            if k >= 8:
                s_order = np.argsort(ring_sat_vals)
                low_s_idx = s_order[: max(4, k // 2)]
                lows_luma = float(ring_luma_vals[low_s_idx].mean())
                lows_rgb = ring_rgb_vals[low_s_idx].mean(axis=0).astype(np.float32)
                lows_sat = float(ring_sat_vals[low_s_idx].mean())
                lows_std = float(ring_luma_vals[low_s_idx].std())
            else:
                lows_luma = float(core_luma.mean())
                lows_rgb = core_rgb.mean(axis=0).astype(np.float32)
                lows_sat = float(core_sat.mean())
                lows_std = float(core_luma.std())

            luma_mean = float(core_luma.mean())
            rgb_mean = core_rgb.mean(axis=0).astype(np.float32)
            sat_mean = float(core_sat.mean())
            ring_std = float(core_luma.std())
            luma_grid[row][col] = luma_mean

            if occluded:
                continue

            # 采集紧邻该交叉点的 1~4 个对角格心作为局部空白背景参考
            r0 = max(0, row - 1)
            r1 = min(n - 1, row + 1)
            c0 = max(0, col - 1)
            c1 = min(n - 1, col + 1)
            local_bg_rgb = cell_rgb[r0:r1, c0:c1].reshape(-1, 3).mean(axis=0)
            local_bg_luma = float(cell_luma[r0:r1, c0:c1].mean())

            # 结合全局底色与局部底色，兼顾光照渐变与抗局部干扰
            ref_bg_rgb = 0.6 * local_bg_rgb + 0.4 * bg_rgb
            ref_bg_luma = 0.6 * local_bg_luma + 0.4 * bg_luma

            delta_luma = lows_luma - ref_bg_luma
            delta_local_luma = lows_luma - local_bg_luma
            color_dist = float(np.linalg.norm(lows_rgb - ref_bg_rgb))
            local_color_dist = float(np.linalg.norm(lows_rgb - local_bg_rgb))
            chroma = float(lows_rgb.max() - lows_rgb.min())

            # 外缘带对比度（0.38*step ~ 0.48*step）
            mys, mxs = _sample_points_at(py, px, rim_oy, rim_ox, h, w, rim_max_r)
            rk = mys.size
            if rk >= 6:
                rim_sorted = np.sort(gray_f[mys, mxs])
                rim_contrast = float(rim_sorted[int(rk * 0.90)] - rim_sorted[int(rk * 0.10)])
            else:
                rim_contrast = 0.0

            edge_evidence = max(local_color_dist, rim_contrast)
            white_px_ratio = float(np.mean((ring_luma_vals >= 175.0) & (ring_sat_vals <= 40.0)))
            black_px_ratio = float(np.mean((ring_luma_vals <= 105.0) & (ring_sat_vals <= 75.0)))

            # 三重特征判定黑子：低亮度 + 明显暗于底色 + 低饱和/低色偏 + 表面均匀 + 外缘/背景对比
            is_black_neutral = chroma <= 32.0 or (lows_sat <= 75.0 and chroma <= 42.0)
            is_black = (
                lows_luma <= 100.0
                and black_px_ratio >= 0.40
                and delta_luma <= -24.0
                and delta_local_luma <= -20.0
                and local_color_dist >= 25.0
                and is_black_neutral
                and min(ring_std, lows_std) <= 40.0
                and edge_evidence >= 28.0
            )

            # 三重特征判定白子：
            # 1) 在有色棋盘（如腾讯欢乐五子棋浅木盘 bg_luma~209, bg_sat~85）上，
            #    白子与底色主要靠「极低饱和度 + 大色差(color_dist>=45) + 足够高亮度(>=180)」区分，
            #    即便顶着大红十字、亮度差仅 +5~+18 也能 100% 稳健识别！
            # 2) 在灰白无色棋盘（bg_sat < 40）上，仍要求显著高于底色亮度（+18 以上）防误认。
            is_white_neutral = lows_sat <= 38.0 and chroma <= 34.0
            colorful_board_white = (
                bg_sat >= 42.0
                and color_dist >= 42.0
                and local_color_dist >= 38.0
                and delta_luma >= -5.0
                and delta_local_luma >= -5.0
                and white_px_ratio >= 0.38
            )
            neutral_board_white = (
                delta_luma >= 20.0
                and delta_local_luma >= 16.0
                and local_color_dist >= 28.0
                and white_px_ratio >= 0.42
            )
            is_white = (
                lows_luma >= 175.0
                and is_white_neutral
                and min(ring_std, lows_std) <= 38.0
                and edge_evidence >= 28.0
                and (colorful_board_white or neutral_board_white)
            )

            if is_black and not is_white:
                board[row][col] = BLACK
                black_cnt += 1
            elif is_white and not is_black:
                board[row][col] = WHITE
                white_cnt += 1

    # 二次兜底：若黑白子数量出现极端异常且棋盘特征不完整，判定为遮挡并置空
    if not occluded and (
        (black_cnt > 120 or white_cnt > 120 or abs(black_cnt - white_cnt) > 40)
        and (grid_line_ratio < 0.70 or cell_outlier_ratio > 0.08)
    ):
        occluded = True
        occlusion_reason = "检测到弹窗或界面异常遮挡"
        board = [[EMPTY] * n for _ in range(n)]
        black_cnt = 0
        white_cnt = 0

    return BoardScanResult(
        board=board,
        black_count=black_cnt,
        white_count=white_cnt,
        avg_luma_grid=luma_grid,
        occluded=occluded,
        occlusion_reason=occlusion_reason,
    )


def recognize_board_from_image(
    rgb_img: np.ndarray,
    pad: int,
    width_span: float,
    height_span: float,
    cfg: VisionConfig,
    with_annotated: bool = False,
) -> BoardScanResult:
    """从包含棋盘的 RGB 图像中识别 15x15 棋盘状态（可脱离屏幕直接单元测试）。"""
    if cfg.mode == "smart":
        result = _recognize_smart(rgb_img, pad, width_span, height_span, cfg)
        if with_annotated:
            result.annotated_rgb = draw_annotated_board(
                rgb_img,
                pad,
                width_span,
                height_span,
                result.board,
                occluded=result.occluded,
                occlusion_reason=result.occlusion_reason,
            )
        return result

    n = cfg.board_size
    h, w, _ = rgb_img.shape
    dx = width_span / (n - 1)
    dy = height_span / (n - 1)
    r = max(1, int(cfg.patch_radius))

    gray = cv2.cvtColor(rgb_img, cv2.COLOR_RGB2GRAY)

    black_ref = np.array(cfg.black_rgb, dtype=np.float32)
    white_ref = np.array(cfg.white_rgb, dtype=np.float32)
    empty_ref = np.array(cfg.empty_rgb, dtype=np.float32)

    board = [[EMPTY] * n for _ in range(n)]
    luma_grid = [[0.0] * n for _ in range(n)]
    black_cnt = 0
    white_cnt = 0

    for row in range(n):
        for col in range(n):
            px = int(round(pad + col * dx))
            py = int(round(pad + row * dy))
            y0, y1 = max(0, py - r), min(h, py + r + 1)
            x0, x1 = max(0, px - r), min(w, px + r + 1)

            patch_gray = gray[y0:y1, x0:x1]
            luma = float(patch_gray.mean()) if patch_gray.size > 0 else 128.0
            luma_grid[row][col] = luma

            if cfg.mode == "color":
                patch_rgb = rgb_img[y0:y1, x0:x1]
                mean_rgb = patch_rgb.reshape(-1, 3).mean(axis=0).astype(np.float32)
                d_black = float(np.linalg.norm(mean_rgb - black_ref))
                d_white = float(np.linalg.norm(mean_rgb - white_ref))
                d_empty = float(np.linalg.norm(mean_rgb - empty_ref))
                margin = max(1.0, cfg.color_margin)

                if d_black * margin < d_empty and d_black < d_white:
                    board[row][col] = BLACK
                    black_cnt += 1
                elif d_white * margin < d_empty and d_white < d_black:
                    board[row][col] = WHITE
                    white_cnt += 1
            else:
                if luma <= cfg.black_luma_max:
                    board[row][col] = BLACK
                    black_cnt += 1
                elif luma >= cfg.white_luma_min:
                    board[row][col] = WHITE
                    white_cnt += 1

    annotated = None
    if with_annotated:
        annotated = draw_annotated_board(rgb_img, pad, width_span, height_span, board)

    return BoardScanResult(
        board=board,
        black_count=black_cnt,
        white_count=white_cnt,
        avg_luma_grid=luma_grid,
        occluded=False,
        occlusion_reason="",
        annotated_rgb=annotated,
    )


class BoardVision:
    """负责实时截取标定区域、识别盘面并进行多帧防抖（支持前台截屏与后台 PrintWindow 截屏）。"""

    def __init__(
        self,
        region: BoardRegion,
        cfg: VisionConfig,
        use_background: bool = False,
    ):
        self.region = region
        self.cfg = cfg
        self.use_background = use_background
        self._last_raw: Optional[list[list[int]]] = None
        self._stable_count = 0
        self._confirmed_board: Optional[list[list[int]]] = None

    def reset(self) -> None:
        self._last_raw = None
        self._stable_count = 0
        self._confirmed_board = None

    def grid_to_screen(self, x: int, y: int) -> tuple[int, int]:
        """将棋盘格坐标 (x, y) 转换为屏幕像素坐标。"""
        n = self.cfg.board_size
        dx = (self.region.x2 - self.region.x1) / (n - 1)
        dy = (self.region.y2 - self.region.y1) / (n - 1)
        sx = int(round(self.region.x1 + x * dx))
        sy = int(round(self.region.y1 + y * dy))
        return sx, sy

    def _grab_board_rgb_background(self, req_pad: int) -> Optional[tuple[np.ndarray, int]]:
        """使用 PrintWindow 后台截取已绑定窗口并裁出带 pad 的棋盘区域。"""
        hwnd = int(getattr(self.region, "window_hwnd", 0) or 0)
        if hwnd <= 0:
            return None
        try:
            from . import window_binder

            win_rgb = window_binder.capture_window_rgb(hwnd)
        except Exception:
            return None
        if win_rgb is None or win_rgb.ndim != 3:
            return None

        h, w, _ = win_rgb.shape
        rx1 = int(getattr(self.region, "rel_x1", 0))
        ry1 = int(getattr(self.region, "rel_y1", 0))
        rx2 = int(getattr(self.region, "rel_x2", 0))
        ry2 = int(getattr(self.region, "rel_y2", 0))
        if rx2 <= rx1 or ry2 <= ry1:
            return None

        # 计算对称可裁剪 pad；若靠近窗口边缘不足 req_pad，用边缘复制补齐
        x0 = rx1 - req_pad
        y0 = ry1 - req_pad
        x1 = rx2 + req_pad
        y1 = ry2 + req_pad

        pad_left = max(0, -x0)
        pad_top = max(0, -y0)
        pad_right = max(0, x1 - w)
        pad_bottom = max(0, y1 - h)

        cx0, cy0 = max(0, x0), max(0, y0)
        cx1, cy1 = min(w, x1), min(h, y1)
        if cx1 <= cx0 or cy1 <= cy0:
            return None

        crop = win_rgb[cy0:cy1, cx0:cx1]
        if pad_left or pad_top or pad_right or pad_bottom:
            crop = cv2.copyMakeBorder(
                crop,
                pad_top,
                pad_bottom,
                pad_left,
                pad_right,
                cv2.BORDER_REPLICATE,
            )
        return crop, req_pad

    def scan_once(self, with_annotated: bool = False) -> BoardScanResult:
        """执行一次单帧截屏与棋盘识别。"""
        if not self.region.is_valid:
            raise ValueError("棋盘区域尚未标定")

        width_span = self.region.x2 - self.region.x1
        height_span = self.region.y2 - self.region.y1
        step_est = min(width_span, height_span) / max(1, self.cfg.board_size - 1)
        if self.cfg.mode == "smart":
            req_pad = max(12, self.cfg.patch_radius + 6, int(round(step_est * 0.52)))
        else:
            req_pad = max(12, self.cfg.patch_radius + 6)

        rgb: Optional[np.ndarray] = None
        pad = req_pad
        if self.use_background:
            bg_res = self._grab_board_rgb_background(req_pad)
            if bg_res is not None:
                rgb, pad = bg_res

        if rgb is None:
            rgb = grab_screen_rgb(
                left=self.region.x1 - req_pad,
                top=self.region.y1 - req_pad,
                width=width_span + 2 * req_pad,
                height=height_span + 2 * req_pad,
            )
            # 兼容单元测试中 mock grab_screen_rgb 返回固定 pad 图像的情况
            actual_pad = int(round(max(0.0, (rgb.shape[1] - width_span) / 2.0)))
            pad = actual_pad if (abs(actual_pad - req_pad) > 1 and rgb.shape[1] >= width_span) else req_pad

        return recognize_board_from_image(
            rgb,
            pad,
            width_span,
            height_span,
            self.cfg,
            with_annotated=with_annotated,
        )

    def scan_stable(self, with_annotated: bool = False) -> tuple[Optional[BoardScanResult], bool]:
        """带多帧防抖的扫描。

        返回 (scan_result, is_stable)：
        只有连续 stable_frames 帧识别完全一致且未被遮挡时，is_stable 才为 True。
        """
        result = self.scan_once(with_annotated=with_annotated)
        if result.occluded:
            # 遮挡期间不刷新防抖确认状态，等待遮挡解除
            return result, False

        if self._last_raw == result.board:
            self._stable_count += 1
        else:
            self._last_raw = [row[:] for row in result.board]
            self._stable_count = 1

        is_stable = self._stable_count >= max(1, self.cfg.stable_frames)
        if is_stable:
            self._confirmed_board = [row[:] for row in result.board]
        return result, is_stable
