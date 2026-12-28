"""全量集成测试：覆盖内置 AI + 开局库 + VCF、自动网格检测与阈值校准、全局热键、UI/入口/测试棋盘/工具初始化以及 README 一致性校验。"""

from __future__ import annotations

import importlib
import io
import py_compile
import sys
import tempfile
import time
import tkinter as tk
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.auto_detect import (  # noqa: E402
    MAX_BLACK_LUMA_MAX,
    MIN_THRESHOLD_GAP,
    MIN_WHITE_LUMA_MIN,
    auto_calibrate_thresholds,
    auto_detect_board_region,
)
from core.builtin_ai import BuiltinGomokuEngine  # noqa: E402
from core.config import VisionConfig  # noqa: E402
from core.controller import ControllerSnapshot  # noqa: E402
from core.engine_base import BLACK, EMPTY, WHITE, EngineMove, check_winner  # noqa: E402
from core.hotkeys import GlobalHotkeyManager, normalize_hotkey  # noqa: E402
from core.opening_book import _apply_transform, lookup_opening_move  # noqa: E402
from core.vision import recognize_board_from_image  # noqa: E402


def _empty_board(n: int = 15) -> list[list[int]]:
    return [[EMPTY] * n for _ in range(n)]


def _render_board_in_canvas(
    board: list[list[int]],
    bg_rgb: tuple[int, int, int],
    line_rgb: tuple[int, int, int],
    black_rgb: tuple[int, int, int],
    white_rgb: tuple[int, int, int],
    cell_size: int = 34,
    offset_x: int = 60,
    offset_y: int = 50,
    outer_bg: tuple[int, int, int] = (30, 34, 42),
) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """构造含外框背景的完整桌面模拟截图，返回 (rgb_img, expected_region=(x1, y1, x2, y2))。"""
    n = len(board)
    span = (n - 1) * cell_size
    img_w = offset_x * 2 + span
    img_h = offset_y * 2 + span
    img = np.zeros((img_h, img_w, 3), dtype=np.uint8)
    img[:, :] = outer_bg

    # 棋盘木框/底板区域
    pad_board = 22
    cv2.rectangle(
        img,
        (offset_x - pad_board, offset_y - pad_board),
        (offset_x + span + pad_board, offset_y + span + pad_board),
        bg_rgb,
        -1,
    )

    x1, y1 = offset_x, offset_y
    x2, y2 = offset_x + span, offset_y + span

    for i in range(n):
        gx = x1 + i * cell_size
        gy = y1 + i * cell_size
        cv2.line(img, (x1, gy), (x2, gy), line_rgb, 1)
        cv2.line(img, (gx, y1), (gx, y2), line_rgb, 1)

    if n == 15:
        for sx, sy in ((3, 3), (3, 11), (11, 3), (11, 11), (7, 7)):
            cv2.circle(img, (x1 + sx * cell_size, y1 + sy * cell_size), 3, line_rgb, -1)

    stone_r = max(7, cell_size // 2 - 3)
    for row in range(n):
        for col in range(n):
            v = board[row][col]
            if v == EMPTY:
                continue
            cx = x1 + col * cell_size
            cy = y1 + row * cell_size
            if v == BLACK:
                cv2.circle(img, (cx, cy), stone_r, black_rgb, -1)
            elif v == WHITE:
                cv2.circle(img, (cx, cy), stone_r, white_rgb, -1)

    return img, (x1, y1, x2, y2)


class TestBuiltinAIAndOpeningBook(unittest.TestCase):
    """验证内置 AI 战术（一步必胜、一步必防、双活三/VCF 杀棋、开局库命中、超时控制）。"""

    def test_opening_book_hit_and_8way_symmetry(self) -> None:
        # 1. 空盘天元开局
        b0 = _empty_board()
        t0 = time.perf_counter()
        hit0 = lookup_opening_move(b0, BLACK)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertIsNotNone(hit0)
        assert hit0 is not None
        self.assertEqual((hit0[0], hit0[1]), (7, 7))
        self.assertLess(dt_ms, 5.0)

        # 2. 直指·花月 8 重对称旋转/翻转全部命中且落点合法
        base_stones = [(7, 7, BLACK), (7, 6, WHITE), (8, 6, BLACK)]
        for t in range(8):
            bt = _empty_board()
            for sx, sy, c in base_stones:
                tx, ty = _apply_transform(t, sx, sy, 15)
                bt[ty][tx] = c
            res = lookup_opening_move(bt, WHITE)
            self.assertIsNotNone(res, f"对称变换 t={t} 未命中花月第4手")
            assert res is not None
            rx, ry, name = res
            self.assertEqual(bt[ry][rx], EMPTY)
            self.assertIn("花月", name)

        # 3. 经 BuiltinGomokuEngine 调用也应秒出开局定式
        ai = BuiltinGomokuEngine(board_size=15, max_depth=4)
        move = ai.get_best_move(b0, BLACK, timeout_ms=1000)
        self.assertEqual((move.x, move.y), (7, 7))
        self.assertIn("开局定式", move.info)

    def test_immediate_win_in_one(self) -> None:
        ai = BuiltinGomokuEngine(board_size=15, max_depth=4)
        b = _empty_board()
        # 黑棋横四连 (5,7)..(8,7)，白棋四子在下方（非连五）
        for x in (5, 6, 7, 8):
            b[7][x] = BLACK
        for x in (3, 4, 5, 6):
            b[10][x] = WHITE
        move = ai.get_best_move(b, BLACK, timeout_ms=1000)
        self.assertIn((move.x, move.y), {(4, 7), (9, 7)})
        b[move.y][move.x] = BLACK
        self.assertEqual(check_winner(b), BLACK)

    def test_immediate_block_opponent_four(self) -> None:
        ai = BuiltinGomokuEngine(board_size=15, max_depth=4)
        b = _empty_board()
        # 对手白棋冲四：(4,7),(5,7),(6,7),(7,7)，左侧 (3,7) 已被黑堵，唯一必防点 (8,7)
        b[7][3] = BLACK
        for x in (4, 5, 6, 7):
            b[7][x] = WHITE
        b[5][5] = BLACK
        b[5][6] = BLACK
        b[5][7] = BLACK
        move = ai.get_best_move(b, BLACK, timeout_ms=1000)
        self.assertEqual((move.x, move.y), (8, 7))

    def test_double_live_three_kill(self) -> None:
        ai = BuiltinGomokuEngine(board_size=15, max_depth=4)
        b = _empty_board()
        # 构造黑棋在 (7,7) 落子形成典型双活三：横向 (5,7)(6,7) + 纵向 (7,5)(7,6)
        b[7][5] = BLACK
        b[7][6] = BLACK
        b[5][7] = BLACK
        b[6][7] = BLACK
        # 白棋远离且无威胁
        b[2][2] = WHITE
        b[2][3] = WHITE
        b[12][12] = WHITE
        b[12][11] = WHITE

        move = ai.get_best_move(b, BLACK, timeout_ms=1200)
        self.assertEqual((move.x, move.y), (7, 7))
        self.assertIn("双活三", move.info)

    def test_vcf_continuous_four_kill(self) -> None:
        ai = BuiltinGomokuEngine(board_size=15, max_depth=4)
        b = _empty_board()
        # 构造 2 步 VCF：
        # 黑棋第1手落 (7,7) 形成纵向冲四 (7,4)(7,5)(7,6)(7,7)（顶部 (7,3) 被白堵），迫使白堵 (7,8)；
        # 同时黑棋 (7,7) 配合 (5,7)(6,7) 形成横向三连，下一步 (8,7) 即活四必杀！
        # 为防止直接走 (8,7) 不成四，设 (4,7) 为白子封堵一端？不对，若 (4,7)=EMPTY 则 (5,7)(6,7)(7,7) 走 (8,7) 即活四：
        # 实际上 (7,7) 是经典「冲四活三」一步 VCF 必杀点！
        b[3][7] = WHITE
        b[4][7] = BLACK
        b[5][7] = BLACK
        b[6][7] = BLACK
        b[7][5] = BLACK
        b[7][6] = BLACK
        # 放置白子在较远处凑盘面手数，避开开局库
        b[2][2] = WHITE
        b[2][3] = WHITE
        b[12][12] = WHITE
        b[12][11] = WHITE
        b[11][12] = WHITE

        move = ai.get_best_move(b, BLACK, timeout_ms=1200)
        self.assertEqual((move.x, move.y), (7, 7))
        self.assertIn("VCF", move.info)

    def test_vcf_multi_step_sequence(self) -> None:
        """测试两步连续冲四后再成活四的多步 VCF 杀棋。"""
        ai = BuiltinGomokuEngine(board_size=15, max_depth=4)
        b = _empty_board()
        # 步1: 黑走 (8,5) 形成竖向冲四 (8,4)(8,5)(8,6)(8,7) [白在 (8,3)] -> 逼白堵 (8,8)
        # 步2: 黑走 (6,7) 形成斜向冲四 (5,8)(6,7)(7,6)(8,5) [白在 (4,9)] -> 逼白堵 (9,4)
        # 且 (6,7) 同时配合横向 (4,7)(5,7)(6,7)(7,7) 构成活四必杀！(两端 (3,7) 和 (8,7) 均为空? 注意 (8,7) 是黑子!)
        # 让我们直接构造清晰无歧义的 2 步连冲杀：
        # 黑现有：
        #   - 竖向 (7,4),(7,5),(7,6) [白堵 (7,3)] -> 走 (7,7) 冲四逼白堵 (7,8)
        #   - 走完 (7,7) 后，黑在斜线 (5,9),(6,8),(7,7) 已有三连，且 (9,5) 为空、(4,10) 为空？
        #   不对，若 (5,9)(6,8) 已有黑子，走 (7,7) 直接冲四活三。
        #   改成需要 2 步冲四：
        #   黑已有 (6,6),(7,6),(8,6) [白堵 (5,6)] -> 走 (9,6) 冲四逼白 (10,6)
        #   已有 (9,7),(9,8) [白堵 (9,10)]，且 (7,9),(8,9) 为黑 -> 走完 (9,6) 后，
        #   步2 走 (9,9) 竖向冲四 (9,6)(9,7)(9,8)(9,9) [白在 (9,10)] 逼白 (9,5)，同时横向 (7,9)(8,9)(9,9) 两端空 -> 下步活四！
        b[6][5] = WHITE
        b[6][6] = BLACK
        b[6][7] = BLACK
        b[6][8] = BLACK

        b[10][9] = WHITE
        b[7][9] = BLACK
        b[8][9] = BLACK

        b[9][7] = BLACK
        b[9][8] = BLACK

        # 无威胁白子
        b[2][2] = WHITE
        b[2][3] = WHITE
        b[13][2] = WHITE
        b[13][3] = WHITE
        b[2][13] = WHITE

        move = ai.get_best_move(b, BLACK, timeout_ms=1200)
        self.assertEqual((move.x, move.y), (9, 6))
        self.assertIn("VCF", move.info)

    def test_timeout_control_does_not_overrun(self) -> None:
        ai = BuiltinGomokuEngine(board_size=15, max_depth=6)
        b = _empty_board()
        # 复杂 20 子安静中盘（无直接成五/冲四）
        stones = [
            (7, 7, BLACK), (8, 6, WHITE), (8, 8, BLACK), (6, 6, WHITE),
            (6, 8, BLACK), (7, 8, WHITE), (7, 6, BLACK), (9, 7, WHITE),
            (5, 7, BLACK), (5, 8, WHITE), (6, 9, BLACK), (8, 9, WHITE),
            (9, 5, BLACK), (10, 6, WHITE), (4, 6, BLACK), (4, 8, WHITE),
            (10, 8, BLACK), (9, 9, WHITE), (5, 5, BLACK), (11, 7, WHITE),
        ]
        for x, y, c in stones:
            b[y][x] = c

        for timeout_ms in (250, 500):
            with self.subTest(timeout_ms=timeout_ms):
                t0 = time.perf_counter()
                move = ai.get_best_move(b, BLACK, timeout_ms=timeout_ms)
                wall_ms = (time.perf_counter() - t0) * 1000.0
                self.assertEqual(b[move.y][move.x], EMPTY)
                # 留出小幅调度抖动余量，确认绝不超时卡死
                self.assertLess(wall_ms, timeout_ms + 150.0)


class TestAutoDetectAndHotkeys(unittest.TestCase):
    """验证 core/auto_detect.py 与 core/hotkeys.py。"""

    def test_auto_detect_board_region_positive_and_negative(self) -> None:
        board = _empty_board()
        for x, y in ((7, 7), (7, 8), (6, 7), (3, 3), (11, 11)):
            board[y][x] = BLACK
        for x, y in ((7, 6), (8, 7), (6, 6), (3, 11), (11, 3)):
            board[y][x] = WHITE

        themes = [
            ("wood", (215, 176, 118), (70, 52, 32), (24, 24, 24), (242, 242, 242)),
            ("green", (64, 140, 86), (26, 60, 34), (20, 22, 20), (240, 242, 240)),
            ("dark", (58, 64, 78), (110, 122, 138), (12, 12, 16), (236, 238, 244)),
        ]
        for name, bg, line, blk, wht in themes:
            with self.subTest(theme=name):
                img, expected = _render_board_in_canvas(board, bg, line, blk, wht)
                detected = auto_detect_board_region(img, board_size=15)
                self.assertIsNotNone(detected, f"{name} 主题未能检测到棋盘区域")
                assert detected is not None
                for got, exp in zip(detected, expected):
                    self.assertLessEqual(abs(got - exp), 2, f"{name} 坐标偏差过大: got={detected}, exp={expected}")

        # 负例：纯色图、随机噪点图、纯横线图应返回 None
        solid = np.full((600, 600, 3), 180, dtype=np.uint8)
        self.assertIsNone(auto_detect_board_region(solid))

        rng = np.random.default_rng(42)
        noise = rng.integers(0, 256, size=(600, 600, 3), dtype=np.uint8)
        self.assertIsNone(auto_detect_board_region(noise))

        stripes = np.full((600, 600, 3), 200, dtype=np.uint8)
        for y in range(40, 560, 32):
            cv2.line(stripes, (40, y), (560, y), (40, 40, 40), 1)
        self.assertIsNone(auto_detect_board_region(stripes))

    def test_auto_calibrate_thresholds_and_end_to_end_recognition(self) -> None:
        board = _empty_board()
        for x, y in ((0, 0), (7, 7), (7, 8), (3, 3), (11, 11), (14, 14)):
            board[y][x] = BLACK
        for x, y in ((14, 0), (7, 6), (8, 7), (3, 11), (11, 3), (0, 14)):
            board[y][x] = WHITE

        for name, bg, line, blk, wht in (
            ("wood", (215, 176, 118), (70, 52, 32), (24, 24, 24), (242, 242, 242)),
            ("green", (64, 140, 86), (26, 60, 34), (20, 22, 20), (240, 242, 240)),
        ):
            with self.subTest(theme=name):
                img, (x1, y1, x2, y2) = _render_board_in_canvas(
                    board, bg, line, blk, wht, offset_x=24, offset_y=24
                )
                w_span = float(x2 - x1)
                h_span = float(y2 - y1)
                b_max, w_min = auto_calibrate_thresholds(
                    img, pad=24, width_span=w_span, height_span=h_span, board_size=15, patch_radius=4
                )
                self.assertLessEqual(b_max, MAX_BLACK_LUMA_MAX)
                self.assertGreaterEqual(w_min, MIN_WHITE_LUMA_MIN)
                self.assertGreaterEqual(w_min - b_max, MIN_THRESHOLD_GAP)

                cfg = VisionConfig(
                    board_size=15,
                    mode="luma",
                    black_luma_max=b_max,
                    white_luma_min=w_min,
                    patch_radius=4,
                )
                res = recognize_board_from_image(img, 24, w_span, h_span, cfg)
                self.assertEqual(res.board, board)

    def test_hotkeys_manager_safe_lifecycle_and_error_isolation(self) -> None:
        self.assertEqual(normalize_hotkey("F8"), "<f8>")
        self.assertEqual(normalize_hotkey("Ctrl+Shift+F9"), "<ctrl>+<shift>+<f9>")

        errors: list[str] = []
        triggered: list[str] = []

        class _FakeListener:
            def __init__(self, mapping):
                self.mapping = mapping
                self.daemon = False
                self.started = False
                self.stopped = False

            def start(self):
                self.started = True

            def stop(self):
                self.stopped = True

        fake_kb = mock.MagicMock()
        created_listeners: list[_FakeListener] = []

        def _make_listener(mapping):
            inst = _FakeListener(mapping)
            created_listeners.append(inst)
            return inst

        fake_kb.GlobalHotKeys.side_effect = _make_listener

        with mock.patch("core.hotkeys._pynput_keyboard", fake_kb):
            mgr = GlobalHotkeyManager(on_error=errors.append, debounce_sec=0.1)
            ok = mgr.start(
                {
                    "F8": lambda: triggered.append("scan"),
                    "<f9>": lambda: (_ for _ in ()).throw(RuntimeError("boom")),
                }
            )
            self.assertTrue(ok)
            self.assertTrue(mgr.is_running)
            self.assertEqual(set(mgr.registered_hotkeys), {"<f8>", "<f9>"})

            # 防抖测试：连续两次触发仅执行一次
            mapping = created_listeners[-1].mapping
            mapping["<f8>"]()
            mapping["<f8>"]()
            self.assertEqual(triggered, ["scan"])

            # 回调异常应被隔离捕获，不向外抛出
            mapping["<f9>"]()
            self.assertTrue(any("boom" in e for e in errors))

            # 幂等 stop
            mgr.stop()
            mgr.stop()
            self.assertFalse(mgr.is_running)
            self.assertTrue(created_listeners[-1].stopped)

        # 缺失 pynput 时优雅降级
        with mock.patch("core.hotkeys._pynput_keyboard", None):
            mgr2 = GlobalHotkeyManager()
            self.assertFalse(mgr2.start({"<f8>": lambda: None}))
            self.assertFalse(mgr2.is_running)
            self.assertIsNotNone(mgr2.last_error)

        # 真实环境启停一次，确保不崩溃、不阻塞
        real_mgr = GlobalHotkeyManager()
        real_mgr.start({"<f8>": lambda: None, "<f9>": lambda: None, "<f10>": lambda: None})
        real_mgr.stop()
        self.assertFalse(real_mgr.is_running)


class TestModulesAndUIInitialization(unittest.TestCase):
    """验证语法编译、模块导入、GUI 无阻塞实例化与销毁以及工具 CLI。"""

    def test_all_python_files_compile_cleanly(self) -> None:
        py_files = [
            PROJECT_ROOT / "main.py",
            PROJECT_ROOT / "test_board.py",
            PROJECT_ROOT / "build_exe.py",
            PROJECT_ROOT / "core" / "paths.py",
            PROJECT_ROOT / "core" / "config.py",
            PROJECT_ROOT / "core" / "engine_base.py",
            PROJECT_ROOT / "core" / "opening_book.py",
            PROJECT_ROOT / "core" / "builtin_ai.py",
            PROJECT_ROOT / "core" / "gomocup_engine.py",
            PROJECT_ROOT / "core" / "eval_parser.py",
            PROJECT_ROOT / "core" / "game_record.py",
            PROJECT_ROOT / "core" / "profiles.py",
            PROJECT_ROOT / "core" / "rapfi_installer.py",
            PROJECT_ROOT / "core" / "vision.py",
            PROJECT_ROOT / "core" / "window_binder.py",
            PROJECT_ROOT / "core" / "auto_detect.py",
            PROJECT_ROOT / "core" / "hotkeys.py",
            PROJECT_ROOT / "core" / "controller.py",
            PROJECT_ROOT / "ui" / "theme.py",
            PROJECT_ROOT / "ui" / "widgets.py",
            PROJECT_ROOT / "ui" / "board_canvas.py",
            PROJECT_ROOT / "ui" / "overlay.py",
            PROJECT_ROOT / "ui" / "hint_overlay.py",
            PROJECT_ROOT / "ui" / "app.py",
            PROJECT_ROOT / "tools" / "download_rapfi_helper.py",
        ]
        for path in py_files:
            self.assertTrue(path.is_file(), f"缺少源文件: {path}")
            py_compile.compile(str(path), doraise=True)

    def test_imports_and_main_entry(self) -> None:
        mod_main = importlib.import_module("main")
        mod_app = importlib.import_module("ui.app")
        mod_tb = importlib.import_module("test_board")
        mod_helper = importlib.import_module("tools.download_rapfi_helper")
        self.assertTrue(callable(mod_main.main))
        self.assertTrue(hasattr(mod_app, "GomokuConnectorApp"))
        self.assertTrue(hasattr(mod_tb, "GomokuTestBoardApp"))
        self.assertTrue(callable(mod_helper.main))

    def test_ui_app_non_blocking_init_snapshot_and_destroy(self) -> None:
        from ui.app import GomokuConnectorApp

        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "test_config.json"
            root = tk.Tk()
            root.withdraw()
            app = GomokuConnectorApp(root=root, config_path=cfg_path, enable_hotkeys=True)
            try:
                self.assertTrue(app._has_auto_calibrate())
                self.assertIsNotNone(app._hotkey_manager)

                board = _empty_board()
                board[7][7] = BLACK
                board[7][8] = WHITE
                snap = ControllerSnapshot(
                    running=False,
                    status_text="测试快照渲染",
                    board=board,
                    black_count=1,
                    white_count=1,
                    recommended_move=EngineMove(x=8, y=6, score=120, depth=4, elapsed_ms=15, info="test"),
                    last_played=(7, 8),
                    winner=EMPTY,
                )
                app._on_controller_snapshot(snap)
                app._drain_ui_queue()

                # 跨模块联调：ui/app.py 调用 core/auto_detect.auto_calibrate_thresholds + scan_preview_once
                img, (x1, y1, x2, y2) = _render_board_in_canvas(
                    board,
                    (215, 176, 118),
                    (70, 52, 32),
                    (24, 24, 24),
                    (242, 242, 242),
                    cell_size=34,
                    offset_x=12,
                    offset_y=12,
                )
                app.config.region.x1 = 100
                app.config.region.y1 = 100
                app.config.region.x2 = 100 + (x2 - x1)
                app.config.region.y2 = 100 + (y2 - y1)
                with (
                    mock.patch("ui.app.grab_screen_rgb", return_value=img),
                    mock.patch("core.vision.grab_screen_rgb", return_value=img),
                ):
                    app._on_auto_calibrate_thresholds()
                    app._drain_ui_queue()

                root.update_idletasks()
                self.assertEqual(app._black_count, 1)
                self.assertEqual(app._white_count, 1)
                self.assertLessEqual(app.config.vision.black_luma_max, MAX_BLACK_LUMA_MAX)
                self.assertGreaterEqual(app.config.vision.white_luma_min, MIN_WHITE_LUMA_MIN)
            finally:
                app.destroy()

            self.assertTrue(cfg_path.exists(), "关闭窗口时应自动保存配置文件")

    def test_ui_app_v2_smart_mode_double_click_perspective_and_occlusion(self) -> None:
        """验证 V2.0 UI：smart 模式、双击确认勾选同步、窗口绑定显示/解绑、透视调试渲染与遮挡状态。"""
        from core.config import AppConfig
        from ui.app import COLORS, GomokuConnectorApp

        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "v2_ui_config.json"
            root = tk.Tk()
            root.withdraw()
            app = GomokuConnectorApp(root=root, config_path=cfg_path, enable_hotkeys=False)
            try:
                # 1) 默认智能圆环识别 (smart) 且亮度滑块灰化
                self.assertEqual(app.var_vision_mode.get(), "smart")
                self.assertEqual(app.config.vision.mode, "smart")
                self.assertIn("红点", app.lbl_vision_hint.cget("text"))
                self.assertEqual(str(app.scale_black_luma.cget("state")), "disabled")
                self.assertEqual(str(app.scale_white_luma.cget("state")), "disabled")

                # 切到 luma 后滑块可用，再切回 smart 恢复灰化
                app.var_vision_mode.set("luma")
                app._on_vision_mode_changed()
                self.assertEqual(app.config.vision.mode, "luma")
                self.assertEqual(str(app.scale_black_luma.cget("state")), "normal")
                app.var_vision_mode.set("smart")
                app._on_vision_mode_changed()
                self.assertEqual(app.config.vision.mode, "smart")
                self.assertEqual(str(app.scale_black_luma.cget("state")), "disabled")

                # 2) 双击确认落子勾选框与间隔微调同步配置
                self.assertTrue(app.var_double_click.get())
                self.assertTrue(app.config.action.double_click_confirm)
                self.assertAlmostEqual(app.config.action.double_click_interval, 0.20, places=2)

                app.var_double_click_interval.set(0.35)
                app._sync_config_from_ui()
                self.assertAlmostEqual(app.config.action.double_click_interval, 0.35, places=2)

                app.var_double_click.set(False)
                app._on_double_click_changed()
                self.assertFalse(app.config.action.double_click_confirm)
                self.assertEqual(str(app.spin_double_click_interval.cget("state")), "disabled")

                app.var_double_click.set(True)
                app._on_double_click_changed()
                self.assertTrue(app.config.action.double_click_confirm)
                self.assertEqual(str(app.spin_double_click_interval.cget("state")), "normal")

                # 3) 窗口绑定显示与解除窗口绑定
                app.config.region.x1, app.config.region.y1 = 100, 100
                app.config.region.x2, app.config.region.y2 = 600, 600
                app.config.region.window_hwnd = 98765
                app.config.region.window_title = "微信五子棋"
                app._refresh_region_label()
                self.assertIn("已绑定", app.lbl_window_bind.cget("text"))
                self.assertIn("微信五子棋", app.lbl_window_bind.cget("text"))
                app._on_unbind_window()
                self.assertEqual(app.config.region.window_hwnd, 0)
                self.assertIn("固定屏幕坐标模式", app.lbl_window_bind.cget("text"))

                # 4) 透视调试模式：无画面时友好提示，有 annotated_rgb 时正常渲染并持有 _preview_photo
                app.set_perspective_mode(True)
                self.assertTrue(app._perspective_mode)
                self.assertIsNone(app._preview_photo)

                board = _empty_board()
                board[7][7] = BLACK
                board[7][8] = WHITE
                annotated = np.full((360, 360, 3), 210, dtype=np.uint8)
                cv2.circle(annotated, (180, 180), 14, (0, 235, 95), 2)
                snap_ok = ControllerSnapshot(
                    running=True,
                    status_text="等待对手落子...",
                    board=board,
                    black_count=1,
                    white_count=1,
                    annotated_rgb=annotated,
                    occluded=False,
                )
                app._on_controller_snapshot(snap_ok)
                app._drain_ui_queue()
                root.update_idletasks()
                self.assertIsNotNone(app._preview_photo, "透视模式下应保留 PhotoImage 强引用")

                # 5) 遮挡快照：状态灯变橙色、徽章显示遮挡暂停，且透视视图仍正常渲染
                snap_occ = ControllerSnapshot(
                    running=True,
                    status_text="棋盘被遮挡或出现弹窗，暂停等待...",
                    board=board,
                    black_count=1,
                    white_count=1,
                    annotated_rgb=annotated,
                    occluded=True,
                )
                app._on_controller_snapshot(snap_occ)
                app._drain_ui_queue()
                root.update_idletasks()
                self.assertTrue(app._occluded)
                self.assertEqual(app.lbl_run_dot.cget("fg"), COLORS["warning"])
                self.assertIn("遮挡暂停", app.lbl_winner.cget("text"))
                self.assertIsNotNone(app._preview_photo)

                # 切回矢量棋盘模式并安全销毁
                app._on_toggle_perspective()
                self.assertFalse(app._perspective_mode)
                root.update_idletasks()
            finally:
                app.destroy()

            saved = AppConfig.load(cfg_path)
            self.assertEqual(saved.vision.mode, "smart")
            self.assertTrue(saved.action.double_click_confirm)
            self.assertAlmostEqual(saved.action.double_click_interval, 0.35, places=2)

    def test_ui_app_theme_tabs_widgets_and_no_clipping(self) -> None:
        """验证 V3.0 UI：宣纸/青瓷/墨砚三主题切换、四分页切换、自绘控件同步、棋盘无 AI 丑字以及默认尺寸下零裁切。"""
        from core.controller import AUTO_COLOR
        from ui.app import GomokuConnectorApp
        from ui.theme import CELADON_THEME, INK_THEME, PAPER_THEME

        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "refactor_ui_config.json"
            root = tk.Tk()
            root.withdraw()
            app = GomokuConnectorApp(root=root, config_path=cfg_path, enable_hotkeys=False)
            try:
                # 1) 三主题循环切换：宣纸浅色 -> 青瓷宋韵 -> 墨砚深色 -> 宣纸浅色
                self.assertEqual(app.theme_name, "paper")
                self.assertEqual(app.current_theme, PAPER_THEME)
                self.assertEqual(app.root.cget("bg"), PAPER_THEME.bg_root)
                self.assertEqual(app.btn_theme.cget("text"), "宣纸浅色")

                app.toggle_theme()
                self.assertEqual(app.theme_name, "celadon")
                self.assertEqual(app.current_theme, CELADON_THEME)
                self.assertEqual(app.root.cget("bg"), CELADON_THEME.bg_root)
                self.assertEqual(app.btn_theme.cget("text"), "青瓷宋韵")
                self.assertEqual(app.config.ui_theme, "celadon")

                app.toggle_theme()
                self.assertEqual(app.theme_name, "ink")
                self.assertEqual(app.current_theme, INK_THEME)
                self.assertEqual(app.root.cget("bg"), INK_THEME.bg_root)
                self.assertEqual(app.btn_theme.cget("text"), "墨砚深色")
                self.assertEqual(app.config.ui_theme, "ink")

                app.toggle_theme()
                self.assertEqual(app.theme_name, "paper")
                self.assertEqual(app.current_theme, PAPER_THEME)
                self.assertEqual(app.root.cget("bg"), PAPER_THEME.bg_root)
                self.assertEqual(app.btn_theme.cget("text"), "宣纸浅色")

                # 2) 四分页切换（动态 / 复盘 / 引擎 / 视觉）同步
                self.assertEqual(app.var_active_tab.get(), "activity")
                for tab_key in ("review", "engine", "vision", "activity"):
                    app.seg_tab.set(tab_key, trigger_command=True)
                    self.assertEqual(app.var_active_tab.get(), tab_key)
                    self.assertTrue(app._tab_frames[tab_key].winfo_manager())
                    for other_key, frame in app._tab_frames.items():
                        if other_key != tab_key:
                            self.assertFalse(frame.winfo_manager())

                # 3) ToggleSwitch 双向同步（后台无感、双击确认）
                init_bg = bool(app.var_background_mode.get())
                app.sw_background.toggle()
                self.assertEqual(bool(app.var_background_mode.get()), not init_bg)
                self.assertEqual(bool(app.config.action.background_mode), not init_bg)
                app.sw_background.set(init_bg, trigger_command=True)
                self.assertEqual(bool(app.var_background_mode.get()), init_bg)

                app.sw_double_click.set(False, trigger_command=True)
                self.assertFalse(app.var_double_click.get())
                self.assertFalse(app.config.action.double_click_confirm)
                app.sw_double_click.set(True, trigger_command=True)
                self.assertTrue(app.var_double_click.get())
                self.assertTrue(app.config.action.double_click_confirm)

                # 4) SegmentedControl 同步（执棋/模式/视图/引擎类型）
                app.seg_ai_color.set(AUTO_COLOR, trigger_command=True)
                self.assertEqual(app.var_ai_color.get(), AUTO_COLOR)
                self.assertEqual(app.config.action.ai_color, AUTO_COLOR)
                self.assertTrue(app._auto_side_bar.winfo_manager())

                app.seg_ai_color.set(WHITE, trigger_command=True)
                self.assertEqual(app.var_ai_color.get(), WHITE)
                self.assertFalse(app._auto_side_bar.winfo_manager())

                app.seg_action_mode.set("assist", trigger_command=True)
                self.assertEqual(app.config.action.mode, "assist")
                app.seg_action_mode.set("auto", trigger_command=True)
                self.assertEqual(app.config.action.mode, "auto")

                app.seg_engine_type.set("gomocup", trigger_command=True)
                self.assertEqual(app.config.engine.engine_type, "gomocup")
                app.seg_engine_type.set("builtin", trigger_command=True)
                self.assertEqual(app.config.engine.engine_type, "builtin")

                # 5) 棋盘渲染含 10 子 + 推荐落点且不印丑陋 "AI" 大字
                board = _empty_board()
                for idx, (x, y, c) in enumerate((
                    (7, 7, BLACK), (8, 7, WHITE), (8, 6, BLACK), (6, 8, WHITE),
                    (6, 6, BLACK), (7, 6, WHITE), (7, 8, BLACK), (7, 9, WHITE),
                    (9, 7, BLACK), (6, 7, WHITE),
                )):
                    board[y][x] = c
                snap = ControllerSnapshot(
                    running=True,
                    status_text="测试连线状态",
                    board=board,
                    black_count=5,
                    white_count=5,
                    recommended_move=EngineMove(x=9, y=5, score=320, depth=8, elapsed_ms=28, info="test"),
                    last_played=(6, 7),
                    winner=EMPTY,
                    resolved_ai_color=BLACK,
                )
                app._on_controller_snapshot(snap)
                app._drain_ui_queue()
                root.update_idletasks()
                canvas = app.board_canvas.canvas
                canvas_texts = [
                    canvas.itemcget(item_id, "text")
                    for item_id in canvas.find_all()
                    if canvas.type(item_id) == "text"
                ]
                self.assertNotIn("AI", canvas_texts)

                # 6) 默认窗口尺寸 + 展开自动执棋栏下，全部 4 个分页均 0 垂直裁切
                app.seg_ai_color.set(AUTO_COLOR, trigger_command=True)
                root.geometry("1240x830")
                root.update_idletasks()

                app.set_tab("activity")
                root.update_idletasks()
                cont_h = app._tab_container.winfo_height()
                if cont_h > 50:
                    clear_bottom = app.btn_clear_log.winfo_y() + app.btn_clear_log.winfo_height()
                    footer_y = app.btn_clear_log.master.winfo_y()
                    self.assertLessEqual(footer_y + clear_bottom, cont_h + 2, "动态页底部清空按钮不应被裁切")

                app.set_tab("review")
                root.update_idletasks()
                cont_h = app._tab_container.winfo_height()
                if cont_h > 50:
                    hum_bottom = app.sw_humanize.winfo_y() + app.sw_humanize.winfo_height()
                    self.assertLessEqual(hum_bottom, cont_h + 2, "复盘页底部拟人节奏开关不应被裁切")

                app.set_tab("engine")
                root.update_idletasks()
                self.assertTrue(hasattr(app, "btn_install_rapfi"))
                cont_h = app._tab_container.winfo_height()
                if cont_h > 50:
                    save_bottom = app.btn_save_engine_cfg.winfo_y() + app.btn_save_engine_cfg.winfo_height()
                    self.assertLessEqual(save_bottom, cont_h + 2, "引擎页底部保存按钮不应被裁切")

                app.set_tab("vision")
                root.update_idletasks()
                cont_h = app._tab_container.winfo_height()
                if cont_h > 50:
                    vis_frame = app._tab_frames["vision"]
                    self.assertLessEqual(vis_frame.winfo_height(), cont_h + 2, "视觉页容器高度不应越界")
            finally:
                app.destroy()

    def test_ui_app_v3_mini_mode_replay_winrate_and_hint_overlay(self) -> None:
        """验证 V3.0：迷你悬浮模式、复盘步进、WinrateBar/WinrateChart 渲染与 ScreenHintOverlay 生命周期。"""
        from ui.app import GomokuConnectorApp
        from ui.hint_overlay import ScreenHintOverlay
        from ui.theme import THEMES

        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "v3_ui_config.json"
            root = tk.Tk()
            root.withdraw()
            app = GomokuConnectorApp(root=root, config_path=cfg_path, enable_hotkeys=False)
            try:
                # 1) 构造 6 手真实棋谱并推送快照，验证 WinrateBar / WinrateChart / 手数显示
                sample_moves = [
                    (7, 7, BLACK, 0.54, "黑优 +0.5"),
                    (8, 7, WHITE, 0.51, "均势"),
                    (8, 6, BLACK, 0.62, "黑优 +1.8"),
                    (6, 8, WHITE, 0.59, "黑优 +1.3"),
                    (6, 6, BLACK, 0.72, "黑优 +3.6"),
                    (7, 6, WHITE, 0.78, "黑优 +4.8"),
                ]
                rec = app.controller.current_record
                rec.clear()
                rec.engine_name = "Rapfi AVX2"
                for x, y, c, wr, txt in sample_moves:
                    rec.add_move(x, y, c, elapsed_ms=32, black_winrate=wr, eval_text=txt, depth=24)

                board = rec.board_at_step(6)
                move_nums = rec.move_numbers_at_step(6)
                snap = ControllerSnapshot(
                    running=True,
                    status_text="等待对手落子",
                    board=board,
                    black_count=3,
                    white_count=3,
                    recommended_move=EngineMove(
                        x=9,
                        y=5,
                        score=480,
                        depth=24,
                        elapsed_ms=35,
                        info="MESSAGE Speed 420K | Depth 24-35 | Eval +480",
                    ),
                    last_played=(7, 6),
                    winner=EMPTY,
                    resolved_ai_color=BLACK,
                    black_winrate=0.78,
                    eval_text="黑优 +4.8",
                    winrate_history=rec.winrate_series(),
                    move_numbers=move_nums,
                    move_count=6,
                    recommended_screen_pos=(420, 320),
                )
                app._on_controller_snapshot(snap)
                app._drain_ui_queue()
                root.update_idletasks()

                self.assertAlmostEqual(app.winrate_bar.get_winrate(), 0.78, places=2)
                self.assertEqual(app.lbl_replay_step.cget("text"), "第 6 / 6 手")

                # 2) 手数开关切换
                app.set_show_move_numbers(True)
                self.assertTrue(app.board_canvas.show_move_numbers)
                app.set_show_move_numbers(False)
                self.assertFalse(app.board_canvas.show_move_numbers)
                app.set_show_move_numbers(True)

                # 3) 复盘步进：|<、>、曲线点击、<、>| 回实况
                app._on_replay_first()
                self.assertEqual(app.replay_step, 0)
                self.assertEqual(app.lbl_replay_step.cget("text"), "第 0 / 6 手")
                app._on_replay_next()
                self.assertEqual(app.replay_step, 1)
                app._on_chart_select_step(4)
                self.assertEqual(app.replay_step, 4)
                self.assertAlmostEqual(app.winrate_bar.get_winrate(), 0.59, places=2)
                app._on_replay_prev()
                self.assertEqual(app.replay_step, 3)
                app._on_replay_live()
                self.assertIsNone(app.replay_step)
                self.assertAlmostEqual(app.winrate_bar.get_winrate(), 0.78, places=2)

                # 4) WinrateBar 与 WinrateChart 三主题切换渲染无报错
                app.set_tab("review")
                for tname in ("paper", "celadon", "ink", "paper"):
                    app.set_theme(tname)
                    app.winrate_bar.set_winrate(0.82, "黑 +M3")
                    app.winrate_chart.set_series(rec.winrate_series(), current_step=3)
                    app.winrate_bar.apply_theme(THEMES[tname])
                    app.winrate_chart.apply_theme(THEMES[tname])
                    root.update_idletasks()

                # 5) 迷你悬浮模式双向切换
                self.assertFalse(app.is_mini_mode)
                app.set_mini_mode(True)
                root.update_idletasks()
                self.assertTrue(app.is_mini_mode)
                self.assertTrue(bool(app.root.attributes("-topmost")))

                app.toggle_mini_mode()
                root.update_idletasks()
                self.assertFalse(app.is_mini_mode)

                # 6) ScreenHintOverlay 启停、隐藏与重复销毁零报错 + App 联动
                overlay = ScreenHintOverlay(root)
                overlay.show_at(320, 240, radius=20)
                root.update_idletasks()
                self.assertTrue(overlay.is_visible)
                overlay.hide()
                self.assertFalse(overlay.is_visible)
                overlay.destroy()
                overlay.destroy()
                self.assertFalse(overlay.is_visible)

                app.seg_action_mode.set("assist", trigger_command=True)
                app.sw_overlay_hint.set(True, trigger_command=True)
                app._sync_hint_overlay()
                root.update_idletasks()
                if app._hint_overlay is not None:
                    self.assertTrue(app._hint_overlay.is_visible)
                app.sw_overlay_hint.set(False, trigger_command=True)
                app._sync_hint_overlay()
                if app._hint_overlay is not None:
                    self.assertFalse(app._hint_overlay.is_visible)
            finally:
                app.destroy()

    def test_sandbox_board_non_blocking_init_interactions_and_destroy(self) -> None:
        import test_board

        args = test_board.parse_args(["--skin", "dark", "--opponent", "white"])
        self.assertEqual(args.skin, "dark")
        self.assertEqual(args.opponent, "white")

        root = tk.Tk()
        root.withdraw()
        app = test_board.GomokuTestBoardApp(root, skin="wood", opponent="off")
        try:
            # 落子 + 切肤保留盘面 + 悔棋
            self.assertTrue(app.place_stone(7, 7))
            self.assertTrue(app.place_stone(7, 8))
            self.assertEqual(app.black_count, 1)
            self.assertEqual(app.white_count, 1)

            for sk in ("green", "dark", "wood"):
                app.set_skin(sk)
                self.assertEqual(app.skin_key, sk)
                self.assertEqual(app.board[7][7], BLACK)

            self.assertTrue(app.undo())
            self.assertEqual(app.white_count, 0)

            # 陪练机器人选点验证
            bot = test_board.SimpleSparringBot(seed=7)
            mv = bot.choose_move(app.board, WHITE)
            self.assertIsNotNone(mv)
            assert mv is not None
            self.assertEqual(app.board[mv[1]][mv[0]], EMPTY)

            # 重开 + 五连划线检测
            app.restart()
            self.assertEqual(app.black_count, 0)
            for i in range(5):
                app.place_stone(3 + i, 5)
                if i < 4:
                    app.place_stone(3 + i, 6)
            self.assertEqual(app.winner, BLACK)
            self.assertIsNotNone(app.winning_line)
            assert app.winning_line is not None
            self.assertEqual(len(app.winning_line), 5)
            root.update_idletasks()
        finally:
            app.destroy()

    def test_download_rapfi_helper_cli_offline_and_network_fallback(self) -> None:
        from tools import download_rapfi_helper as helper

        cpu = helper.detect_cpu_info()
        self.assertIn("recommended_build", cpu)
        self.assertIn("is_64bit", cpu)

        with tempfile.TemporaryDirectory() as td:
            eng_dir = Path(td) / "engines"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = helper.main(["--offline", "--engines-dir", str(eng_dir), "--init-dir"])
            self.assertEqual(rc, 0)
            self.assertTrue(eng_dir.is_dir())
            out = buf.getvalue()
            self.assertIn("离线模式", out)
            self.assertIn("手动下载与放置指引", out)

            # 放一个模拟 exe + 权重文件，校验 scan_local_engines
            (eng_dir / "pbrain-rapfi-windows-x64-avx2.exe").write_bytes(b"MZ")
            (eng_dir / "mix9s.bin.lz4").write_bytes(b"00")
            (eng_dir / "config.toml").write_text("", encoding="utf-8")
            scanned = helper.scan_local_engines(eng_dir)
            self.assertEqual(len(scanned["gomocup_candidates"]), 1)
            self.assertEqual(len(scanned["weight_files"]), 1)
            self.assertEqual(len(scanned["config_files"]), 1)

            # 模拟网络异常时的优雅回退（返回 0 且提示手动指引）
            buf2 = io.StringIO()
            with (
                mock.patch.object(helper, "fetch_github_releases", side_effect=RuntimeError("network down")),
                redirect_stdout(buf2),
            ):
                rc2 = helper.main(["--engines-dir", str(eng_dir)])
            self.assertEqual(rc2, 0)
            self.assertIn("在线查询失败", buf2.getvalue())


class TestReadmeAndLaunchersConsistency(unittest.TestCase):
    """核对 README.md、批处理启动脚本与实际文件路径/命令行参数完全一致。"""

    def test_readme_files_cli_flags_and_hotkeys_match_reality(self) -> None:
        readme_path = PROJECT_ROOT / "README.md"
        self.assertTrue(readme_path.is_file())
        readme = readme_path.read_text(encoding="utf-8")

        # 1. 文档中提到的关键文件全部真实存在
        expected_paths = [
            "main.py",
            "test_board.py",
            "start.bat",
            "start_test_board.bat",
            "requirements.txt",
            "README.md",
            "core/config.py",
            "core/engine_base.py",
            "core/opening_book.py",
            "core/builtin_ai.py",
            "core/gomocup_engine.py",
            "core/vision.py",
            "core/auto_detect.py",
            "core/hotkeys.py",
            "core/controller.py",
            "ui/app.py",
            "ui/overlay.py",
            "tools/download_rapfi_helper.py",
            "tests/test_core.py",
            "tests/test_integration.py",
        ]
        for rel in expected_paths:
            self.assertTrue((PROJECT_ROOT / rel).is_file(), f"README 引用路径不存在: {rel}")

        # 2. README 中提到的 CLI 参数与热键与实际脚本一致
        self.assertIn("--skin green", readme)
        self.assertIn("--skin dark --opponent white", readme)
        self.assertIn("tools/download_rapfi_helper.py --init-dir", readme)
        self.assertIn("--offline", readme)
        self.assertIn("python -m unittest discover -s tests -v", readme)
        for hk in ("F8", "F9", "F10"):
            self.assertIn(hk, readme)

        # 3. 核对 start.bat 与 start_test_board.bat（无 BOM、UTF-8 友好、调用正确入口）
        for bat_name, target_py in (("start.bat", "main.py"), ("start_test_board.bat", "test_board.py")):
            bat_path = PROJECT_ROOT / bat_name
            raw_bytes = bat_path.read_bytes()
            self.assertFalse(raw_bytes.startswith(b"\xef\xbb\xbf"), f"{bat_name} 不应含 UTF-8 BOM")
            text = raw_bytes.decode("utf-8")
            self.assertIn("chcp 65001", text)
            self.assertIn(target_py, text)
            self.assertIn("requirements.txt", text)

    def test_oss_release_files_gitignore_and_windows_ci_consistency(self) -> None:
        """核对开源发布必备文件（.gitignore / LICENSE / CI / README / Windows-only / 防隐私误追踪）。"""
        gitignore_path = PROJECT_ROOT / ".gitignore"
        license_path = PROJECT_ROOT / "LICENSE"
        ci_path = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"
        readme_path = PROJECT_ROOT / "README.md"

        for p in (gitignore_path, license_path, ci_path, readme_path, PROJECT_ROOT / "build_exe.py"):
            self.assertTrue(p.is_file(), f"缺少发布文件: {p}")

        gi_lines = {line.strip() for line in gitignore_path.read_text(encoding="utf-8").splitlines() if line.strip()}
        for required_ignore in (
            "__pycache__/",
            "engines/",
            "config.json",
            "connector.log",
            "records/",
            "profiles/*.json",
            "build/",
            "dist/",
            "release_dist/",
            "*.spec",
            "!docs/screenshots/*.png",
        ):
            self.assertIn(required_ignore, gi_lines, f".gitignore 缺少规则: {required_ignore}")

        license_text = license_path.read_text(encoding="utf-8")
        self.assertIn("MIT License", license_text)
        self.assertIn("2026", license_text)

        ci_text = ci_path.read_text(encoding="utf-8")
        self.assertIn("windows-latest", ci_text)
        self.assertNotIn("macos", ci_text.lower())
        self.assertIn("python -W error -m unittest discover -s tests -v", ci_text)

        readme_text = readme_path.read_text(encoding="utf-8")
        self.assertNotIn("macos", readme_text.lower())
        for shot in (
            "docs/screenshots/theme_paper.png",
            "docs/screenshots/theme_celadon.png",
            "docs/screenshots/theme_ink.png",
        ):
            self.assertIn(shot, readme_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
