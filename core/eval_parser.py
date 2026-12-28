"""引擎局面评估解析与黑方视角胜率归一化模块。

支持解析：
- 外接 Gomocup / Rapfi 引擎输出（如 ``MESSAGE Speed 359K | Depth 19-33 | Eval 563 | Node 277K``、
  ``Eval +M3``、``Eval -M8``、``Eval +M29``、``ev +120`` 等）；
- 内置纯 Python 引擎（``BuiltinGomokuEngine``）的棋型启发分与杀棋分（如 ``SCORE_FIVE=10_000_000``、
  ``SCORE_LIVE_FOUR=1_000_000``）。

所有评估结果统一换算为 **黑方视角**：
- ``black_winrate``：普通局面经平滑 Sigmoid 映射至 ``[0.02, 0.98]``；
  黑必杀（``+M``）为 ``0.99``，白必杀（黑被杀 ``-M``）为 ``0.01``；
- ``mate_in``：黑方视角必杀步数（正数表示黑必杀，负数表示白必杀，``None`` 表示非必杀）；
- ``eval_text``：面向界面展示的简洁中文标签（如 ``黑 +M3``、``白 +M5``、``黑优 +5.6``、``白优 +3.2``、``均势``）。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional

from .engine_base import BLACK, WHITE, EngineMove

# 与 core/builtin_ai.py 对齐的棋型分值量纲
_BUILTIN_SCORE_FIVE = 10_000_000
_BUILTIN_SCORE_LIVE_FOUR = 1_000_000
_BUILTIN_SIGMOID_SCALE = 60_000.0
_BUILTIN_DISPLAY_DIVISOR = 20_000.0
_BUILTIN_EQUAL_THRESHOLD = 4_000

# Rapfi / Gomocup 评估量纲（约 +480 对应 ~78% 胜率，+563 对应 ~81.5% 胜率）
_RAPFI_SIGMOID_SCALE = 380.0
_RAPFI_DISPLAY_DIVISOR = 100.0
_RAPFI_EQUAL_THRESHOLD = 35

_WINRATE_NORMAL_MIN = 0.02
_WINRATE_NORMAL_MAX = 0.98
_WINRATE_MATE_BLACK = 0.99
_WINRATE_MATE_WHITE = 0.01

# 正则模式
_SPEED_RE = re.compile(
    r"\bSpeed\s+([0-9]+(?:\.[0-9]+)?\s*[KMGkmg]?(?:/s)?)",
    re.IGNORECASE,
)
_DEPTH_RE = re.compile(r"\bDepth\s+(\d+)(?:-(\d+))?", re.IGNORECASE)
_CN_DEPTH_RE = re.compile(r"深度\s*(\d+)")
_MATE_LABELED_RE = re.compile(
    r"\b(?:Eval|ev|score)\s*([+-])\s*M(\d+)?\b",
    re.IGNORECASE,
)
_MATE_BARE_RE = re.compile(r"(?:^|[\s|])([+-])M(\d+)\b", re.IGNORECASE)
_SCORE_LABELED_RE = re.compile(
    r"\b(?:Eval|ev|score)\s*([+-]?\d+)\b",
    re.IGNORECASE,
)
_GOMOCUP_HINT_RE = re.compile(
    r"\b(?:MESSAGE|Speed|Eval|Node|Gomocup)\b",
    re.IGNORECASE,
)
_BUILTIN_HINT_KEYWORDS = (
    "节点",
    "深度",
    "开局",
    "成五",
    "活四",
    "冲四",
    "活三",
    "双活三",
    "必杀",
    "必防",
    "VCF",
)


@dataclass
class EvalMetrics:
    """统一的黑方视角局面评估指标。"""

    black_winrate: float = 0.5
    eval_text: str = "均势"
    mate_in: Optional[int] = None
    depth: Optional[int] = None
    speed: str = ""
    raw_score: Optional[int] = None


def _sigmoid_winrate(score: float, scale: float) -> float:
    """将有符号分值经平滑 Sigmoid 映射至 [0.02, 0.98]。"""
    z = max(-40.0, min(40.0, float(score) / float(scale)))
    wr = 1.0 / (1.0 + math.exp(-z))
    return max(_WINRATE_NORMAL_MIN, min(_WINRATE_NORMAL_MAX, wr))


def _format_mate_text(black_mate: int) -> str:
    """格式化必杀标签（正数=黑必杀，负数=白必杀）。"""
    steps = abs(int(black_mate))
    side = "黑" if black_mate > 0 else "白"
    if steps <= 0:
        return f"{side}必胜"
    return f"{side} +M{steps}"


def _format_score_text(
    black_score: int,
    equal_threshold: int,
    divisor: float,
    overwhelming_threshold: Optional[int] = None,
) -> str:
    """将黑方视角分值格式化为简洁中文评估标签。"""
    abs_score = abs(black_score)
    if abs_score < equal_threshold:
        return "均势"
    side = "黑" if black_score > 0 else "白"
    if overwhelming_threshold is not None and abs_score >= overwhelming_threshold:
        return f"{side}胜势"
    val = abs_score / divisor
    if val < 0.1:
        return "均势"
    return f"{side}优 +{val:.1f}"


def _is_builtin_scale(info: str, score: int, has_labeled_eval: bool) -> bool:
    """判断数值评分属于内置 AI 量纲还是 Rapfi/Gomocup 量纲。"""
    if has_labeled_eval:
        return False
    if any(kw in info for kw in _BUILTIN_HINT_KEYWORDS):
        return True
    if _GOMOCUP_HINT_RE.search(info):
        return False
    return abs(score) >= 5_000


def parse_engine_eval(move: Optional[EngineMove], ai_color: int = BLACK) -> EvalMetrics:
    """解析引擎返回的 ``EngineMove``，统一输出黑方视角的 ``EvalMetrics``。

    Parameters
    ----------
    move:
        引擎返回的落子与评估对象；为 ``None`` 时返回默认均势指标。
    ai_color:
        当前计算方颜色（``BLACK=1`` 或 ``WHITE=2``）。当 ``ai_color == WHITE`` 时，
        引擎视角的正负分与杀棋符号会自动翻转到黑方视角。
    """
    if move is None:
        return EvalMetrics()

    info = (move.info or "").strip()
    sign = -1 if ai_color == WHITE else 1

    # 1. 提取搜索速度与深度
    speed = ""
    m_speed = _SPEED_RE.search(info)
    if m_speed:
        speed = m_speed.group(1).replace(" ", "")

    depth: Optional[int] = move.depth
    m_depth = _DEPTH_RE.search(info)
    if m_depth:
        depth = int(m_depth.group(1))
    elif depth is None:
        m_cn_depth = _CN_DEPTH_RE.search(info)
        if m_cn_depth:
            depth = int(m_cn_depth.group(1))

    # 2. 优先解析 Rapfi / Gomocup 必杀标记（Eval +M3 / Eval -M8 / +M29）
    m_mate = _MATE_LABELED_RE.search(info) or _MATE_BARE_RE.search(info)
    if m_mate:
        mate_sign = 1 if m_mate.group(1) == "+" else -1
        steps = int(m_mate.group(2)) if m_mate.group(2) else 1
        black_mate = sign * mate_sign * max(1, steps)
        black_wr = _WINRATE_MATE_BLACK if black_mate > 0 else _WINRATE_MATE_WHITE
        return EvalMetrics(
            black_winrate=black_wr,
            eval_text=_format_mate_text(black_mate),
            mate_in=black_mate,
            depth=depth,
            speed=speed,
            raw_score=move.score,
        )

    # 3. 解析文本中的数值 Eval / ev / score，未命中则回落至 move.score
    raw_score: Optional[int] = None
    has_labeled_eval = False
    m_score = _SCORE_LABELED_RE.search(info)
    if m_score:
        raw_score = int(m_score.group(1))
        has_labeled_eval = True
    elif move.score is not None:
        raw_score = int(move.score)

    if raw_score is None:
        return EvalMetrics(
            black_winrate=0.5,
            eval_text="均势",
            mate_in=None,
            depth=depth,
            speed=speed,
            raw_score=None,
        )

    black_score = sign * raw_score

    # 4. 区分内置 AI 量纲与 Rapfi/Gomocup 量纲并换算胜率
    if _is_builtin_scale(info, raw_score, has_labeled_eval):
        # 一步成五 / 必胜五连：按必杀 +M1 处理
        if abs(black_score) >= _BUILTIN_SCORE_FIVE - 500_000:
            black_mate = 1 if black_score > 0 else -1
            black_wr = _WINRATE_MATE_BLACK if black_mate > 0 else _WINRATE_MATE_WHITE
            return EvalMetrics(
                black_winrate=black_wr,
                eval_text=_format_mate_text(black_mate),
                mate_in=black_mate,
                depth=depth,
                speed=speed,
                raw_score=raw_score,
            )

        black_wr = _sigmoid_winrate(black_score, _BUILTIN_SIGMOID_SCALE)
        eval_text = _format_score_text(
            black_score,
            equal_threshold=_BUILTIN_EQUAL_THRESHOLD,
            divisor=_BUILTIN_DISPLAY_DIVISOR,
            overwhelming_threshold=int(_BUILTIN_SCORE_LIVE_FOUR * 0.8),
        )
        return EvalMetrics(
            black_winrate=black_wr,
            eval_text=eval_text,
            mate_in=None,
            depth=depth,
            speed=speed,
            raw_score=raw_score,
        )

    # Rapfi / Gomocup 常规数值评估
    black_wr = _sigmoid_winrate(black_score, _RAPFI_SIGMOID_SCALE)
    eval_text = _format_score_text(
        black_score,
        equal_threshold=_RAPFI_EQUAL_THRESHOLD,
        divisor=_RAPFI_DISPLAY_DIVISOR,
    )
    return EvalMetrics(
        black_winrate=black_wr,
        eval_text=eval_text,
        mate_in=None,
        depth=depth,
        speed=speed,
        raw_score=raw_score,
    )


__all__ = [
    "EvalMetrics",
    "parse_engine_eval",
]
