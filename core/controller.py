"""连线主控状态机：串联视觉识别、窗口跟随、AI 引擎计算与自动点击/辅助提示。"""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import pyautogui

from .builtin_ai import BuiltinGomokuEngine
from .config import AppConfig
from .engine_base import BLACK, EMPTY, WHITE, BaseEngine, EngineMove, check_winner
from .eval_parser import EvalMetrics, parse_engine_eval
from .game_record import GameRecord
from .gomocup_engine import GomocupEngine
from .vision import BoardScanResult, BoardVision, grab_screen_rgb

# 自动识别先手/后手模式常量
AUTO_COLOR = 0


def _classify_badge_patch(rgb: Any) -> int:
    """根据棋标小块 RGB 图像判断黑子(1)/白子(2)/不确定(0)。"""
    import cv2
    import numpy as np

    if rgb is None or getattr(rgb, "size", 0) == 0:
        return EMPTY
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32).ravel()
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    sat = hsv[:, :, 1].astype(np.float32).ravel()
    # 取低饱和度的 60% 像素避免彩色边框/文字干扰
    order = np.argsort(sat)
    take = max(4, int(len(sat) * 0.6))
    idx = order[:take]
    luma = float(gray[idx].mean())
    mean_sat = float(sat[idx].mean())
    if mean_sat <= 70.0 and luma <= 105.0:
        return BLACK
    if mean_sat <= 45.0 and luma >= 175.0:
        return WHITE
    return EMPTY


def detect_badge_color(
    x: int,
    y: int,
    radius: int = 5,
    top_hwnd: int = 0,
    rel_x: int = 0,
    rel_y: int = 0,
) -> int:
    """采样我方头像旁棋子徽标中心区域，判断本局我方执黑(1)、执白(2)或不确定(0)。

    若传入有效 top_hwnd 与相对坐标，优先从 PrintWindow 后台图采样（抗遮挡）。
    """
    try:
        if top_hwnd > 0 and (rel_x != 0 or rel_y != 0):
            from . import window_binder

            win_rgb = window_binder.capture_window_rgb(top_hwnd)
            if win_rgb is not None and win_rgb.ndim == 3:
                h, w, _ = win_rgb.shape
                y0, y1 = max(0, rel_y - radius), min(h, rel_y + radius + 1)
                x0, x1 = max(0, rel_x - radius), min(w, rel_x + radius + 1)
                if y1 > y0 and x1 > x0:
                    return _classify_badge_patch(win_rgb[y0:y1, x0:x1])

        size = radius * 2 + 1
        rgb = grab_screen_rgb(int(x) - radius, int(y) - radius, size, size)
        return _classify_badge_patch(rgb)
    except Exception:
        return EMPTY

# 开启 PyAutoGUI 左上角急停保护
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.02


@dataclass
class ControllerSnapshot:
    """推送给 UI 层的只读状态快照。"""
    running: bool
    status_text: str
    board: list[list[int]]
    black_count: int
    white_count: int
    recommended_move: Optional[EngineMove] = None
    last_played: Optional[tuple[int, int]] = None
    winner: int = EMPTY
    annotated_rgb: Optional[Any] = None
    occluded: bool = False
    resolved_ai_color: int = EMPTY
    black_winrate: float = 0.5
    eval_text: str = "均势"
    winrate_history: list[float] = field(default_factory=list)
    move_numbers: dict[tuple[int, int], int] = field(default_factory=dict)
    move_count: int = 0
    recommended_screen_pos: Optional[tuple[int, int]] = None


class ConnectorController:
    """负责后台轮询屏幕棋盘、窗口动态跟随、防抖确认、调用引擎并执行落子或提示。"""

    def __init__(
        self,
        config: AppConfig,
        on_snapshot: Optional[Callable[[ControllerSnapshot], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
    ):
        self.config = config
        self.on_snapshot = on_snapshot
        self.on_log = on_log

        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._engine: Optional[BaseEngine] = None
        self._vision: Optional[BoardVision] = None
        self._stop_event = threading.Event()

        # 避免对同一盘面重复计算或重复落子（支持未生效自动重试）
        self._last_computed_key: Optional[tuple] = None
        self._last_recommended: Optional[EngineMove] = None
        self._last_played: Optional[tuple[int, int]] = None
        self._last_click_time: float = 0.0
        self._retry_count: int = 0
        self._last_logged_status: str = ""
        self._last_stone_total: int = 0
        self._last_board: Optional[list[list[int]]] = None
        self._last_black_count: int = 0
        self._last_white_count: int = 0
        self._resolved_ai_color: int = EMPTY
        self._empty_since: float = 0.0
        self._probed_first_move: bool = False
        self._probe_click_time: float = 0.0
        self._board_size = config.vision.board_size

        # V3.0 棋谱追踪与胜率评估状态
        self._record_lock = threading.RLock()
        self._records_dir: Optional[Path] = None
        self._record: GameRecord = GameRecord(
            board_size=config.vision.board_size,
            rule=config.engine.rule,
        )
        self._record_archived: bool = False
        self._recorded_board: Optional[list[list[int]]] = None
        self._last_eval: EvalMetrics = EvalMetrics()
        self._pending_ai_eval: Optional[tuple[int, int, int, EvalMetrics, int]] = None

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def current_record(self) -> GameRecord:
        """只读访问当前对局棋谱记录。"""
        return self._record

    def _archive_record_if_needed(self, min_moves: int = 4) -> Optional[Path]:
        """若当前棋谱尚未归档且步数达标，自动保存 JSON 至 records/（每局仅归档一次）。"""
        with self._record_lock:
            if self._record_archived or len(self._record.moves) < min_moves:
                return None
            try:
                saved_path = self._record.save_json(self._records_dir)
                self._record_archived = True
                self._log(f"已自动归档棋谱 ({len(self._record.moves)} 手) -> {saved_path.name}")
                return saved_path
            except Exception as exc:
                self._log(f"棋谱自动归档失败（已跳过）: {exc}")
                return None

    def reset_record(self, archive: bool = True) -> None:
        """归档旧局（步数 >= 4）并重置为新的空白 GameRecord。"""
        with self._record_lock:
            if archive:
                self._archive_record_if_needed(min_moves=4)
            engine_name = self._engine.name if self._engine is not None else ""
            self._record = GameRecord(
                board_size=self.config.vision.board_size,
                engine_name=engine_name,
                rule=self.config.engine.rule,
            )
            self._record_archived = False
            self._recorded_board = None
            self._last_eval = EvalMetrics()
            self._pending_ai_eval = None

    def _sync_record_from_board(self, board: list[list[int]]) -> None:
        """通过与上一稳定盘面做差分，将新增棋子按先后手顺序写入当前 GameRecord。"""
        with self._record_lock:
            n = len(board)
            if self._record.board_size != n:
                self._record = GameRecord(
                    board_size=n,
                    engine_name=self._engine.name if self._engine is not None else "",
                    rule=self.config.engine.rule,
                )
                self._record_archived = False
                self._recorded_board = None

            if self._engine is not None and not self._record.engine_name:
                self._record.engine_name = self._engine.name

            # 若发生悔棋（末尾已记录的落子在当前稳定盘面上消失），温和回退末尾步数
            while self._record.moves:
                tail = self._record.moves[-1]
                if (
                    0 <= tail.y < n
                    and 0 <= tail.x < n
                    and board[tail.y][tail.x] == tail.color
                ):
                    break
                self._record.moves.pop()

            recorded_coords = {(m.x, m.y) for m in self._record.moves}
            prev = self._recorded_board

            new_blacks: list[tuple[int, int]] = []
            new_whites: list[tuple[int, int]] = []
            for y in range(n):
                row = board[y]
                prev_row = prev[y] if (prev is not None and y < len(prev)) else None
                for x in range(n):
                    val = row[x]
                    if val not in (BLACK, WHITE):
                        continue
                    prev_val = prev_row[x] if (prev_row is not None and x < len(prev_row)) else EMPTY
                    if prev_val == EMPTY and (x, y) not in recorded_coords:
                        if val == BLACK:
                            new_blacks.append((x, y))
                        else:
                            new_whites.append((x, y))

            if not new_blacks and not new_whites:
                self._recorded_board = [row[:] for row in board]
                return

            # 将我方刚刚计算并落下的棋子调整到同色队列合适位置
            pending = self._pending_ai_eval
            if pending is not None:
                px, py, pcolor, _pmetrics, _pelapsed = pending
                if pcolor == BLACK and (px, py) in new_blacks:
                    new_blacks.remove((px, py))
                    new_blacks.insert(0, (px, py))
                elif pcolor == WHITE and (px, py) in new_whites:
                    new_whites.remove((px, py))
                    new_whites.insert(0, (px, py))

            # 按黑白交替顺序归并新增棋子
            next_color = (
                BLACK
                if not self._record.moves
                else (WHITE if self._record.moves[-1].color == BLACK else BLACK)
            )
            ordered: list[tuple[int, int, int]] = []
            while new_blacks or new_whites:
                if next_color == BLACK:
                    if new_blacks:
                        bx, by = new_blacks.pop(0)
                        ordered.append((bx, by, BLACK))
                    elif new_whites:
                        wx, wy = new_whites.pop(0)
                        ordered.append((wx, wy, WHITE))
                    next_color = WHITE
                else:
                    if new_whites:
                        wx, wy = new_whites.pop(0)
                        ordered.append((wx, wy, WHITE))
                    elif new_blacks:
                        bx, by = new_blacks.pop(0)
                        ordered.append((bx, by, BLACK))
                    next_color = BLACK

            matched_pending = False
            for mx, my, mcolor in ordered:
                if (
                    pending is not None
                    and not matched_pending
                    and mx == pending[0]
                    and my == pending[1]
                    and mcolor == pending[2]
                ):
                    metrics = pending[3]
                    elapsed_ms = pending[4]
                    self._record.add_move(
                        x=mx,
                        y=my,
                        color=mcolor,
                        elapsed_ms=elapsed_ms,
                        black_winrate=metrics.black_winrate,
                        eval_text=metrics.eval_text,
                        depth=metrics.depth,
                    )
                    matched_pending = True
                else:
                    # 对手落子（或中途接管识别到的棋子）：自动记手号并延续当前胜率曲线
                    self._record.add_move(
                        x=mx,
                        y=my,
                        color=mcolor,
                        elapsed_ms=0,
                        black_winrate=self._last_eval.black_winrate,
                        eval_text="",
                        depth=None,
                    )

            if matched_pending or (
                pending is not None and any(c == pending[2] for _, _, c in ordered)
            ):
                self._pending_ai_eval = None

            self._recorded_board = [row[:] for row in board]

    def _compute_recommended_screen_pos(
        self,
        board: list[list[int]],
        occluded: bool,
        winner: int,
    ) -> Optional[tuple[int, int]]:
        """计算当前推荐落子的屏幕坐标，供 UI 驱动屏幕穿透提示圈。"""
        if (
            not self._running
            or occluded
            or winner != EMPTY
            or self._last_recommended is None
            or self._vision is None
        ):
            return None
        rx, ry = self._last_recommended.x, self._last_recommended.y
        if 0 <= ry < len(board) and 0 <= rx < len(board[ry]) and board[ry][rx] == EMPTY:
            try:
                return self._vision.grid_to_screen(rx, ry)
            except Exception:
                return None
        return None

    def _log(self, msg: str) -> None:
        if self.on_log:
            self.on_log(msg)

    def _emit(
        self,
        status_text: str,
        board: Optional[list[list[int]]] = None,
        black_count: int = 0,
        white_count: int = 0,
        winner: int = EMPTY,
        annotated_rgb: Optional[Any] = None,
        occluded: bool = False,
    ) -> None:
        if self.on_snapshot:
            n = self.config.vision.board_size
            b = board if board is not None else [[EMPTY] * n for _ in range(n)]
            active_color = (
                self._resolved_ai_color
                if self.config.action.ai_color == AUTO_COLOR
                else self.config.action.ai_color
            )
            with self._record_lock:
                move_count = len(self._record.moves)
                winrate_history = self._record.winrate_series()
                move_numbers = self._record.move_numbers_at_step(move_count)
                black_winrate = self._last_eval.black_winrate
                eval_text = self._last_eval.eval_text
            rec_screen_pos = self._compute_recommended_screen_pos(b, occluded, winner)
            self.on_snapshot(
                ControllerSnapshot(
                    running=self._running,
                    status_text=status_text,
                    board=b,
                    black_count=black_count,
                    white_count=white_count,
                    recommended_move=self._last_recommended,
                    last_played=self._last_played,
                    winner=winner,
                    annotated_rgb=annotated_rgb,
                    occluded=occluded,
                    resolved_ai_color=active_color,
                    black_winrate=black_winrate,
                    eval_text=eval_text,
                    winrate_history=winrate_history,
                    move_numbers=move_numbers,
                    move_count=move_count,
                    recommended_screen_pos=rec_screen_pos,
                )
            )

    def _create_engine(self) -> BaseEngine:
        ecfg = self.config.engine
        n = self.config.vision.board_size
        if ecfg.engine_type == "gomocup":
            if not ecfg.gomocup_path:
                raise ValueError("已选择外接 Gomocup 引擎，但尚未指定 .exe 文件路径")
            return GomocupEngine(
                exe_path=ecfg.gomocup_path,
                board_size=n,
                rule=ecfg.rule,
                timeout_ms=ecfg.think_time_ms,
            )
        return BuiltinGomokuEngine(board_size=n, max_depth=ecfg.builtin_depth)

    def _refresh_bound_region(self) -> tuple[bool, str]:
        """若已绑定目标窗口，动态同步棋盘屏幕坐标；窗口最小化/隐藏/关闭时返回 (False, 提示)。"""
        region = self.config.region
        hwnd = int(getattr(region, "window_hwnd", 0) or 0)
        if hwnd <= 0:
            return True, ""

        try:
            from . import window_binder
        except Exception:
            # window_binder 不可用时优雅降级为固定屏幕坐标
            return True, ""

        try:
            binding = window_binder.WindowBinding(
                hwnd=hwnd,
                title=str(getattr(region, "window_title", "") or ""),
                rel_x1=int(getattr(region, "rel_x1", 0)),
                rel_y1=int(getattr(region, "rel_y1", 0)),
                rel_x2=int(getattr(region, "rel_x2", 0)),
                rel_y2=int(getattr(region, "rel_y2", 0)),
            )
            coords, status = window_binder.resolve_bound_region(binding)
        except Exception:
            return True, ""

        if coords is None and str(status or "").lower() in ("closed", "invalid"):
            # 若小程序被重新打开导致 HWND 变更，尝试按原窗口标题自动重连
            title = str(getattr(region, "window_title", "") or "").strip()
            find_by_title = getattr(window_binder, "find_window_by_title", None)
            if title and callable(find_by_title):
                try:
                    new_hwnd = find_by_title(title)
                    if new_hwnd and new_hwnd != hwnd:
                        region.window_hwnd = int(new_hwnd)
                        binding.hwnd = int(new_hwnd)
                        coords, status = window_binder.resolve_bound_region(binding)
                        if coords is not None:
                            self._log(f"已自动重连窗口「{title}」(HWND={new_hwnd})")
                except Exception:
                    pass

        if coords is not None:
            nx1, ny1, nx2, ny2 = (int(v) for v in coords)
            if nx2 - nx1 >= 100 and ny2 - ny1 >= 100:
                region.x1 = nx1
                region.y1 = ny1
                region.x2 = nx2
                region.y2 = ny2
                return True, ""
            return False, "绑定窗口尺寸异常，暂停等待恢复..."

        status_key = str(status or "").lower()
        if status_key == "minimized":
            return False, "绑定窗口已最小化，暂停等待恢复..."
        if status_key == "hidden":
            return False, "绑定窗口已隐藏，暂停等待显示..."
        if status_key in ("closed", "invalid", "not_found"):
            return False, "绑定窗口已关闭，暂停等待重新标定..."
        return False, f"绑定窗口暂不可用({status or 'unknown'})，暂停等待..."

    @staticmethod
    def _scan_once_compat(vision: BoardVision) -> BoardScanResult:
        try:
            return vision.scan_once(with_annotated=True)  # type: ignore[call-arg]
        except TypeError:
            return vision.scan_once()

    @staticmethod
    def _scan_stable_compat(vision: BoardVision) -> tuple[Optional[BoardScanResult], bool]:
        try:
            return vision.scan_stable(with_annotated=True)  # type: ignore[call-arg]
        except TypeError:
            return vision.scan_stable()

    def _should_use_background(self) -> bool:
        bg_enabled = bool(getattr(self.config.action, "background_mode", True))
        hwnd = int(getattr(self.config.region, "window_hwnd", 0) or 0)
        return bg_enabled and hwnd > 0

    def start(self) -> None:
        if self._running:
            return
        if int(getattr(self.config.region, "window_hwnd", 0) or 0) > 0:
            self._refresh_bound_region()
        if not self.config.region.is_valid:
            raise ValueError("请先标定棋盘区域（左上角与右下角交叉点）")

        self._stop_event.clear()
        self._last_computed_key = None
        self._last_recommended = None
        self._last_played = None
        self._last_click_time = 0.0
        self._retry_count = 0
        self._last_logged_status = ""
        self._last_stone_total = 0
        self._last_board = None
        self._last_black_count = 0
        self._last_white_count = 0
        self._resolved_ai_color = (
            EMPTY
            if self.config.action.ai_color == AUTO_COLOR
            else self.config.action.ai_color
        )
        self._empty_since = 0.0
        self._probed_first_move = False
        self._probe_click_time = 0.0

        self._engine = self._create_engine()
        self.reset_record(archive=True)
        use_bg = self._should_use_background()
        self._vision = BoardVision(self.config.region, self.config.vision, use_background=use_bg)
        self._running = True

        mode_label = "自动落子" if self.config.action.mode == "auto" else "辅助提示"
        if self.config.action.ai_color == AUTO_COLOR:
            side_label = "自动识别先手/后手"
        elif self.config.action.ai_color == BLACK:
            side_label = "黑棋(先手)"
        else:
            side_label = "白棋(后手)"
        channel_label = "后台无感(不抢鼠标)" if use_bg else "前台鼠标"
        self._log(
            f"已启动连线 | 引擎: {self._engine.name} | 模式: {mode_label} | 通道: {channel_label} | AI执: {side_label}"
        )

        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._stop_event.set()
        if self._engine is not None:
            try:
                self._engine.stop()
                self._engine.close()
            except Exception:
                pass
            self._engine = None
        self._log("连线已停止")
        self._emit("已停止")

    def scan_preview_once(self) -> BoardScanResult:
        """在不开启自动连线时，手动扫描一次棋盘用于调试识别效果。"""
        ok, win_msg = self._refresh_bound_region()
        if not ok:
            self._log_status_once(win_msg)
            self._emit(
                win_msg,
                board=self._last_board,
                black_count=self._last_black_count,
                white_count=self._last_white_count,
                occluded=True,
            )
            n = self.config.vision.board_size
            empty_board = [[EMPTY] * n for _ in range(n)]
            luma_grid = [[0.0] * n for _ in range(n)]
            try:
                return BoardScanResult(
                    board=empty_board,
                    black_count=0,
                    white_count=0,
                    avg_luma_grid=luma_grid,
                    occluded=True,
                    occlusion_reason=win_msg,
                )
            except TypeError:
                return BoardScanResult(
                    board=empty_board,
                    black_count=0,
                    white_count=0,
                    avg_luma_grid=luma_grid,
                )

        vision = BoardVision(
            self.config.region,
            self.config.vision,
            use_background=self._should_use_background(),
        )
        res = self._scan_once_compat(vision)
        annotated_rgb = getattr(res, "annotated_rgb", None)
        occluded = bool(getattr(res, "occluded", False))
        if occluded:
            self._emit(
                "棋盘被遮挡或出现弹窗，暂停等待...",
                res.board,
                res.black_count,
                res.white_count,
                EMPTY,
                annotated_rgb=annotated_rgb,
                occluded=True,
            )
            return res

        winner = check_winner(res.board)
        self._emit(
            "单次预览扫描完成",
            res.board,
            res.black_count,
            res.white_count,
            winner,
            annotated_rgb=annotated_rgb,
            occluded=False,
        )
        return res

    @staticmethod
    def _board_key(board: list[list[int]]) -> tuple:
        return tuple(tuple(row) for row in board)

    def _get_effective_ai_color(self) -> int:
        if self.config.action.ai_color in (BLACK, WHITE):
            return self.config.action.ai_color
        return self._resolved_ai_color

    def _resolve_badge_screen_pos(self) -> Optional[tuple[int, int]]:
        acfg = self.config.action
        bx = int(getattr(acfg, "my_badge_x", 0) or 0)
        by = int(getattr(acfg, "my_badge_y", 0) or 0)
        rel_x = int(getattr(acfg, "my_badge_rel_x", 0) or 0)
        rel_y = int(getattr(acfg, "my_badge_rel_y", 0) or 0)
        if bx <= 0 and by <= 0 and rel_x == 0 and rel_y == 0:
            return None

        hwnd = int(getattr(self.config.region, "window_hwnd", 0) or 0)
        if hwnd > 0 and (rel_x != 0 or rel_y != 0):
            try:
                from . import window_binder

                rect = window_binder.get_window_rect(hwnd)
                if rect is not None:
                    return rect[0] + rel_x, rect[1] + rel_y
            except Exception:
                pass
        if bx > 0 and by > 0:
            return bx, by
        return None

    def _try_auto_detect_color(
        self,
        board: list[list[int]],
        b_cnt: int,
        w_cnt: int,
        annotated_rgb: Optional[Any],
    ) -> tuple[int, str]:
        """在 ai_color==AUTO_COLOR(0) 时自动判定本局执黑先手还是执白后手。

        返回 (color, status_msg): color 为 BLACK/WHITE 表示已确定，EMPTY 表示仍在探测等待。
        """
        if self._resolved_ai_color in (BLACK, WHITE):
            return self._resolved_ai_color, ""

        # 优先 1：若用户标定了“我方棋标”坐标，0 延迟秒识别黑白（后台模式下优先抗遮挡采样）
        badge_pos = self._resolve_badge_screen_pos()
        if badge_pos is not None:
            use_bg = self._should_use_background()
            hwnd = int(getattr(self.config.region, "window_hwnd", 0) or 0) if use_bg else 0
            rel_x = int(getattr(self.config.action, "my_badge_rel_x", 0) or 0)
            rel_y = int(getattr(self.config.action, "my_badge_rel_y", 0) or 0)
            detected = detect_badge_color(
                badge_pos[0],
                badge_pos[1],
                top_hwnd=hwnd,
                rel_x=rel_x,
                rel_y=rel_y,
            )
            if detected in (BLACK, WHITE):
                self._resolved_ai_color = detected
                label = "执黑先手" if detected == BLACK else "执白后手"
                self._log(f"通过我方棋标自动识别本局：{label}")
                return detected, ""

        # 优先 2：开局通用自动探测（无需任何额外标定）
        n = self.config.vision.board_size
        mid = n // 2
        now = time.perf_counter()

        # 情况 A：刚刚试探性点击了天元
        if self._probed_first_move:
            if b_cnt == 1 and w_cnt == 0 and board[mid][mid] == BLACK:
                self._resolved_ai_color = BLACK
                self._probed_first_move = False
                self._log("自动识别本局：执黑先手（天元落子已生效）")
                return BLACK, ""
            if b_cnt == 1 and w_cnt == 0 and board[mid][mid] != BLACK:
                self._resolved_ai_color = WHITE
                self._probed_first_move = False
                self._log("自动识别本局：执白后手（对手已先落黑子）")
                return WHITE, ""
            if now - self._probe_click_time < 1.5:
                return EMPTY, "正在确认先手黑棋是否落子生效..."
            # 1.5 秒仍未在天元落出黑子 -> 说明本局其实是对手先手（游戏禁止我方落子），转入等待对手落黑
            self._probed_first_move = False
            self._empty_since = now + 999999.0  # 不再重复试探，静候对手落黑
            return EMPTY, "本局疑似对手先手，等待对手落第一颗黑子以自动锁定执白..."

        # 情况 B：盘面已经出现 1 颗黑子、0 颗白子（且非我方试探）-> 对手先手，我执白后手！
        if b_cnt == 1 and w_cnt == 0:
            self._resolved_ai_color = WHITE
            self._log("自动识别本局：执白后手（检测到对手已先落黑子）")
            return WHITE, ""

        # 情况 C：中途开启且盘面已有子（b_cnt > 1）
        if b_cnt > 1 or w_cnt > 0:
            inferred = BLACK if b_cnt == w_cnt else WHITE
            self._resolved_ai_color = inferred
            label = "执黑先手" if inferred == BLACK else "执白后手"
            self._log(f"根据当前盘面(黑{b_cnt}/白{w_cnt})自动推断本局：{label}")
            return inferred, ""

        # 情况 D：空盘（黑0/白0），短暂观察对手是否先手落黑，超时则主动试探天元先手
        if self._empty_since == 0.0:
            self._empty_since = now
            return EMPTY, "空盘自动识别先手/后手中..."

        wait_sec = max(0.3, float(getattr(self.config.action, "auto_color_wait", 1.2)))
        if now - self._empty_since < wait_sec:
            remain = max(0.1, wait_sec - (now - self._empty_since))
            return EMPTY, f"空盘观察对手是否先手 ({remain:.1f}s)..."

        # 观察期满仍为空盘：我方大概率为黑棋先手！
        if self.config.action.mode == "auto":
            self._log("空盘观察期满，自动试探天元先手落黑...")
            self._perform_click(mid, mid)
            if self._stop_event.is_set():
                return EMPTY, ""
            self._probed_first_move = True
            self._probe_click_time = time.perf_counter()
            self._last_played = (mid, mid)
            assert self._vision is not None
            self._vision.reset()
            self._emit("已试探天元，确认先手身份...", board, b_cnt, w_cnt, annotated_rgb=annotated_rgb)
            return EMPTY, ""

        # assist 模式无法试探点击，默认按黑棋先手给出开局提示
        self._resolved_ai_color = BLACK
        self._log("空盘观察期满（辅助模式），自动按执黑先手推荐开局")
        return BLACK, ""

    def _is_ai_turn(self, black_cnt: int, white_cnt: int) -> bool:
        ai_color = self._get_effective_ai_color()
        if ai_color == BLACK:
            return black_cnt == white_cnt
        if ai_color == WHITE:
            return black_cnt == white_cnt + 1
        return False

    def _log_status_once(self, status: str) -> None:
        """只在状态原因发生变化时写一条日志，避免刷屏。"""
        if status != self._last_logged_status:
            self._last_logged_status = status
            self._log(status)

    def _click_once(self, sx: int, sy: int) -> bool:
        """执行单次点击：后台模式发 PostMessage 不抢鼠标，否则走前台物理鼠标。

        返回 True 表示本次走了后台无感通道。
        """
        if self._should_use_background():
            hwnd = int(getattr(self.config.region, "window_hwnd", 0) or 0)
            try:
                from . import window_binder

                if window_binder.post_background_click(hwnd, sx, sy, hold_sec=0.055):
                    return True
            except Exception:
                pass

        pyautogui.moveTo(sx, sy, duration=0.04)
        pyautogui.mouseDown(sx, sy, button="left")
        time.sleep(0.055)
        pyautogui.mouseUp(sx, sy, button="left")
        return False

    def _perform_click(self, x: int, y: int) -> None:
        assert self._vision is not None
        sx, sy = self._vision.grid_to_screen(x, y)

        # 拟人化落子节奏：落子前随机自然停顿（可随时中断）+ 格子内安全像素微抖动
        if bool(getattr(self.config.action, "humanize_delay", False)):
            min_sec = max(0.0, float(getattr(self.config.action, "humanize_min_sec", 0.35)))
            max_sec = max(min_sec, float(getattr(self.config.action, "humanize_max_sec", 1.15)))
            pause = random.uniform(min_sec, max_sec)
            if pause > 0.0 and self._stop_event.wait(timeout=pause):
                return

            jitter = max(0, int(getattr(self.config.action, "humanize_jitter_px", 2)))
            if jitter > 0:
                n = max(2, int(self.config.vision.board_size))
                step_x = abs(self.config.region.x2 - self.config.region.x1) / float(n - 1)
                step_y = abs(self.config.region.y2 - self.config.region.y1) / float(n - 1)
                max_safe = max(0, int(min(step_x, step_y) * 0.25))
                eff_jitter = min(jitter, max_safe)
                if eff_jitter > 0:
                    sx += random.randint(-eff_jitter, eff_jitter)
                    sy += random.randint(-eff_jitter, eff_jitter)

        if self.config.action.click_delay > 0:
            time.sleep(self.config.action.click_delay)

        double_click = bool(getattr(self.config.action, "double_click_confirm", True))
        used_bg = self._click_once(sx, sy)
        if double_click:
            interval = max(0.0, float(getattr(self.config.action, "double_click_interval", 0.20)))
            if interval > 0:
                time.sleep(interval)
            used_bg = self._click_once(sx, sy) and used_bg

        # 后台模式绝不触碰真实鼠标；仅前台鼠标模式按配置移开指针
        if not used_bg and self.config.action.move_away_after_click:
            safe_x = max(16, self.config.region.x1 - 45)
            safe_y = max(16, self.config.region.y1)
            pyautogui.moveTo(safe_x, safe_y)

        prefix = "后台" if used_bg else "自动"
        if double_click:
            self._log(f"{prefix}双击落子 -> 棋盘({x}, {y}) 屏幕({sx}, {sy})")
        else:
            self._log(f"{prefix}落子 -> 棋盘({x}, {y}) 屏幕({sx}, {sy})")

    def _run_loop(self) -> None:
        assert self._vision is not None and self._engine is not None
        try:
            while not self._stop_event.is_set():
                # 1. 窗口动态跟随：若已绑定目标窗口，实时刷新屏幕区域
                win_ok, win_msg = self._refresh_bound_region()
                if not win_ok:
                    self._log_status_once(win_msg)
                    self._emit(
                        win_msg,
                        board=self._last_board,
                        black_count=self._last_black_count,
                        white_count=self._last_white_count,
                        winner=EMPTY,
                        annotated_rgb=None,
                        occluded=True,
                    )
                    time.sleep(self.config.vision.poll_interval)
                    continue

                # 动态同步后台模式配置到当前视觉器
                self._vision.use_background = self._should_use_background()
                scan, stable = self._scan_stable_compat(self._vision)
                if scan is None:
                    time.sleep(self.config.vision.poll_interval)
                    continue

                annotated_rgb = getattr(scan, "annotated_rgb", None)
                occluded = bool(getattr(scan, "occluded", False))

                # 2. 遮挡/弹窗免疫：静默暂停等待，不重置对局追踪、不乱报错
                if occluded:
                    msg = "棋盘被遮挡或出现弹窗，暂停等待..."
                    self._log_status_once(msg)
                    self._emit(
                        msg,
                        board=self._last_board if self._last_board is not None else scan.board,
                        black_count=self._last_black_count if self._last_board is not None else scan.black_count,
                        white_count=self._last_white_count if self._last_board is not None else scan.white_count,
                        winner=EMPTY,
                        annotated_rgb=annotated_rgb,
                        occluded=True,
                    )
                    time.sleep(self.config.vision.poll_interval)
                    continue

                board = scan.board
                b_cnt, w_cnt = scan.black_count, scan.white_count
                winner = check_winner(board)

                # 检查是否出现不合理的棋子数量差（通常是遮挡或识别阈值不准）
                diff = b_cnt - w_cnt
                if diff < -1 or diff > 2:
                    msg = f"盘面异常(黑{b_cnt}/白{w_cnt})，请检查棋盘是否被遮挡或切换吸管色彩模式/微调阈值"
                    self._log_status_once(msg)
                    self._emit(msg, board, b_cnt, w_cnt, EMPTY, annotated_rgb=annotated_rgb)
                    time.sleep(self.config.vision.poll_interval)
                    continue

                if winner != EMPTY:
                    win_str = "黑棋胜" if winner == BLACK else "白棋胜"
                    if stable:
                        self._sync_record_from_board(board)
                        with self._record_lock:
                            self._record.winner = winner
                            self._last_eval = EvalMetrics(
                                black_winrate=0.99 if winner == BLACK else 0.01,
                                eval_text=win_str,
                                depth=self._last_eval.depth,
                                speed=self._last_eval.speed,
                            )
                        self._archive_record_if_needed(min_moves=1)
                        self._last_stone_total = b_cnt + w_cnt
                        self._last_board = board
                        self._last_black_count = b_cnt
                        self._last_white_count = w_cnt
                    self._log_status_once(f"对局结束：{win_str}")
                    self._emit(
                        f"对局结束：{win_str}",
                        board,
                        b_cnt,
                        w_cnt,
                        winner,
                        annotated_rgb=annotated_rgb,
                    )
                    time.sleep(max(0.5, self.config.vision.poll_interval))
                    continue

                if not stable:
                    self._emit(
                        f"防抖确认中... (黑{b_cnt} / 白{w_cnt})",
                        board,
                        b_cnt,
                        w_cnt,
                        annotated_rgb=annotated_rgb,
                    )
                    time.sleep(self.config.vision.poll_interval)
                    continue

                # 3. 自动新局重置检测：上一稳定帧 >= 4 子且当前稳定帧 <= 1 子
                total_stones = b_cnt + w_cnt
                if self._last_stone_total >= 4 and total_stones <= 1:
                    self.reset_record(archive=True)
                    self._last_computed_key = None
                    self._last_played = None
                    self._last_recommended = None
                    self._retry_count = 0
                    self._last_logged_status = ""
                    if self.config.action.ai_color == AUTO_COLOR:
                        self._resolved_ai_color = EMPTY
                        self._empty_since = 0.0
                        self._probed_first_move = False
                        self._probe_click_time = 0.0
                    self._log("检测到新开一局，已自动重置连线状态")
                self._sync_record_from_board(board)
                self._last_stone_total = total_stones
                self._last_board = board
                self._last_black_count = b_cnt
                self._last_white_count = w_cnt

                # 4. 自动识别先手黑 / 后手白（仅在 ai_color == 0 时生效）
                if self.config.action.ai_color == AUTO_COLOR:
                    resolved, detect_msg = self._try_auto_detect_color(
                        board, b_cnt, w_cnt, annotated_rgb
                    )
                    if resolved == EMPTY:
                        if detect_msg:
                            self._log_status_once(detect_msg)
                            self._emit(detect_msg, board, b_cnt, w_cnt, annotated_rgb=annotated_rgb)
                        time.sleep(self.config.vision.poll_interval)
                        continue
                else:
                    self._resolved_ai_color = self.config.action.ai_color

                active_ai_color = self._get_effective_ai_color()

                if not self._is_ai_turn(b_cnt, w_cnt):
                    # 我方落子已生效（回合切给对手），立即重置计算/重试状态防止虚影误重试
                    self._last_computed_key = None
                    self._retry_count = 0
                    if b_cnt == 0 and w_cnt == 0 and active_ai_color == WHITE:
                        msg = "空盘且 AI 执白，等待对手先落黑子（若想让 AI 先下请切「执黑先手」或「自动识别」）"
                    else:
                        side_tag = "AI执黑" if active_ai_color == BLACK else "AI执白"
                        msg = f"等待对手落子... ({side_tag} | 当前 黑{b_cnt} / 白{w_cnt})"
                    self._log_status_once(msg)
                    self._emit(msg, board, b_cnt, w_cnt, annotated_rgb=annotated_rgb)
                    time.sleep(self.config.vision.poll_interval)
                    continue

                # 轮到 AI 了，检查是否已为该盘面计算过
                bkey = self._board_key(board)
                if bkey == self._last_computed_key:
                    if self.config.action.mode == "assist":
                        self._emit(
                            "已提示最佳落子，等待手动落子",
                            board,
                            b_cnt,
                            w_cnt,
                            annotated_rgb=annotated_rgb,
                        )
                        time.sleep(self.config.vision.poll_interval)
                        continue

                    # auto 模式：如果点击超过 1.6 秒盘面仍未变化（如首次点击仅激活窗口焦点），自动重试点击
                    now_t = time.perf_counter()
                    if (
                        self._last_recommended is not None
                        and self._retry_count < 3
                        and now_t - self._last_click_time >= 1.6
                    ):
                        self._retry_count += 1
                        rx, ry = self._last_recommended.x, self._last_recommended.y
                        self._log(
                            f"检测到落子未生效（可能首次点击仅激活了目标窗口），自动重试点击 ({self._retry_count}/3)..."
                        )
                        self._perform_click(rx, ry)
                        if self._stop_event.is_set():
                            break
                        self._last_click_time = time.perf_counter()
                        self._vision.reset()
                        time.sleep(self.config.action.post_click_wait)
                        continue

                    if self._retry_count >= 3:
                        warn_msg = "多次点击均未生效：请确认目标窗口未被遮挡、检查是否需要开启「双击确认落子」，或尝试以管理员身份运行连线器"
                        self._log_status_once(warn_msg)
                        self._emit(warn_msg, board, b_cnt, w_cnt, annotated_rgb=annotated_rgb)
                    else:
                        self._emit("等待落子生效...", board, b_cnt, w_cnt, annotated_rgb=annotated_rgb)
                    time.sleep(self.config.vision.poll_interval)
                    continue

                # 新盘面轮到 AI，重置重试计数
                self._retry_count = 0
                self._last_logged_status = ""

                # 开始调用引擎计算
                self._emit("AI 正在思考...", board, b_cnt, w_cnt, annotated_rgb=annotated_rgb)
                move = self._engine.get_best_move(
                    board,
                    ai_color=active_ai_color,
                    timeout_ms=self.config.engine.think_time_ms,
                )
                if self._stop_event.is_set():
                    break

                # 安全校验：确保引擎返回的坐标在范围内且为空位
                n = self.config.vision.board_size
                if not (0 <= move.x < n and 0 <= move.y < n) or board[move.y][move.x] != EMPTY:
                    self._log(f"警告：引擎返回无效坐标 ({move.x}, {move.y})，已跳过")
                    time.sleep(0.5)
                    continue

                self._last_computed_key = bkey
                self._last_recommended = move
                eval_metrics = parse_engine_eval(move, ai_color=active_ai_color)
                with self._record_lock:
                    self._last_eval = eval_metrics
                    self._pending_ai_eval = (
                        move.x,
                        move.y,
                        active_ai_color,
                        eval_metrics,
                        move.elapsed_ms,
                    )
                coord_text = f"{chr(65 + move.x)}{n - move.y} ({move.x},{move.y})"
                self._log(
                    f"AI 建议: {coord_text} | 耗时 {move.elapsed_ms}ms | {eval_metrics.eval_text} | {move.info}"
                )

                if self.config.action.mode == "auto":
                    self._perform_click(move.x, move.y)
                    if self._stop_event.is_set():
                        break
                    self._last_played = (move.x, move.y)
                    self._last_click_time = time.perf_counter()
                    self._vision.reset()
                    self._emit(f"已落子 {coord_text}", board, b_cnt, w_cnt, annotated_rgb=annotated_rgb)
                    time.sleep(self.config.action.post_click_wait)
                else:
                    self._emit(f"推荐落子: {coord_text}", board, b_cnt, w_cnt, annotated_rgb=annotated_rgb)
                    time.sleep(self.config.vision.poll_interval)

        except pyautogui.FailSafeException:
            self._log("触发鼠标左上角急停保护，已自动停止连线！")
            self._running = False
            self._emit("已急停（鼠标触发左上角保护）")
        except Exception as exc:
            self._log(f"连线运行异常: {exc}")
            self._running = False
            self._emit(f"运行异常: {exc}")
        finally:
            self._running = False
            if self._engine is not None:
                try:
                    self._engine.close()
                except Exception:
                    pass
                self._engine = None
