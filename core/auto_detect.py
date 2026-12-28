"""视觉自动辅助工具：自动棋盘网格检测与亮度阈值自适应校准。

提供两个核心能力：
1. auto_detect_board_region:
   基于 OpenCV 边缘检测与霍夫直线变换，从包含五子棋盘的 RGB 截图中
   自动推断棋盘左上角与右下角交叉点区域 (x1, y1, x2, y2)。
2. auto_calibrate_thresholds:
   分析棋盘全部交叉点的亮度直方图与分位数分布，自动推荐安全可靠的
   (black_luma_max, white_luma_min) 识别阈值。
"""

from __future__ import annotations

from typing import Optional

import cv2
import numpy as np


# 亮度阈值安全边界常量
MIN_BLACK_LUMA_MAX = 25
MAX_BLACK_LUMA_MAX = 115
MIN_WHITE_LUMA_MIN = 150
MAX_WHITE_LUMA_MIN = 245
MIN_THRESHOLD_GAP = 45
DEFAULT_THRESHOLDS = (85, 185)


def _to_gray_uint8(rgb_img: np.ndarray) -> Optional[np.ndarray]:
    """将输入图像安全转换为二维 uint8 灰度图。"""
    if rgb_img is None or not isinstance(rgb_img, np.ndarray):
        return None
    if rgb_img.size == 0 or rgb_img.ndim not in (2, 3):
        return None

    img = rgb_img
    if img.dtype != np.uint8:
        img = np.clip(img, 0, 255).astype(np.uint8)

    if img.ndim == 2:
        return img
    if img.shape[2] == 3:
        return cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    if img.shape[2] == 4:
        return cv2.cvtColor(img, cv2.COLOR_RGBA2GRAY)
    return None


def _cluster_line_coords(
    coords: list[tuple[float, float]],
    merge_dist: float = 4.0,
) -> list[tuple[float, float]]:
    """将相近的直线坐标合并为加权中心。

    Args:
        coords: [(coord, weight), ...] 列表，其中 weight 通常为线段长度。
        merge_dist: 同簇内相邻坐标的最大间距（像素）。

    Returns:
        按坐标升序排列的 [(weighted_center, total_weight), ...]。
    """
    if not coords:
        return []

    sorted_items = sorted(coords, key=lambda item: item[0])
    clusters: list[tuple[float, float]] = []

    cur_sum = sorted_items[0][0] * sorted_items[0][1]
    cur_weight = sorted_items[0][1]
    cur_last = sorted_items[0][0]

    for pos, weight in sorted_items[1:]:
        if pos - cur_last <= merge_dist:
            cur_sum += pos * weight
            cur_weight += weight
            cur_last = pos
        else:
            clusters.append((cur_sum / cur_weight, cur_weight))
            cur_sum = pos * weight
            cur_weight = weight
            cur_last = pos

    clusters.append((cur_sum / cur_weight, cur_weight))
    return clusters


def _extract_hough_axes(
    gray: np.ndarray,
    edges: np.ndarray,
    min_line_len: int,
    max_line_gap: int,
) -> tuple[list[tuple[float, float, float, float]], list[tuple[float, float, float, float]]]:
    """用概率霍夫变换提取近似水平与近似垂直线段。

    返回:
        horiz_segs: [(y_mid, x_start, x_end, length), ...]
        vert_segs:  [(x_mid, y_start, y_end, length), ...]
    """
    threshold = max(25, int(min_line_len * 0.45))
    raw_lines = cv2.HoughLinesP(
        edges,
        rho=1,
        theta=np.pi / 180.0,
        threshold=threshold,
        minLineLength=min_line_len,
        maxLineGap=max_line_gap,
    )
    if raw_lines is None:
        return [], []

    horiz_segs: list[tuple[float, float, float, float]] = []
    vert_segs: list[tuple[float, float, float, float]] = []

    # 兼容 OpenCV 4.x (N, 1, 4) 与 OpenCV 5.x (N, 4) 输出形状
    lines_arr = np.asarray(raw_lines).reshape(-1, 4)

    # 允许的最大偏斜角约 2.5 度
    max_tan = 0.045
    for row in lines_arr:
        x1, y1, x2, y2 = float(row[0]), float(row[1]), float(row[2]), float(row[3])
        dx = abs(x2 - x1)
        dy = abs(y2 - y1)
        length = float(np.hypot(dx, dy))
        if length < min_line_len:
            continue
        if dx > 0 and dy / dx <= max_tan:
            horiz_segs.append(((y1 + y2) * 0.5, min(x1, x2), max(x1, x2), length))
        elif dy > 0 and dx / dy <= max_tan:
            vert_segs.append(((x1 + x2) * 0.5, min(y1, y2), max(y1, y2), length))

    return horiz_segs, vert_segs


def _candidate_steps(
    positions: list[float],
    dim: int,
    board_size: int,
) -> list[float]:
    """从一维聚类坐标的相邻差值中提取候选网格间距（像素）。"""
    spans = board_size - 1
    min_step = max(7.0, 100.0 / spans)
    max_step = (dim - 1.0) / spans
    if min_step > max_step or len(positions) < 3:
        return []

    diffs: list[float] = []
    n = len(positions)
    for i in range(n - 1):
        d1 = positions[i + 1] - positions[i]
        if min_step <= d1 <= max_step:
            diffs.append(d1)
        elif min_step <= d1 * 0.5 <= max_step:
            # 容忍中间有一条线被棋子遮挡而漏检
            diffs.append(d1 * 0.5)
        if i + 2 < n:
            d2 = (positions[i + 2] - positions[i]) * 0.5
            if min_step <= d2 <= max_step:
                diffs.append(d2)

    if not diffs:
        return []

    diffs.sort()
    groups: list[list[float]] = [[diffs[0]]]
    for d in diffs[1:]:
        ref = groups[-1][-1]
        if abs(d - ref) <= max(1.8, ref * 0.06):
            groups[-1].append(d)
        else:
            groups.append([d])

    # 按频次降序取前几个代表性步长
    groups.sort(key=len, reverse=True)
    steps: list[float] = []
    for grp in groups[:8]:
        med = float(np.median(grp))
        if all(abs(med - s) > max(1.5, med * 0.04) for s in steps):
            steps.append(med)
    return steps


def _find_1d_grid_candidates(
    clusters: list[tuple[float, float]],
    dim: int,
    board_size: int,
    max_candidates: int = 8,
) -> list[tuple[float, float, int, float]]:
    """在一维聚类坐标中搜索最符合等间距 board_size 条线的网格候选。

    返回列表元素为 (start, step, matched_count, score)。
    """
    if len(clusters) < max(5, board_size // 2):
        return []

    positions = [c[0] for c in clusters]
    weights = [c[1] for c in clusters]
    steps = _candidate_steps(positions, dim, board_size)
    if not steps:
        return []

    spans = board_size - 1
    min_required = max(6, int(round(board_size * 0.6)))
    raw_candidates: list[tuple[float, float, int, float]] = []

    for step in steps:
        tol = max(2.2, step * 0.22)
        seen_starts: list[float] = []
        for idx_p, pos in enumerate(positions):
            # 将当前位置作为网格中的第 k 条线反推起点
            for k in range(board_size):
                start = pos - k * step
                end = start + spans * step
                if start < -2.0 or end > dim + 1.0:
                    continue
                if any(abs(start - s) <= max(2.0, step * 0.15) for s in seen_starts):
                    continue
                seen_starts.append(start)

                matched_ks: list[int] = []
                matched_ps: list[float] = []
                matched_ws: list[float] = []
                used_k: dict[int, tuple[float, float, float]] = {}

                for p, w in zip(positions, weights):
                    kf = (p - start) / step
                    ki = int(round(kf))
                    if 0 <= ki < board_size:
                        err = abs(p - (start + ki * step))
                        if err <= tol:
                            prev = used_k.get(ki)
                            if prev is None or err < prev[0]:
                                used_k[ki] = (err, p, w)

                if len(used_k) < min_required:
                    continue

                for ki, (_, p, w) in used_k.items():
                    matched_ks.append(ki)
                    matched_ps.append(p)
                    matched_ws.append(w)

                # 加权线性拟合精修 start 和 step
                ks_arr = np.array(matched_ks, dtype=np.float64)
                ps_arr = np.array(matched_ps, dtype=np.float64)
                ws_arr = np.sqrt(np.maximum(np.array(matched_ws, dtype=np.float64), 1.0))
                if len(np.unique(ks_arr)) < 2:
                    continue

                fit_step, fit_start = np.polyfit(ks_arr, ps_arr, 1, w=ws_arr)
                fit_end = fit_start + spans * fit_step
                if fit_start < 0.0 or fit_end > dim - 1.0:
                    continue
                if fit_step * spans < 100.0:
                    continue

                residuals = np.abs(ps_arr - (fit_start + ks_arr * fit_step))
                mean_err = float(np.mean(residuals))
                if mean_err > max(2.5, fit_step * 0.12):
                    continue

                # 端点覆盖奖励，避免整体偏移一格
                endpoint_bonus = (1.0 if 0 in used_k else 0.0) + (
                    1.0 if (board_size - 1) in used_k else 0.0
                )
                coverage = len(used_k) / float(board_size)
                score = (
                    coverage * 100.0
                    + endpoint_bonus * 8.0
                    - mean_err * 6.0
                    + min(15.0, float(np.sum(matched_ws)) / max(1.0, dim * 2.0))
                )
                raw_candidates.append((float(fit_start), float(fit_step), len(used_k), score))

    if not raw_candidates:
        return []

    # 去重后按得分降序保留前 max_candidates 个
    raw_candidates.sort(key=lambda item: item[3], reverse=True)
    deduped: list[tuple[float, float, int, float]] = []
    for cand in raw_candidates:
        s0, st0, _, _ = cand
        if all(
            abs(s0 - s1) > max(3.0, st0 * 0.2) or abs(st0 - st1) > max(1.5, st0 * 0.05)
            for s1, st1, _, _ in deduped
        ):
            deduped.append(cand)
            if len(deduped) >= max_candidates:
                break
    return deduped


def _score_2d_grid(
    grad_x: np.ndarray,
    grad_y: np.ndarray,
    x1: float,
    step_x: float,
    y1: float,
    step_y: float,
    board_size: int,
) -> tuple[bool, float]:
    """用二维方向梯度对比校验网格真实性（排除纯色、噪点与误检外框）。

    对于真正的五子棋网格：
    - 水平网格线位置在 [x1, x2] 上的垂直梯度 grad_y 应显著高于格子中线位置；
    - 垂直网格线位置在 [y1, y2] 上的水平梯度 grad_x 应显著高于格子中线位置；
    - 绝大多数网格线都应存在可观测的边缘响应。
    """
    h, w = grad_x.shape
    spans = board_size - 1
    x2 = x1 + spans * step_x
    y2 = y1 + spans * step_y

    ix1, ix2 = int(round(x1)), int(round(x2))
    iy1, iy2 = int(round(y1)), int(round(y2))
    if ix1 < 0 or iy1 < 0 or ix2 >= w or iy2 >= h:
        return False, -1.0
    if ix2 - ix1 < 100 or iy2 - iy1 < 100:
        return False, -1.0

    # 水平线的梯度特征（沿 y_k 在 [ix1, ix2] 取 ±1 像素局部最大值）
    h_line_strengths: list[float] = []
    h_mid_strengths: list[float] = []
    for k in range(board_size):
        yk = int(round(y1 + k * step_y))
        ya, yb = max(0, yk - 1), min(h, yk + 2)
        strip = grad_y[ya:yb, ix1 : ix2 + 1]
        if strip.size == 0:
            return False, -1.0
        # 每列取局部最大，能抵抗 1px 亚像素偏移
        col_max = strip.max(axis=0)
        h_line_strengths.append(float(np.mean(col_max)))

        if k < spans:
            ym = int(round(y1 + (k + 0.5) * step_y))
            ma, mb = max(0, ym - 1), min(h, ym + 2)
            mstrip = grad_y[ma:mb, ix1 : ix2 + 1]
            if mstrip.size > 0:
                h_mid_strengths.append(float(np.mean(mstrip.max(axis=0))))

    # 垂直线的梯度特征（沿 x_k 在 [iy1, iy2] 取 ±1 像素局部最大值）
    v_line_strengths: list[float] = []
    v_mid_strengths: list[float] = []
    for k in range(board_size):
        xk = int(round(x1 + k * step_x))
        xa, xb = max(0, xk - 1), min(w, xk + 2)
        strip = grad_x[iy1 : iy2 + 1, xa:xb]
        if strip.size == 0:
            return False, -1.0
        row_max = strip.max(axis=1)
        v_line_strengths.append(float(np.mean(row_max)))

        if k < spans:
            xm = int(round(x1 + (k + 0.5) * step_x))
            ma, mb = max(0, xm - 1), min(w, xm + 2)
            mstrip = grad_x[iy1 : iy2 + 1, ma:mb]
            if mstrip.size > 0:
                v_mid_strengths.append(float(np.mean(mstrip.max(axis=1))))

    h_line_med = float(np.median(h_line_strengths))
    v_line_med = float(np.median(v_line_strengths))
    h_mid_med = float(np.median(h_mid_strengths)) if h_mid_strengths else 1.0
    v_mid_med = float(np.median(v_mid_strengths)) if v_mid_strengths else 1.0

    # 网格线必须有足够绝对强度，避免在纯色/极微弱噪点图上误触发
    min_abs_grad = 10.0
    if h_line_med < min_abs_grad or v_line_med < min_abs_grad:
        return False, -1.0

    # 网格线响应必须明显高于格子内部中线响应（拒绝随机噪点/纹理图）
    h_ratio = h_line_med / (h_mid_med + 1.5)
    v_ratio = v_line_med / (v_mid_med + 1.5)
    if h_ratio < 1.35 or v_ratio < 1.35:
        return False, -1.0

    # 检查每条线（尤其是首尾边界线）是否真实存在
    h_active = sum(1 for v in h_line_strengths if v >= max(min_abs_grad * 0.7, h_mid_med * 1.15))
    v_active = sum(1 for v in v_line_strengths if v >= max(min_abs_grad * 0.7, v_mid_med * 1.15))
    min_active = max(6, int(round(board_size * 0.75)))
    if h_active < min_active or v_active < min_active:
        return False, -1.0

    # 首尾边界线校验：防止整体向空白外边距偏移一格
    border_floor_h = max(min_abs_grad * 0.65, h_line_med * 0.35)
    border_floor_v = max(min_abs_grad * 0.65, v_line_med * 0.35)
    if (
        h_line_strengths[0] < border_floor_h
        or h_line_strengths[-1] < border_floor_h
        or v_line_strengths[0] < border_floor_v
        or v_line_strengths[-1] < border_floor_v
    ):
        return False, -1.0

    # 额外检查首尾两行/两列单元格内是否真有正交网格线穿过（排除恰好间隔1格的装饰外框）
    def _strip_ortho_ok(y_a: int, y_b: int, x_lines: list[int]) -> bool:
        if y_b <= y_a + 2:
            return False
        vals = []
        for xk in x_lines:
            xa, xb = max(0, xk - 1), min(w, xk + 2)
            sub = grad_x[y_a:y_b, xa:xb]
            if sub.size > 0:
                vals.append(float(np.mean(sub.max(axis=1))))
        return bool(vals) and float(np.median(vals)) >= border_floor_v

    def _col_ortho_ok(x_a: int, x_b: int, y_lines: list[int]) -> bool:
        if x_b <= x_a + 2:
            return False
        vals = []
        for yk in y_lines:
            ya, yb = max(0, yk - 1), min(h, yk + 2)
            sub = grad_y[ya:yb, x_a:x_b]
            if sub.size > 0:
                vals.append(float(np.mean(sub.max(axis=0))))
        return bool(vals) and float(np.median(vals)) >= border_floor_h

    inner_xs = [int(round(x1 + k * step_x)) for k in range(1, board_size - 1)]
    inner_ys = [int(round(y1 + k * step_y)) for k in range(1, board_size - 1)]
    top_cell_ok = _strip_ortho_ok(iy1 + 1, int(round(y1 + step_y)) - 1, inner_xs)
    bot_cell_ok = _strip_ortho_ok(int(round(y2 - step_y)) + 1, iy2 - 1, inner_xs)
    left_cell_ok = _col_ortho_ok(ix1 + 1, int(round(x1 + step_x)) - 1, inner_ys)
    right_cell_ok = _col_ortho_ok(int(round(x2 - step_x)) + 1, ix2 - 1, inner_ys)

    cell_bonus = sum([top_cell_ok, bot_cell_ok, left_cell_ok, right_cell_ok]) * 12.0
    aspect_penalty = abs(step_x - step_y) / max(step_x, step_y) * 40.0
    score = (
        min(h_ratio, 10.0) * 10.0
        + min(v_ratio, 10.0) * 10.0
        + (h_active + v_active) * 2.0
        + cell_bonus
        - aspect_penalty
    )
    return True, float(score)


def _refine_grid_bounds(
    grad_x: np.ndarray,
    grad_y: np.ndarray,
    x1: float,
    step_x: float,
    y1: float,
    step_y: float,
    board_size: int,
) -> tuple[int, int, int, int]:
    """基于二维梯度峰值微调 (x1, y1, x2, y2)，消除 Canny 双边缘带来的 ±1px 偏差。"""
    h, w = grad_x.shape
    spans = board_size - 1
    ix1 = max(0, int(round(x1)))
    ix2 = min(w - 1, int(round(x1 + spans * step_x)))
    iy1 = max(0, int(round(y1)))
    iy2 = min(h - 1, int(round(y1 + spans * step_y)))

    search_r = max(2, min(4, int(round(min(step_x, step_y) * 0.15))))

    # 在棋盘区域内对每条网格线寻找一维梯度投影质心
    y_profile = grad_y[:, ix1 : ix2 + 1].mean(axis=1)
    x_profile = grad_x[iy1 : iy2 + 1, :].mean(axis=0)

    def _fit_axis(profile: np.ndarray, start: float, step: float, limit: int) -> tuple[float, float]:
        ks: list[int] = []
        centers: list[float] = []
        weights: list[float] = []
        for k in range(board_size):
            est = int(round(start + k * step))
            lo = max(0, est - search_r)
            hi = min(limit, est + search_r + 1)
            win = profile[lo:hi]
            if win.size == 0:
                continue
            peak = float(win.max())
            if peak <= 5.0:
                continue
            # 仅用高于峰值 50% 的点算质心，使双边缘精确落在线中心
            mask = win >= peak * 0.5
            idxs = np.arange(lo, hi, dtype=np.float64)[mask]
            vals = win[mask]
            center = float(np.sum(idxs * vals) / np.sum(vals))
            ks.append(k)
            centers.append(center)
            weights.append(peak)

        if len(ks) >= max(4, board_size // 2):
            fit_step, fit_start = np.polyfit(
                np.array(ks, dtype=np.float64),
                np.array(centers, dtype=np.float64),
                1,
                w=np.array(weights, dtype=np.float64),
            )
            return float(fit_start), float(fit_step)
        return start, step

    rx1, rstep_x = _fit_axis(x_profile, x1, step_x, w)
    ry1, rstep_y = _fit_axis(y_profile, y1, step_y, h)

    fx1 = int(np.clip(round(rx1), 0, w - 1))
    fy1 = int(np.clip(round(ry1), 0, h - 1))
    fx2 = int(np.clip(round(rx1 + spans * rstep_x), 0, w - 1))
    fy2 = int(np.clip(round(ry1 + spans * rstep_y), 0, h - 1))
    return fx1, fy1, fx2, fy2


def auto_detect_board_region(
    rgb_img: np.ndarray,
    board_size: int = 15,
) -> Optional[tuple[int, int, int, int]]:
    """基于 OpenCV 边缘/霍夫直线检测，自动推断五子棋盘交叉点区域 (x1, y1, x2, y2)。

    Args:
        rgb_img: 包含棋盘的 RGB 图像，形状为 (H, W, 3)。
        board_size: 棋盘路数，默认 15。

    Returns:
        成功时返回 (x1, y1, x2, y2)，对应棋盘左上角与右下角交叉点坐标；
        若图像中不存在明显的规则网格，返回 None。
    """
    if board_size < 2:
        return None

    gray = _to_gray_uint8(rgb_img)
    if gray is None:
        return None

    h, w = gray.shape
    if h < 100 or w < 100:
        return None

    # 计算方向梯度图（用于 2D 网格真伪校验与亚像素中心精修）
    grad_x = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3))
    grad_y = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))

    min_dim = min(h, w)
    min_line_len = max(35, int(min_dim * 0.14))
    max_line_gap = max(12, int(min_dim * 0.06))

    # 依次尝试常规阈值与低对比度阈值（兼容深色/绿色低对比度棋盘）
    canny_configs = [(40, 120), (18, 60)]
    best_result: Optional[tuple[float, float, float, float, float]] = None

    for low_t, high_t in canny_configs:
        edges = cv2.Canny(gray, low_t, high_t, apertureSize=3)
        horiz_segs, vert_segs = _extract_hough_axes(gray, edges, min_line_len, max_line_gap)
        if len(horiz_segs) < max(5, board_size // 2) or len(vert_segs) < max(5, board_size // 2):
            continue

        y_clusters = _cluster_line_coords([(s[0], s[3]) for s in horiz_segs], merge_dist=4.0)
        x_clusters = _cluster_line_coords([(s[0], s[3]) for s in vert_segs], merge_dist=4.0)

        y_cands = _find_1d_grid_candidates(y_clusters, h, board_size)
        x_cands = _find_1d_grid_candidates(x_clusters, w, board_size)
        if not y_cands or not x_cands:
            continue

        for x1, step_x, _, x_score in x_cands:
            for y1, step_y, _, y_score in y_cands:
                # 五子棋格子接近正方形，过滤长宽比明显异常的组合
                ratio = step_x / step_y if step_y > 0 else 0.0
                if not (0.85 <= ratio <= 1.18):
                    continue

                ok, score_2d = _score_2d_grid(
                    grad_x, grad_y, x1, step_x, y1, step_y, board_size
                )
                if not ok:
                    continue

                total_score = score_2d + 0.25 * (x_score + y_score)
                if best_result is None or total_score > best_result[0]:
                    best_result = (total_score, x1, step_x, y1, step_y)

        # 若高阈值已经稳定检出高置信度棋盘，直接采用，避免低阈值引入额外噪点
        if best_result is not None:
            break

    if best_result is None:
        return None

    _, x1, step_x, y1, step_y = best_result
    fx1, fy1, fx2, fy2 = _refine_grid_bounds(
        grad_x, grad_y, x1, step_x, y1, step_y, board_size
    )
    if fx2 - fx1 < 100 or fy2 - fy1 < 100:
        return None
    return (fx1, fy1, fx2, fy2)


def _sample_intersection_lumas(
    rgb_img: np.ndarray,
    pad: int,
    width_span: float,
    height_span: float,
    board_size: int,
    patch_radius: int,
) -> Optional[np.ndarray]:
    """按与 core.vision.recognize_board_from_image 一致的方式采样全部交叉点平均亮度。"""
    if board_size < 2 or width_span <= 0 or height_span <= 0:
        return None

    gray = _to_gray_uint8(rgb_img)
    if gray is None:
        return None

    h, w = gray.shape
    dx = width_span / (board_size - 1)
    dy = height_span / (board_size - 1)
    r = max(1, int(patch_radius))

    lumas = np.empty(board_size * board_size, dtype=np.float64)
    idx = 0
    for row in range(board_size):
        py = int(round(pad + row * dy))
        y0, y1 = max(0, py - r), min(h, py + r + 1)
        for col in range(board_size):
            px = int(round(pad + col * dx))
            x0, x1 = max(0, px - r), min(w, px + r + 1)
            patch = gray[y0:y1, x0:x1]
            lumas[idx] = float(patch.mean()) if patch.size > 0 else 128.0
            idx += 1
    return lumas


def _enforce_threshold_bounds(black_max: float, white_min: float) -> tuple[int, int]:
    """将推荐阈值约束在安全范围内，确保 black<=115, white>=150, white-black>=45。"""
    b = int(round(np.clip(black_max, MIN_BLACK_LUMA_MAX, MAX_BLACK_LUMA_MAX)))
    w = int(round(np.clip(white_min, MIN_WHITE_LUMA_MIN, MAX_WHITE_LUMA_MIN)))

    if w - b < MIN_THRESHOLD_GAP:
        deficit = MIN_THRESHOLD_GAP - (w - b)
        # 优先对称拉开间距，同时不越界
        shift_b = min(b - MIN_BLACK_LUMA_MAX, deficit // 2)
        b -= shift_b
        rem = deficit - shift_b
        shift_w = min(MAX_WHITE_LUMA_MIN - w, rem)
        w += shift_w
        rem -= shift_w
        if rem > 0:
            b = max(MIN_BLACK_LUMA_MAX, b - rem)

    return b, w


def auto_calibrate_thresholds(
    rgb_img: np.ndarray,
    pad: int,
    width_span: float,
    height_span: float,
    board_size: int = 15,
    patch_radius: int = 4,
) -> tuple[int, int]:
    """分析当前棋盘交叉点亮度分布，自动推荐 (black_luma_max, white_luma_min)。

    算法结合直方图主峰定位（识别空棋盘底色）与分位数聚类：
    - 若盘面上已有黑子/白子，则取对应棋子簇与空棋盘簇之间的最优分界点；
    - 若盘面为空或缺少某一方棋子，则基于空棋盘亮度分位数留出安全余量推算；
    - 最终严格保证 black_luma_max <= 115、white_luma_min >= 150、
      且 white_luma_min - black_luma_max >= 45。

    Args:
        rgb_img: 包含棋盘（含四周 pad 边距）的 RGB 图像。
        pad: 图像边距像素，与 recognize_board_from_image 参数一致。
        width_span: 棋盘左上到右上交叉点的像素跨度 (x2 - x1)。
        height_span: 棋盘左上到左下交叉点的像素跨度 (y2 - y1)。
        board_size: 棋盘路数，默认 15。
        patch_radius: 交叉点采样半径，默认 4。

    Returns:
        (black_luma_max, white_luma_min) 整数元组。
    """
    lumas = _sample_intersection_lumas(
        rgb_img=rgb_img,
        pad=pad,
        width_span=width_span,
        height_span=height_span,
        board_size=board_size,
        patch_radius=patch_radius,
    )
    if lumas is None or lumas.size == 0:
        return DEFAULT_THRESHOLDS

    # 1. 通过平滑直方图寻找主峰（空棋盘通常占据绝大多数交叉点）
    hist, bin_edges = np.histogram(lumas, bins=32, range=(0.0, 256.0))
    kernel = np.array([0.25, 0.5, 0.25], dtype=np.float64)
    smooth_hist = np.convolve(hist.astype(np.float64), kernel, mode="same")
    peak_bin = int(np.argmax(smooth_hist))
    empty_center = float(0.5 * (bin_edges[peak_bin] + bin_edges[peak_bin + 1]))

    # 使用主峰附近样本估算空棋盘的精细中心与自然波动范围
    near_peak = lumas[np.abs(lumas - empty_center) <= 28.0]
    if near_peak.size >= max(5, lumas.size // 10):
        empty_center = float(np.median(near_peak))
        mad = float(np.median(np.abs(near_peak - empty_center)))
        half_band = max(16.0, min(32.0, 3.0 * 1.4826 * mad))
        empty_vals = lumas[np.abs(lumas - empty_center) <= half_band]
    else:
        empty_vals = lumas

    if empty_vals.size == 0:
        empty_vals = lumas

    empty_lo = float(np.percentile(empty_vals, 5))
    empty_hi = float(np.percentile(empty_vals, 95))

    # 2. 检测黑子簇（明显暗于空棋盘底色且低于黑子合理上限，避免把星位圆点误当成黑子）
    black_cutoff = min(empty_lo - 22.0, empty_center - 30.0, 95.0)
    black_vals = lumas[lumas < black_cutoff]
    non_black = lumas[lumas >= black_cutoff]
    # 取非黑子样本的低分位（涵盖星位等偏暗空交叉点），防止阈值越过星位亮度
    non_black_floor = (
        min(empty_lo, float(np.percentile(non_black, 1)))
        if non_black.size > 0
        else empty_lo
    )
    if black_vals.size > 0:
        black_top = (
            float(np.percentile(black_vals, 90))
            if black_vals.size >= 4
            else float(black_vals.max())
        )
        black_luma_max = 0.5 * (black_top + non_black_floor)
    else:
        # 盘面暂无黑子时，以典型黑子亮度 (~30) 与非黑子下界取中点
        black_luma_max = 0.5 * (30.0 + non_black_floor)

    # 3. 检测白子簇（明显亮于空棋盘底色的交叉点）
    white_cutoff = max(empty_hi + 20.0, empty_center + 28.0, 165.0)
    white_vals = lumas[lumas > white_cutoff]
    non_white = lumas[lumas <= white_cutoff]
    non_white_ceil = (
        max(empty_hi, float(np.percentile(non_white, 99)))
        if non_white.size > 0
        else empty_hi
    )
    if white_vals.size > 0:
        white_bot = (
            float(np.percentile(white_vals, 10))
            if white_vals.size >= 4
            else float(white_vals.min())
        )
        white_luma_min = 0.5 * (non_white_ceil + white_bot)
    else:
        # 盘面暂无白子时，以非白子上界与典型白子亮度 (~235) 取中点
        white_luma_min = 0.5 * (non_white_ceil + 235.0)

    return _enforce_threshold_bounds(black_luma_max, white_luma_min)
