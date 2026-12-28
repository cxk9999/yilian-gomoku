"""核心模块单元测试：覆盖 config、engine_base、gomocup_engine、vision 与 controller。"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import (  # noqa: E402
    ActionConfig,
    AppConfig,
    BoardRegion,
    EngineConfig,
    VisionConfig,
)
from core.controller import ConnectorController, ControllerSnapshot  # noqa: E402
from core.engine_base import (  # noqa: E402
    BLACK,
    EMPTY,
    WHITE,
    BaseEngine,
    EngineMove,
    check_winner,
)
from core.eval_parser import EvalMetrics, parse_engine_eval  # noqa: E402
from core.game_record import GameRecord, MoveEntry  # noqa: E402
from core.gomocup_engine import GomocupEngine  # noqa: E402
from core import paths as app_paths  # noqa: E402
from core.profiles import ProfileManager, sanitize_profile_name  # noqa: E402
from core import rapfi_installer  # noqa: E402
from core.vision import BoardVision, recognize_board_from_image  # noqa: E402
from core import window_binder  # noqa: E402


def render_wechat_style_board(
    board: list[list[int]],
    skin: str,
    cell_size: int = 38,
    pad: int = 24,
    add_markers: bool = True,
) -> tuple[np.ndarray, int, float, float]:
    """合成逼真的微信小程序风格 15x15 棋盘，支持木纹/墨绿/暗黑三皮肤及中心红点/高光/绿框干扰。"""
    n = len(board)
    width_span = float((n - 1) * cell_size)
    height_span = float((n - 1) * cell_size)
    img_w = int(width_span + 2 * pad)
    img_h = int(height_span + 2 * pad)

    rng = np.random.default_rng(2026)

    if skin == "wood":
        base_rgb = np.array([218, 178, 118], dtype=np.float32)
        line_rgb = (78, 54, 28)
        black_rgb = (22, 24, 26)
        white_rgb = (242, 243, 240)
        # 生成带木纹条带与细微噪声的底板
        yy, xx = np.mgrid[0:img_h, 0:img_w]
        grain = 7.0 * np.sin(yy * 0.14 + 0.02 * xx) + 3.5 * np.sin(yy * 0.37)
        noise = rng.normal(0.0, 2.2, size=(img_h, img_w))
        img_f = base_rgb[None, None, :] + (grain + noise)[:, :, None]
        img = np.clip(img_f, 0, 255).astype(np.uint8)
    elif skin == "green":
        base_rgb = np.array([34, 96, 62], dtype=np.float32)
        line_rgb = (18, 52, 34)
        black_rgb = (18, 20, 22)
        white_rgb = (240, 244, 242)
        noise = rng.normal(0.0, 1.8, size=(img_h, img_w, 1))
        img = np.clip(base_rgb[None, None, :] + noise, 0, 255).astype(np.uint8)
    elif skin == "dark":
        base_rgb = np.array([56, 62, 76], dtype=np.float32)
        line_rgb = (108, 118, 134)
        black_rgb = (14, 15, 19)
        white_rgb = (236, 238, 244)
        noise = rng.normal(0.0, 1.5, size=(img_h, img_w, 1))
        img = np.clip(base_rgb[None, None, :] + noise, 0, 255).astype(np.uint8)
    else:
        raise ValueError(f"Unsupported skin: {skin}")

    # 绘制 1px 网格线与星位
    for i in range(n):
        pos = int(round(pad + i * cell_size))
        cv2.line(img, (pad, pos), (int(pad + width_span), pos), line_rgb, 1)
        cv2.line(img, (pos, pad), (pos, int(pad + height_span)), line_rgb, 1)

    if n == 15:
        for sx, sy in ((3, 3), (3, 11), (11, 3), (11, 11), (7, 7)):
            cx = int(round(pad + sx * cell_size))
            cy = int(round(pad + sy * cell_size))
            cv2.circle(img, (cx, cy), 3, line_rgb, -1)

    stone_r = max(10, int(round(cell_size * 0.43)))
    stone_idx = 0
    for row in range(n):
        for col in range(n):
            val = board[row][col]
            if val == EMPTY:
                continue
            stone_idx += 1
            cx = int(round(pad + col * cell_size))
            cy = int(round(pad + row * cell_size))
            if val == BLACK:
                cv2.circle(img, (cx, cy), stone_r, black_rgb, -1, cv2.LINE_AA)
                cv2.circle(img, (cx, cy), stone_r, (48, 50, 56), 1, cv2.LINE_AA)
                if add_markers:
                    # 中心亮红落子点 / 白色反光高光 / 绿色选框（交替施加在每颗棋子上）
                    if stone_idx % 3 == 1:
                        # 中心亮红落子标记点
                        cv2.circle(img, (cx, cy), max(3, int(round(cell_size * 0.12))), (245, 38, 38), -1)
                    elif stone_idx % 3 == 2:
                        # 中心白色反光高光
                        cv2.circle(img, (cx - 1, cy - 1), max(3, int(round(cell_size * 0.13))), (252, 252, 255), -1)
                    else:
                        # 中心红点 + 外部绿色选框（模拟微信小程序落子确认框）
                        cv2.circle(img, (cx, cy), max(3, int(round(cell_size * 0.11))), (240, 35, 35), -1)
                        box_r = max(6, int(round(cell_size * 0.44)))
                        cv2.rectangle(img, (cx - box_r, cy - box_r), (cx + box_r, cy + box_r), (32, 225, 80), 1)
            elif val == WHITE:
                cv2.circle(img, (cx, cy), stone_r, white_rgb, -1, cv2.LINE_AA)
                cv2.circle(img, (cx, cy), stone_r, (165, 168, 175), 1, cv2.LINE_AA)
                if add_markers:
                    if stone_idx % 3 == 1:
                        # 中心亮红落子标记点
                        cv2.circle(img, (cx, cy), max(3, int(round(cell_size * 0.12))), (245, 35, 35), -1)
                    elif stone_idx % 3 == 2:
                        # 中心白色强高光 + 内部绿色选框
                        cv2.circle(img, (cx, cy), max(3, int(round(cell_size * 0.12))), (255, 255, 255), -1)
                        box_r = max(4, int(round(cell_size * 0.14)))
                        cv2.rectangle(img, (cx - box_r, cy - box_r), (cx + box_r, cy + box_r), (32, 225, 80), 1)
                    else:
                        # 外部绿色选框 + 中心红点
                        cv2.circle(img, (cx, cy), max(3, int(round(cell_size * 0.11))), (245, 42, 42), -1)
                        box_r = max(6, int(round(cell_size * 0.44)))
                        cv2.rectangle(img, (cx - box_r, cy - box_r), (cx + box_r, cy + box_r), (32, 225, 80), 1)

    return img, pad, width_span, height_span


def render_synthetic_board(
    board: list[list[int]],
    bg_rgb: tuple[int, int, int],
    line_rgb: tuple[int, int, int],
    black_rgb: tuple[int, int, int],
    white_rgb: tuple[int, int, int],
    cell_size: int = 36,
    pad: int = 24,
) -> tuple[np.ndarray, int, float, float]:
    """合成标准 15x15 五子棋 RGB 图像，返回 (rgb_img, pad, width_span, height_span)。"""
    n = len(board)
    width_span = float((n - 1) * cell_size)
    height_span = float((n - 1) * cell_size)
    img_w = int(width_span + 2 * pad)
    img_h = int(height_span + 2 * pad)

    img = np.zeros((img_h, img_w, 3), dtype=np.uint8)
    img[:, :] = bg_rgb

    # 绘制网格线（1px，接近真实棋盘）
    for i in range(n):
        pos = int(round(pad + i * cell_size))
        cv2.line(img, (pad, pos), (int(pad + width_span), pos), line_rgb, 1)
        cv2.line(img, (pos, pad), (pos, int(pad + height_span)), line_rgb, 1)

    # 星位
    if n == 15:
        for sx, sy in ((3, 3), (3, 11), (11, 3), (11, 11), (7, 7)):
            cx = int(round(pad + sx * cell_size))
            cy = int(round(pad + sy * cell_size))
            cv2.circle(img, (cx, cy), 3, line_rgb, -1)

    # 绘制棋子（带轻微边缘轮廓，模拟真实棋子）
    stone_r = max(8, cell_size // 2 - 3)
    for row in range(n):
        for col in range(n):
            val = board[row][col]
            if val == EMPTY:
                continue
            cx = int(round(pad + col * cell_size))
            cy = int(round(pad + row * cell_size))
            if val == BLACK:
                cv2.circle(img, (cx, cy), stone_r, black_rgb, -1)
                cv2.circle(img, (cx, cy), stone_r, (45, 45, 45), 1)
            elif val == WHITE:
                cv2.circle(img, (cx, cy), stone_r, white_rgb, -1)
                cv2.circle(img, (cx, cy), stone_r, (180, 180, 180), 1)

    return img, pad, width_span, height_span


MOCK_GOMOCUP_SCRIPT = r'''
import json
import sys
from pathlib import Path

log_path = Path(__file__).with_suffix(".log.json")
events = []

def save_events():
    log_path.write_text(json.dumps(events, ensure_ascii=False), encoding="utf-8")

in_board = False
board_entries = []

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    events.append(line)
    save_events()

    upper = line.upper()
    if in_board:
        if upper == "DONE":
            in_board = False
            # 根据棋盘记录验证并返回一个空位坐标
            occupied = {(x, y) for x, y, _ in board_entries}
            if len(board_entries) == 999:
                print("ERROR simulated error", flush=True)
                continue
            # 发出标准 MESSAGE/DEBUG 行以测试深度与评分解析
            if any(f == 2 for _, _, f in board_entries):
                print("MESSAGE depth 12 ev +350 nodes 12345", flush=True)
                print("DEBUG pv 7,8 7,7", flush=True)
                target = (7, 8) if (7, 8) not in occupied else (6, 6)
            else:
                print("INFO depth 8 score -120", flush=True)
                target = (7, 7) if (7, 7) not in occupied else (8, 8)
            print(f"{target[0]},{target[1]}", flush=True)
        else:
            parts = line.split(",")
            if len(parts) == 3:
                board_entries.append((int(parts[0]), int(parts[1]), int(parts[2])))
        continue

    if upper.startswith("START"):
        print("OK", flush=True)
    elif upper.startswith("INFO"):
        pass
    elif upper == "BOARD":
        in_board = True
        board_entries = []
    elif upper == "END":
        break
'''

MOCK_ERROR_SCRIPT = r'''
import sys
for raw in sys.stdin:
    line = raw.strip().upper()
    if line.startswith("START"):
        print("OK", flush=True)
    elif line == "DONE":
        print("ERROR illegal board state", flush=True)
    elif line == "END":
        break
'''


def _create_mock_engine_executable(tmp_dir: Path, name: str, script_body: str) -> tuple[Path, Path]:
    """创建可由 subprocess.Popen([exe_path]) 直接启动的跨平台 mock 引擎。"""
    py_file = tmp_dir / f"{name}.py"
    py_file.write_text(script_body, encoding="utf-8")

    if os.name == "nt":
        bat_file = tmp_dir / f"{name}.bat"
        bat_file.write_text(
            f'@echo off\r\n"{sys.executable}" -u "{py_file}"\r\n',
            encoding="utf-8",
        )
        return bat_file, py_file
    else:
        py_file.write_text(f"#!{sys.executable}\n{script_body}", encoding="utf-8")
        st = os.stat(py_file)
        os.chmod(py_file, st.st_mode | stat.S_IEXEC)
        return py_file, py_file


class TestConfig(unittest.TestCase):
    """测试 core/config.py 序列化、反序列化与校验。"""

    def test_board_region_is_valid(self) -> None:
        self.assertFalse(BoardRegion(0, 0, 0, 0).is_valid)
        self.assertFalse(BoardRegion(100, 100, 199, 250).is_valid)
        self.assertFalse(BoardRegion(100, 100, 250, 199).is_valid)
        self.assertFalse(BoardRegion(300, 300, 100, 100).is_valid)
        self.assertTrue(BoardRegion(100, 100, 200, 200).is_valid)
        self.assertTrue(BoardRegion(50, 80, 650, 680).is_valid)

    def test_app_config_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "config.json"
            original = AppConfig(
                region=BoardRegion(x1=120, y1=140, x2=680, y2=700),
                vision=VisionConfig(
                    board_size=15,
                    mode="color",
                    black_luma_max=72,
                    white_luma_min=195,
                    black_rgb=[18, 20, 22],
                    white_rgb=[240, 242, 244],
                    empty_rgb=[45, 110, 68],
                    color_margin=1.25,
                    patch_radius=5,
                    stable_frames=3,
                    poll_interval=0.15,
                ),
                engine=EngineConfig(
                    engine_type="gomocup",
                    gomocup_path=r"C:\engines\rapfi.exe",
                    think_time_ms=2500,
                    builtin_depth=5,
                    rule=4,
                ),
                action=ActionConfig(
                    mode="assist",
                    ai_color=WHITE,
                    click_delay=0.2,
                    post_click_wait=0.7,
                    move_away_after_click=False,
                ),
            )
            original.save(cfg_path)
            self.assertTrue(cfg_path.exists())

            loaded = AppConfig.load(cfg_path)
            self.assertEqual(loaded, original)

    def test_app_config_load_missing_or_corrupt_returns_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "does_not_exist.json"
            default_cfg = AppConfig.load(missing)
            self.assertEqual(default_cfg, AppConfig())

            corrupt = Path(td) / "corrupt.json"
            corrupt.write_text("{not valid json!!!", encoding="utf-8")
            recovered = AppConfig.load(corrupt)
            self.assertEqual(recovered, AppConfig())

    def test_v2_defaults_and_forward_backward_compat_load(self) -> None:
        cfg = AppConfig()
        self.assertEqual(cfg.vision.mode, "smart")
        self.assertTrue(cfg.action.double_click_confirm)
        self.assertAlmostEqual(cfg.action.double_click_interval, 0.20, places=2)
        self.assertEqual(cfg.region.window_hwnd, 0)
        self.assertEqual(cfg.region.window_title, "")

        with tempfile.TemporaryDirectory() as td:
            # 1) 旧版 config.json（缺少 V2.0 新增字段）+ 未来未知字段 -> 安全加载且自动补默认
            legacy_path = Path(td) / "legacy.json"
            legacy_payload = {
                "region": {"x1": 10, "y1": 20, "x2": 510, "y2": 520, "future_field": 999},
                "vision": {"board_size": 15, "mode": "luma", "unknown_v3": True},
                "engine": {"engine_type": "builtin", "builtin_depth": 5},
                "action": {"mode": "auto", "ai_color": BLACK, "legacy_extra": "ignore"},
            }
            legacy_path.write_text(json.dumps(legacy_payload), encoding="utf-8")
            loaded = AppConfig.load(legacy_path)
            self.assertEqual(loaded.region.x1, 10)
            self.assertEqual(loaded.region.window_hwnd, 0)
            self.assertEqual(loaded.vision.mode, "luma")
            self.assertTrue(loaded.action.double_click_confirm)
            self.assertAlmostEqual(loaded.action.double_click_interval, 0.20, places=2)

            # 2) 包含全部 V2.0 新字段的序列化往返
            v2_path = Path(td) / "v2.json"
            v2_cfg = AppConfig(
                region=BoardRegion(
                    x1=120, y1=140, x2=620, y2=640,
                    window_hwnd=123456, window_title="微信五子棋",
                    rel_x1=20, rel_y1=40, rel_x2=520, rel_y2=540,
                ),
                vision=VisionConfig(mode="smart"),
                action=ActionConfig(double_click_confirm=False, double_click_interval=0.35),
            )
            v2_cfg.save(v2_path)
            v2_loaded = AppConfig.load(v2_path)
            self.assertEqual(v2_loaded, v2_cfg)

    def test_v3_defaults_roundtrip_and_invalid_theme_fallback(self) -> None:
        cfg = AppConfig()
        self.assertEqual(cfg.ui_theme, "paper")
        self.assertTrue(cfg.show_move_numbers)
        self.assertEqual(cfg.active_profile, "")
        self.assertFalse(cfg.action.humanize_delay)
        self.assertAlmostEqual(cfg.action.humanize_min_sec, 0.35, places=2)
        self.assertAlmostEqual(cfg.action.humanize_max_sec, 1.15, places=2)
        self.assertEqual(cfg.action.humanize_jitter_px, 2)
        self.assertFalse(cfg.action.show_overlay_hint)

        with tempfile.TemporaryDirectory() as td:
            v3_path = Path(td) / "v3.json"
            v3_cfg = AppConfig(
                ui_theme="celadon",
                show_move_numbers=False,
                active_profile="微信小程序·欢乐五子棋",
                action=ActionConfig(
                    humanize_delay=True,
                    humanize_min_sec=0.40,
                    humanize_max_sec=0.95,
                    humanize_jitter_px=3,
                    show_overlay_hint=True,
                ),
            )
            v3_cfg.save(v3_path)
            loaded = AppConfig.load(v3_path)
            self.assertEqual(loaded, v3_cfg)

            bad_theme_path = Path(td) / "bad_theme.json"
            bad_theme_path.write_text(
                json.dumps({"ui_theme": "neon_cyberpunk", "show_move_numbers": False}),
                encoding="utf-8",
            )
            fallback = AppConfig.load(bad_theme_path)
            self.assertEqual(fallback.ui_theme, "paper")
            self.assertFalse(fallback.show_move_numbers)


class TestCheckWinner(unittest.TestCase):
    """测试 core/engine_base.py 的四个方向五连胜负判定。"""

    def _empty_board(self, n: int = 15) -> list[list[int]]:
        return [[EMPTY] * n for _ in range(n)]

    def test_empty_and_four_in_a_row_no_winner(self) -> None:
        b = self._empty_board()
        self.assertEqual(check_winner(b), EMPTY)
        for i in range(4):
            b[7][3 + i] = BLACK
            b[3 + i][10] = WHITE
        self.assertEqual(check_winner(b), EMPTY)

    def test_horizontal_five_win(self) -> None:
        for color in (BLACK, WHITE):
            b = self._empty_board()
            for x in range(10, 15):
                b[0][x] = color
            self.assertEqual(check_winner(b), color)

    def test_vertical_five_win(self) -> None:
        for color in (BLACK, WHITE):
            b = self._empty_board()
            for y in range(10, 15):
                b[y][14] = color
            self.assertEqual(check_winner(b), color)

    def test_main_diagonal_five_win(self) -> None:
        for color in (BLACK, WHITE):
            b = self._empty_board()
            for k in range(5):
                b[2 + k][3 + k] = color
            self.assertEqual(check_winner(b), color)

    def test_anti_diagonal_five_win(self) -> None:
        for color in (BLACK, WHITE):
            b = self._empty_board()
            for k in range(5):
                b[10 - k][4 + k] = color
            self.assertEqual(check_winner(b), color)

    def test_overline_six_also_detected(self) -> None:
        b = self._empty_board()
        for k in range(6):
            b[5][k] = BLACK
        self.assertEqual(check_winner(b), BLACK)


class TestGomocupEngine(unittest.TestCase):
    """测试 core/gomocup_engine.py 协议通信、评分/深度解析与进程生命周期。"""

    def test_missing_exe_raises_file_not_found(self) -> None:
        with self.assertRaises(FileNotFoundError):
            GomocupEngine(exe_path=str(PROJECT_ROOT / "nonexistent_engine_xyz.exe"))

    def test_protocol_communication_parsing_and_close(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = Path(td)
            exe_path, py_file = _create_mock_engine_executable(
                tmp_dir, "mock_gomocup", MOCK_GOMOCUP_SCRIPT
            )
            log_file = py_file.with_suffix(".log.json")

            engine = GomocupEngine(
                exe_path=str(exe_path),
                board_size=15,
                rule=1,
                timeout_ms=1500,
            )
            try:
                self.assertIn("mock_gomocup", engine.name)

                # 第一轮：棋盘只有己方(黑)1子 -> mock 走 INFO depth 8 score -120 -> 7,7
                board1 = [[EMPTY] * 15 for _ in range(15)]
                board1[6][6] = BLACK
                move1 = engine.get_best_move(board1, ai_color=BLACK, timeout_ms=1000)
                self.assertEqual((move1.x, move1.y), (7, 7))
                self.assertEqual(move1.depth, 8)
                self.assertEqual(move1.score, -120)
                self.assertGreaterEqual(move1.elapsed_ms, 0)
                self.assertIn("INFO", move1.info)

                # 第二轮：加入对手(白)棋子 -> mock 走 MESSAGE depth 12 ev +350 -> 7,8
                board2 = [row[:] for row in board1]
                board2[7][7] = WHITE
                move2 = engine.get_best_move(board2, ai_color=BLACK, timeout_ms=1200)
                self.assertEqual((move2.x, move2.y), (7, 8))
                self.assertEqual(move2.depth, 12)
                self.assertEqual(move2.score, 350)
                self.assertIn("DEBUG", move2.info)

                proc_ref = engine._proc
                self.assertIsNotNone(proc_ref)
                self.assertIsNone(proc_ref.poll())
            finally:
                engine.close()

            self.assertIsNone(engine._proc)
            # 确认子进程已真正退出
            time.sleep(0.15)
            self.assertIsNotNone(proc_ref.poll())

            # 校验发送给引擎的 Gomocup 协议序列
            events = json.loads(log_file.read_text(encoding="utf-8"))
            self.assertIn("START 15", events)
            self.assertIn("INFO rule 1", events)
            self.assertIn("INFO timeout_turn 1200", events)
            self.assertIn("BOARD", events)
            self.assertIn("6,6,1", events)  # 己方映射为 field=1
            self.assertIn("7,7,2", events)  # 对手映射为 field=2
            self.assertIn("DONE", events)
            self.assertIn("END", events)

    def test_engine_error_response_raises_runtime_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exe_path, _ = _create_mock_engine_executable(
                Path(td), "mock_err", MOCK_ERROR_SCRIPT
            )
            engine = GomocupEngine(exe_path=str(exe_path), board_size=15)
            try:
                board = [[EMPTY] * 15 for _ in range(15)]
                with self.assertRaises(RuntimeError):
                    engine.get_best_move(board, ai_color=BLACK, timeout_ms=800)
            finally:
                engine.close()


class TestVision(unittest.TestCase):
    """测试 core/vision.py 三种主题棋盘识别（luma/color）与 BoardVision 防抖。"""

    def _sample_board_pattern(self) -> list[list[int]]:
        """构造包含四角、四边、星位及中间区域的复杂棋局（黑10子、白9子）。"""
        board = [[EMPTY] * 15 for _ in range(15)]
        blacks = [
            (0, 0), (14, 0), (0, 14), (14, 14),
            (7, 7), (7, 8), (6, 7), (3, 3), (11, 11), (5, 10),
        ]
        whites = [
            (1, 0), (13, 14), (7, 6), (8, 7),
            (6, 6), (3, 11), (11, 3), (9, 5), (2, 12),
        ]
        for x, y in blacks:
            board[y][x] = BLACK
        for x, y in whites:
            board[y][x] = WHITE
        return board

    def test_recognize_board_three_themes_luma_and_color_100_percent(self) -> None:
        expected = self._sample_board_pattern()
        expected_b = sum(cell == BLACK for row in expected for cell in row)
        expected_w = sum(cell == WHITE for row in expected for cell in row)

        themes = [
            {
                "name": "wood",
                "bg_rgb": (215, 176, 118),
                "line_rgb": (70, 52, 32),
                "black_rgb": (24, 24, 24),
                "white_rgb": (242, 242, 242),
                "luma_black_max": 85,
                "luma_white_min": 185,
            },
            {
                "name": "green",
                "bg_rgb": (64, 140, 86),
                "line_rgb": (28, 65, 38),
                "black_rgb": (20, 22, 20),
                "white_rgb": (240, 242, 240),
                "luma_black_max": 75,
                "luma_white_min": 185,
            },
            {
                "name": "dark",
                "bg_rgb": (62, 68, 82),
                "line_rgb": (105, 115, 130),
                "black_rgb": (12, 12, 16),
                "white_rgb": (236, 238, 244),
                "luma_black_max": 35,
                "luma_white_min": 180,
            },
        ]

        for theme in themes:
            img, pad, w_span, h_span = render_synthetic_board(
                expected,
                bg_rgb=theme["bg_rgb"],
                line_rgb=theme["line_rgb"],
                black_rgb=theme["black_rgb"],
                white_rgb=theme["white_rgb"],
            )

            # 1) luma 模式校验 100% 准确
            with self.subTest(theme=theme["name"], mode="luma"):
                cfg_luma = VisionConfig(
                    board_size=15,
                    mode="luma",
                    black_luma_max=theme["luma_black_max"],
                    white_luma_min=theme["luma_white_min"],
                    patch_radius=4,
                )
                res = recognize_board_from_image(img, pad, w_span, h_span, cfg_luma)
                self.assertEqual(res.board, expected)
                self.assertEqual(res.black_count, expected_b)
                self.assertEqual(res.white_count, expected_w)

            # 2) color 模式校验 100% 准确
            with self.subTest(theme=theme["name"], mode="color"):
                cfg_color = VisionConfig(
                    board_size=15,
                    mode="color",
                    black_rgb=list(theme["black_rgb"]),
                    white_rgb=list(theme["white_rgb"]),
                    empty_rgb=list(theme["bg_rgb"]),
                    color_margin=1.15,
                    patch_radius=4,
                )
                res = recognize_board_from_image(img, pad, w_span, h_span, cfg_color)
                self.assertEqual(res.board, expected)
                self.assertEqual(res.black_count, expected_b)
                self.assertEqual(res.white_count, expected_w)

    def test_board_vision_grid_to_screen_and_invalid_region(self) -> None:
        vision = BoardVision(BoardRegion(100, 200, 660, 760), VisionConfig(board_size=15))
        self.assertEqual(vision.grid_to_screen(0, 0), (100, 200))
        self.assertEqual(vision.grid_to_screen(14, 14), (660, 760))
        self.assertEqual(vision.grid_to_screen(7, 7), (380, 480))

        invalid_vision = BoardVision(BoardRegion(0, 0, 50, 50), VisionConfig())
        with self.assertRaises(ValueError):
            invalid_vision.scan_once()

    def test_board_vision_multi_frame_debounce(self) -> None:
        board_a = [[EMPTY] * 15 for _ in range(15)]
        board_a[7][7] = BLACK

        board_b = [row[:] for row in board_a]
        board_b[7][8] = WHITE

        img_a, pad, w_span, h_span = render_synthetic_board(
            board_a,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )
        img_b, _, _, _ = render_synthetic_board(
            board_b,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )

        region = BoardRegion(100, 100, int(100 + w_span), int(100 + h_span))
        cfg = VisionConfig(board_size=15, mode="luma", patch_radius=4, stable_frames=3)
        vision = BoardVision(region, cfg)

        frames = [img_a, img_a, img_a, img_b, img_a, img_b, img_b, img_b]
        frame_iter = iter(frames)

        with mock.patch("core.vision.grab_screen_rgb", side_effect=lambda *a, **kw: next(frame_iter)):
            # 连续 3 帧 board_a -> 第 3 帧稳定
            r1, s1 = vision.scan_stable()
            r2, s2 = vision.scan_stable()
            r3, s3 = vision.scan_stable()
            self.assertFalse(s1)
            self.assertFalse(s2)
            self.assertTrue(s3)
            self.assertEqual(r3.board, board_a)

            # 抖动（B -> A -> B），前 3 帧均不应稳定
            _, s4 = vision.scan_stable()
            _, s5 = vision.scan_stable()
            _, s6 = vision.scan_stable()
            self.assertFalse(s4)
            self.assertFalse(s5)
            self.assertFalse(s6)

            # 再连续 2 帧 board_b（累计第 3 帧 B）-> 稳定
            _, s7 = vision.scan_stable()
            r8, s8 = vision.scan_stable()
            self.assertFalse(s7)
            self.assertTrue(s8)
            self.assertEqual(r8.board, board_b)

            # reset 后重新计数
            vision.reset()
            self.assertIsNone(vision._last_raw)
            self.assertEqual(vision._stable_count, 0)

    def test_smart_mode_three_skins_with_wechat_markers_100_percent(self) -> None:
        """象棋级 smart 视觉识别：木纹/墨绿/暗黑三皮肤 + 中心红点/白高光/绿选框 100% 准确。"""
        expected = self._sample_board_pattern()
        expected_b = sum(cell == BLACK for row in expected for cell in row)
        expected_w = sum(cell == WHITE for row in expected for cell in row)

        cfg_smart = VisionConfig(board_size=15, mode="smart")
        for skin in ("wood", "green", "dark"):
            with self.subTest(skin=skin):
                img, pad, w_span, h_span = render_wechat_style_board(
                    expected, skin=skin, cell_size=38, pad=24, add_markers=True
                )
                res = recognize_board_from_image(
                    img, pad, w_span, h_span, cfg_smart, with_annotated=True
                )
                self.assertFalse(res.occluded, f"{skin} 皮肤不应误判为遮挡: {res.occlusion_reason}")
                self.assertEqual(res.board, expected, f"{skin} 皮肤 smart 模式存在误识别")
                self.assertEqual(res.black_count, expected_b)
                self.assertEqual(res.white_count, expected_w)
                self.assertIsNotNone(res.annotated_rgb)
                assert res.annotated_rgb is not None
                self.assertEqual(res.annotated_rgb.shape, img.shape)
                self.assertEqual(res.annotated_rgb.dtype, np.uint8)

    def test_smart_mode_popup_and_occlusion_immunity(self) -> None:
        """弹窗与遮挡免疫：纯白结算弹窗、全黑遮罩、半屏白色弹窗均触发 occluded=True 且 0 误报。"""
        base_board = self._sample_board_pattern()
        base_img, pad, w_span, h_span = render_wechat_style_board(
            base_board, skin="wood", cell_size=38, pad=24, add_markers=True
        )
        h, w, _ = base_img.shape
        cfg_smart = VisionConfig(board_size=15, mode="smart")

        # 1) 纯白结算弹窗（含浅灰边框和按钮，模拟真实结算弹窗）
        white_popup = np.full((h, w, 3), 250, dtype=np.uint8)
        cv2.rectangle(white_popup, (w // 4, h // 3), (w * 3 // 4, h * 2 // 3), (225, 228, 235), 2)
        cv2.rectangle(white_popup, (w // 3, h // 2 + 20), (w * 2 // 3, h // 2 + 60), (40, 175, 95), -1)

        # 2) 全黑遮罩
        black_mask = np.full((h, w, 3), 12, dtype=np.uint8)

        # 3) 半屏白色弹窗盖住真实棋盘的下半部分
        half_popup = base_img.copy()
        half_popup[h // 2 :, :, :] = (248, 249, 252)
        cv2.rectangle(half_popup, (20, h // 2 + 12), (w - 20, h - 20), (200, 205, 215), 2)

        for name, occluded_img in (
            ("white_settlement_popup", white_popup),
            ("full_black_mask", black_mask),
            ("half_screen_white_popup", half_popup),
        ):
            with self.subTest(case=name):
                res = recognize_board_from_image(
                    occluded_img, pad, w_span, h_span, cfg_smart, with_annotated=True
                )
                self.assertTrue(res.occluded, f"{name} 应触发 occluded=True")
                self.assertTrue(bool(res.occlusion_reason))
                self.assertEqual(res.black_count, 0, f"{name} 不应误报黑子")
                self.assertEqual(res.white_count, 0, f"{name} 不应误报白子")
                self.assertIsNotNone(res.annotated_rgb)

        # 验证 BoardVision.scan_stable 遇到遮挡时返回 stable=False 且不污染防抖计数
        region = BoardRegion(100, 100, int(100 + w_span), int(100 + h_span))
        vision = BoardVision(region, VisionConfig(board_size=15, mode="smart", stable_frames=2))
        with mock.patch("core.vision.grab_screen_rgb", return_value=half_popup):
            scan_res, is_stable = vision.scan_stable(with_annotated=True)
        self.assertIsNotNone(scan_res)
        assert scan_res is not None
        self.assertTrue(scan_res.occluded)
        self.assertFalse(is_stable)
        self.assertEqual(vision._stable_count, 0)


class TestWindowBinder(unittest.TestCase):
    """测试 core/window_binder.py 数据结构、窗口绑定与偏移跟随逻辑。"""

    def test_window_binding_dataclass_and_non_windows_fallback(self) -> None:
        binding = window_binder.WindowBinding(
            hwnd=1001, title="微信", rel_x1=30, rel_y1=80, rel_x2=530, rel_y2=580
        )
        self.assertEqual(binding.hwnd, 1001)
        self.assertEqual(binding.title, "微信")

        with mock.patch.object(window_binder, "_get_user32", return_value=None):
            self.assertIsNone(window_binder.get_window_rect(1001))
            self.assertIsNone(window_binder.bind_window_for_region(100, 100, 600, 600))
            coords, status = window_binder.resolve_bound_region(binding)
            self.assertIsNone(coords)
            self.assertEqual(status, "invalid")

        # 非法参数校验
        self.assertEqual(
            window_binder.resolve_bound_region(
                window_binder.WindowBinding(0, "", 0, 0, 100, 100)
            ),
            (None, "invalid"),
        )

    def test_bind_and_resolve_window_offset_following_and_states(self) -> None:
        """Mock Win32 user32 API 验证窗口平移 (dx, dy) 跟随与最小化/隐藏/关闭状态。"""
        state = {
            "hwnd": 424242,
            "pid": os.getpid() + 9999,
            "title": "微信五子棋小游戏",
            "class_name": "WeChatMainWndForPC",
            "rect": (200, 120, 1000, 920),
            "is_window": 1,
            "is_iconic": 0,
            "is_visible": 1,
        }

        class _FakeUser32:
            def WindowFromPoint(self, pt):
                return state["hwnd"]

            def GetAncestor(self, hwnd, flags):
                return state["hwnd"]

            def GetDesktopWindow(self):
                return 1

            def GetShellWindow(self):
                return 2

            def GetWindowThreadProcessId(self, hwnd, pid_ptr):
                pid_ptr._obj.value = state["pid"]
                return 1

            def GetClassNameW(self, hwnd, buf, max_len):
                buf.value = state["class_name"]
                return len(state["class_name"])

            def GetWindowTextLengthW(self, hwnd):
                return len(state["title"])

            def GetWindowTextW(self, hwnd, buf, max_len):
                buf.value = state["title"]
                return len(state["title"])

            def IsWindow(self, hwnd):
                return state["is_window"]

            def IsIconic(self, hwnd):
                return state["is_iconic"]

            def IsWindowVisible(self, hwnd):
                return state["is_visible"]

            def GetWindowRect(self, hwnd, rect_ptr):
                left, top, right, bottom = state["rect"]
                rect = rect_ptr._obj
                rect.left = left
                rect.top = top
                rect.right = right
                rect.bottom = bottom
                return 1

        fake_u32 = _FakeUser32()
        with mock.patch.object(window_binder, "_get_user32", return_value=fake_u32):
            # 1) 标定 (260, 200) -> (760, 700)，相对窗口 (200, 120) 偏移应为 (60, 80, 560, 580)
            binding = window_binder.bind_window_for_region(260, 200, 760, 700)
            self.assertIsNotNone(binding)
            assert binding is not None
            self.assertEqual(binding.hwnd, 424242)
            self.assertEqual(binding.title, "微信五子棋小游戏")
            self.assertEqual((binding.rel_x1, binding.rel_y1, binding.rel_x2, binding.rel_y2), (60, 80, 560, 580))

            # 2) 模拟窗口平移 (dx=+135, dy=-45)
            dx, dy = 135, -45
            state["rect"] = (200 + dx, 120 + dy, 1000 + dx, 920 + dy)
            coords, status = window_binder.resolve_bound_region(binding)
            self.assertEqual(status, "ok")
            self.assertEqual(coords, (260 + dx, 200 + dy, 760 + dx, 700 + dy))

            # 3) 窗口最小化 -> (None, "minimized")
            state["is_iconic"] = 1
            self.assertEqual(window_binder.resolve_bound_region(binding), (None, "minimized"))
            state["is_iconic"] = 0

            # 4) 窗口隐藏 -> (None, "hidden")
            state["is_visible"] = 0
            self.assertEqual(window_binder.resolve_bound_region(binding), (None, "hidden"))
            state["is_visible"] = 1

            # 5) 窗口已关闭 -> (None, "closed")
            state["is_window"] = 0
            self.assertEqual(window_binder.resolve_bound_region(binding), (None, "closed"))
            state["is_window"] = 1

            # 6) 过滤本进程自身窗口与桌面壳窗口
            state["pid"] = os.getpid()
            self.assertIsNone(window_binder.bind_window_for_region(260, 200, 760, 700))
            state["pid"] = os.getpid() + 9999
            state["class_name"] = "Progman"
            self.assertIsNone(window_binder.bind_window_for_region(260, 200, 760, 700))


class _DummyEngine(BaseEngine):
    def __init__(self, target_move: tuple[int, int] = (7, 7)):
        super().__init__(15)
        self.target_move = target_move
        self.calls = 0
        self.closed = False

    @property
    def name(self) -> str:
        return "DummyEngine"

    def get_best_move(self, board, ai_color, timeout_ms=1200) -> EngineMove:
        self.calls += 1
        return EngineMove(x=self.target_move[0], y=self.target_move[1], score=100, depth=4, elapsed_ms=5, info="dummy")

    def close(self) -> None:
        self.closed = True


class TestController(unittest.TestCase):
    """测试 core/controller.py 状态机逻辑、预览扫描与自动/辅助模式。"""

    def test_is_ai_turn(self) -> None:
        cfg_black = AppConfig(action=ActionConfig(ai_color=BLACK))
        ctrl_b = ConnectorController(cfg_black)
        self.assertTrue(ctrl_b._is_ai_turn(0, 0))
        self.assertTrue(ctrl_b._is_ai_turn(3, 3))
        self.assertFalse(ctrl_b._is_ai_turn(4, 3))

        cfg_white = AppConfig(action=ActionConfig(ai_color=WHITE))
        ctrl_w = ConnectorController(cfg_white)
        self.assertFalse(ctrl_w._is_ai_turn(0, 0))
        self.assertTrue(ctrl_w._is_ai_turn(1, 0))
        self.assertTrue(ctrl_w._is_ai_turn(4, 3))
        self.assertFalse(ctrl_w._is_ai_turn(4, 4))

    def test_start_validation_errors(self) -> None:
        ctrl = ConnectorController(AppConfig())
        with self.assertRaises(ValueError):
            ctrl.start()

        cfg_bad_engine = AppConfig(
            region=BoardRegion(100, 100, 600, 600),
            engine=EngineConfig(engine_type="gomocup", gomocup_path=""),
        )
        ctrl2 = ConnectorController(cfg_bad_engine)
        with self.assertRaises(ValueError):
            ctrl2.start()

    def test_scan_preview_once_emits_snapshot(self) -> None:
        board = [[EMPTY] * 15 for _ in range(15)]
        for x in range(5):
            board[7][x] = BLACK
        img, _, w_span, h_span = render_synthetic_board(
            board,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )
        snapshots: list[ControllerSnapshot] = []
        cfg = AppConfig(
            region=BoardRegion(100, 100, int(100 + w_span), int(100 + h_span)),
            vision=VisionConfig(board_size=15, mode="luma", patch_radius=4),
        )
        ctrl = ConnectorController(cfg, on_snapshot=snapshots.append)
        with mock.patch("core.vision.grab_screen_rgb", return_value=img):
            res = ctrl.scan_preview_once()

        self.assertEqual(res.black_count, 5)
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0].winner, BLACK)

    def test_controller_auto_mode_clicks_and_stops_cleanly(self) -> None:
        board = [[EMPTY] * 15 for _ in range(15)]
        img, _, w_span, h_span = render_synthetic_board(
            board,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )
        dummy = _DummyEngine(target_move=(7, 7))
        clicked_event = threading.Event()
        clicked_coords: list[tuple[int, int]] = []
        logs: list[str] = []

        def fake_mouse_down(x, y, button="left"):
            clicked_coords.append((x, y))
            clicked_event.set()

        cfg = AppConfig(
            region=BoardRegion(100, 100, int(100 + w_span), int(100 + h_span)),
            vision=VisionConfig(
                board_size=15,
                mode="luma",
                patch_radius=4,
                stable_frames=2,
                poll_interval=0.02,
            ),
            action=ActionConfig(
                mode="auto",
                ai_color=BLACK,
                click_delay=0.0,
                post_click_wait=0.05,
                move_away_after_click=True,
            ),
        )
        ctrl = ConnectorController(cfg, on_log=logs.append)

        with (
            mock.patch.object(ctrl, "_create_engine", return_value=dummy),
            mock.patch("core.vision.grab_screen_rgb", return_value=img),
            mock.patch("core.controller.pyautogui.mouseDown", side_effect=fake_mouse_down),
            mock.patch("core.controller.pyautogui.mouseUp"),
            mock.patch("core.controller.pyautogui.moveTo") as mock_move,
        ):
            ctrl.start()
            self.assertTrue(clicked_event.wait(timeout=3.0), "超时未触发自动落子点击")
            ctrl.stop()
            if ctrl._thread is not None:
                ctrl._thread.join(timeout=2.0)

        self.assertFalse(ctrl.is_running)
        self.assertTrue(dummy.closed)
        self.assertGreaterEqual(dummy.calls, 1)
        # (7, 7) 对应屏幕中心像素 (100 + 7*36, 100 + 7*36) = (352, 352)
        self.assertEqual(clicked_coords[0], (352, 352))
        mock_move.assert_called()
        self.assertTrue(any("自动落子" in line for line in logs))

    def test_controller_occlusion_immunity_no_click_no_crash(self) -> None:
        """ConnectorController 遇到 occluded=True 时不落子、不报错崩溃，推送遮挡快照。"""
        w_span = float(14 * 38)
        h_span = float(14 * 38)
        pad = 24
        white_popup = np.full((int(h_span + 2 * pad), int(w_span + 2 * pad), 3), 252, dtype=np.uint8)

        dummy = _DummyEngine(target_move=(7, 7))
        occluded_event = threading.Event()
        snapshots: list[ControllerSnapshot] = []
        logs: list[str] = []

        def on_snap(snap: ControllerSnapshot) -> None:
            snapshots.append(snap)
            if snap.occluded:
                occluded_event.set()

        cfg = AppConfig(
            region=BoardRegion(100, 100, int(100 + w_span), int(100 + h_span)),
            vision=VisionConfig(board_size=15, mode="smart", stable_frames=1, poll_interval=0.02),
            action=ActionConfig(mode="auto", ai_color=BLACK, click_delay=0.0, post_click_wait=0.02),
        )
        ctrl = ConnectorController(cfg, on_snapshot=on_snap, on_log=logs.append)

        with (
            mock.patch.object(ctrl, "_create_engine", return_value=dummy),
            mock.patch("core.vision.grab_screen_rgb", return_value=white_popup),
            mock.patch("core.controller.pyautogui.mouseDown") as mock_down,
            mock.patch("core.controller.pyautogui.mouseUp"),
            mock.patch("core.controller.pyautogui.moveTo"),
        ):
            # 单次预览也应安全返回 occluded=True
            preview = ctrl.scan_preview_once()
            self.assertTrue(preview.occluded)
            self.assertEqual(preview.black_count, 0)
            self.assertEqual(preview.white_count, 0)

            ctrl.start()
            self.assertTrue(occluded_event.wait(timeout=3.0), "超时未收到遮挡暂停快照")
            time.sleep(0.08)
            ctrl.stop()
            if ctrl._thread is not None:
                ctrl._thread.join(timeout=2.0)

        self.assertEqual(dummy.calls, 0, "遮挡期间不应调用 AI 引擎")
        mock_down.assert_not_called()
        self.assertTrue(any(s.occluded for s in snapshots))
        self.assertTrue(any(s.annotated_rgb is not None for s in snapshots))
        self.assertFalse(any("运行异常" in line for line in logs))

    def test_controller_double_click_confirm_and_anti_ghost_retry(self) -> None:
        """验证 double_click_confirm=True 精确触发 2 次点击，进入对手回合后重置 _last_computed_key 不误重试。"""
        empty_board = [[EMPTY] * 15 for _ in range(15)]
        after_ai_board = [[EMPTY] * 15 for _ in range(15)]
        after_ai_board[7][7] = BLACK

        img_empty, _, w_span, h_span = render_synthetic_board(
            empty_board,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )
        img_after_ai, _, _, _ = render_synthetic_board(
            after_ai_board,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )

        dummy = _DummyEngine(target_move=(7, 7))
        clicked_coords: list[tuple[int, int]] = []
        opponent_turn_event = threading.Event()
        logs: list[str] = []
        board_phase = {"after_click": False}

        def fake_grab(*_a, **_kw):
            return img_after_ai if board_phase["after_click"] else img_empty

        def fake_mouse_down(x, y, button="left"):
            clicked_coords.append((x, y))
            if len(clicked_coords) == 2:
                # 双击完成后模拟棋盘已生效落黑子，进入对手回合
                board_phase["after_click"] = True

        def on_snap(snap: ControllerSnapshot) -> None:
            if "等待对手落子" in snap.status_text:
                opponent_turn_event.set()

        cfg = AppConfig(
            region=BoardRegion(100, 100, int(100 + w_span), int(100 + h_span)),
            vision=VisionConfig(board_size=15, mode="luma", patch_radius=4, stable_frames=1, poll_interval=0.02),
            action=ActionConfig(
                mode="auto",
                ai_color=BLACK,
                click_delay=0.0,
                post_click_wait=0.02,
                move_away_after_click=False,
                double_click_confirm=True,
                double_click_interval=0.03,
            ),
        )
        ctrl = ConnectorController(cfg, on_snapshot=on_snap, on_log=logs.append)

        with (
            mock.patch.object(ctrl, "_create_engine", return_value=dummy),
            mock.patch("core.vision.grab_screen_rgb", side_effect=fake_grab),
            mock.patch("core.controller.pyautogui.mouseDown", side_effect=fake_mouse_down),
            mock.patch("core.controller.pyautogui.mouseUp"),
            mock.patch("core.controller.pyautogui.moveTo"),
        ):
            ctrl.start()
            self.assertTrue(opponent_turn_event.wait(timeout=3.0), "超时未推进到等待对手回合")
            # 额外停留几轮轮询，验证绝不会误触发重试
            time.sleep(0.12)
            key_during_opp_turn = ctrl._last_computed_key
            retry_during_opp_turn = ctrl._retry_count
            ctrl.stop()
            if ctrl._thread is not None:
                ctrl._thread.join(timeout=2.0)

        self.assertEqual(clicked_coords, [(352, 352), (352, 352)], "双击确认应精确触发 2 次点击")
        self.assertIsNone(key_during_opp_turn, "进入对手回合后应立即重置 _last_computed_key 防虚影误重试")
        self.assertEqual(retry_during_opp_turn, 0)
        self.assertTrue(any("自动双击落子" in line for line in logs))
        self.assertFalse(any("自动重试点击" in line for line in logs))

    def test_controller_single_click_mode(self) -> None:
        """验证 double_click_confirm=False 时仅对目标坐标精确点击 1 次。"""
        empty_board = [[EMPTY] * 15 for _ in range(15)]
        after_ai_board = [[EMPTY] * 15 for _ in range(15)]
        after_ai_board[7][7] = BLACK

        img_empty, _, w_span, h_span = render_synthetic_board(
            empty_board,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )
        img_after_ai, _, _, _ = render_synthetic_board(
            after_ai_board,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )

        dummy = _DummyEngine(target_move=(7, 7))
        clicked_coords: list[tuple[int, int]] = []
        done_event = threading.Event()
        logs: list[str] = []
        board_phase = {"after_click": False}

        def fake_grab(*_a, **_kw):
            return img_after_ai if board_phase["after_click"] else img_empty

        def fake_mouse_down(x, y, button="left"):
            clicked_coords.append((x, y))
            board_phase["after_click"] = True

        def on_snap(snap: ControllerSnapshot) -> None:
            if "等待对手落子" in snap.status_text:
                done_event.set()

        cfg = AppConfig(
            region=BoardRegion(100, 100, int(100 + w_span), int(100 + h_span)),
            vision=VisionConfig(board_size=15, mode="luma", patch_radius=4, stable_frames=1, poll_interval=0.02),
            action=ActionConfig(
                mode="auto",
                ai_color=BLACK,
                click_delay=0.0,
                post_click_wait=0.02,
                move_away_after_click=False,
                double_click_confirm=False,
            ),
        )
        ctrl = ConnectorController(cfg, on_snapshot=on_snap, on_log=logs.append)

        with (
            mock.patch.object(ctrl, "_create_engine", return_value=dummy),
            mock.patch("core.vision.grab_screen_rgb", side_effect=fake_grab),
            mock.patch("core.controller.pyautogui.mouseDown", side_effect=fake_mouse_down),
            mock.patch("core.controller.pyautogui.mouseUp"),
            mock.patch("core.controller.pyautogui.moveTo"),
        ):
            ctrl.start()
            self.assertTrue(done_event.wait(timeout=3.0))
            ctrl.stop()
            if ctrl._thread is not None:
                ctrl._thread.join(timeout=2.0)

        self.assertEqual(clicked_coords, [(352, 352)], "关闭双击确认时应精确点击 1 次")
        self.assertTrue(any("自动落子 ->" in line for line in logs))
        self.assertFalse(any("自动双击落子" in line for line in logs))

    def test_controller_auto_new_game_reset(self) -> None:
        """验证新开一局（稳定帧从 >=6 子变为 0 子）自动重置状态并记录日志。"""
        midgame = [[EMPTY] * 15 for _ in range(15)]
        # 4 黑 3 白（共 7 子，且为对手白棋回合，避免先触发落子）
        for x, y in ((7, 7), (7, 8), (6, 7), (8, 8)):
            midgame[y][x] = BLACK
        for x, y in ((7, 6), (8, 7), (6, 6)):
            midgame[y][x] = WHITE
        empty_board = [[EMPTY] * 15 for _ in range(15)]

        img_mid, _, w_span, h_span = render_synthetic_board(
            midgame,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )
        img_empty, _, _, _ = render_synthetic_board(
            empty_board,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )

        dummy = _DummyEngine(target_move=(7, 7))
        logs: list[str] = []
        reset_event = threading.Event()
        phase = {"stage": "midgame"}

        def fake_grab(*_a, **_kw):
            return img_mid if phase["stage"] == "midgame" else img_empty

        def on_log(msg: str) -> None:
            logs.append(msg)
            if "检测到新开一局" in msg:
                reset_event.set()

        def on_snap(snap: ControllerSnapshot) -> None:
            if phase["stage"] == "midgame" and snap.black_count == 4 and snap.white_count == 3:
                # 预置旧对局缓存后切换到空盘，验证新局自动清空
                ctrl._last_played = (8, 8)
                ctrl._last_recommended = EngineMove(8, 8, 50, 4, 10, "old")
                phase["stage"] = "empty"

        cfg = AppConfig(
            region=BoardRegion(100, 100, int(100 + w_span), int(100 + h_span)),
            vision=VisionConfig(board_size=15, mode="luma", patch_radius=4, stable_frames=1, poll_interval=0.02),
            action=ActionConfig(mode="assist", ai_color=BLACK),
        )
        ctrl = ConnectorController(cfg, on_snapshot=on_snap, on_log=on_log)

        with (
            tempfile.TemporaryDirectory() as td,
            mock.patch("core.game_record.DEFAULT_RECORDS_DIR", Path(td)),
            mock.patch.object(ctrl, "_create_engine", return_value=dummy),
            mock.patch("core.vision.grab_screen_rgb", side_effect=fake_grab),
        ):
            ctrl.start()
            self.assertTrue(reset_event.wait(timeout=3.0), "超时未触发新开一局自动重置")
            time.sleep(0.06)
            last_played_after = ctrl._last_played
            ctrl.stop()
            if ctrl._thread is not None:
                ctrl._thread.join(timeout=2.0)

        self.assertTrue(any("检测到新开一局，已自动重置连线状态" in line for line in logs))
        self.assertIsNone(last_played_after)
        self.assertGreaterEqual(dummy.calls, 1, "新局重置后应正常为新空盘计算第一手")

    def test_controller_window_binding_follow_and_minimized_pause(self) -> None:
        """验证绑定窗口偏移刷新与最小化时静默暂停不报错。"""
        cfg = AppConfig(
            region=BoardRegion(
                x1=100, y1=100, x2=600, y2=600,
                window_hwnd=88888, window_title="微信五子棋",
                rel_x1=50, rel_y1=60, rel_x2=550, rel_y2=560,
            ),
            vision=VisionConfig(board_size=15, mode="luma"),
        )
        snapshots: list[ControllerSnapshot] = []
        ctrl = ConnectorController(cfg, on_snapshot=snapshots.append)

        # 1) 窗口平移后动态刷新坐标
        with mock.patch("core.window_binder.resolve_bound_region", return_value=((220, 180, 720, 680), "ok")):
            ok, msg = ctrl._refresh_bound_region()
        self.assertTrue(ok)
        self.assertEqual(msg, "")
        self.assertEqual((cfg.region.x1, cfg.region.y1, cfg.region.x2, cfg.region.y2), (220, 180, 720, 680))

        # 2) 窗口最小化时 scan_preview_once 优雅暂停，返回 occluded=True 且不抛异常
        with mock.patch("core.window_binder.resolve_bound_region", return_value=(None, "minimized")):
            res = ctrl.scan_preview_once()
        self.assertTrue(res.occluded)
        self.assertEqual(len(snapshots), 1)
        self.assertTrue(snapshots[0].occluded)
        self.assertIn("最小化", snapshots[0].status_text)

    def test_auto_color_detect_badge_and_opening_probe(self) -> None:
        """验证自动识别先手/后手：徽标采样、对手先落黑自动执白、空盘试探天元自动执黑。"""
        from core.controller import AUTO_COLOR, detect_badge_color

        black_patch = np.full((11, 11, 3), 25, dtype=np.uint8)
        white_patch = np.full((11, 11, 3), 240, dtype=np.uint8)
        with mock.patch("core.controller.grab_screen_rgb", return_value=black_patch):
            self.assertEqual(detect_badge_color(100, 100), BLACK)
        with mock.patch("core.controller.grab_screen_rgb", return_value=white_patch):
            self.assertEqual(detect_badge_color(100, 100), WHITE)

        # 场景 A：无棋标，对手已先落 1 颗黑子 -> 自动识别本局执白后手并立即调用引擎
        board_b1 = [[EMPTY] * 15 for _ in range(15)]
        board_b1[7][7] = BLACK
        img_b1, _, w_span, h_span = render_synthetic_board(
            board_b1,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )
        dummy = _DummyEngine(target_move=(6, 6))
        clicked_event = threading.Event()
        logs: list[str] = []
        cfg = AppConfig(
            region=BoardRegion(100, 100, int(100 + w_span), int(100 + h_span)),
            vision=VisionConfig(board_size=15, mode="luma", stable_frames=1, poll_interval=0.02),
            action=ActionConfig(
                mode="auto",
                ai_color=AUTO_COLOR,
                click_delay=0.0,
                post_click_wait=0.05,
                double_click_confirm=False,
            ),
        )
        ctrl = ConnectorController(cfg, on_log=logs.append)
        with (
            mock.patch.object(ctrl, "_create_engine", return_value=dummy),
            mock.patch("core.vision.grab_screen_rgb", return_value=img_b1),
            mock.patch("core.controller.pyautogui.mouseDown", side_effect=lambda *a, **k: clicked_event.set()),
            mock.patch("core.controller.pyautogui.mouseUp"),
            mock.patch("core.controller.pyautogui.moveTo"),
        ):
            ctrl.start()
            self.assertTrue(clicked_event.wait(timeout=3.0), "自动识别执白后应触发落子")
            resolved = ctrl._get_effective_ai_color()
            ctrl.stop()
            if ctrl._thread is not None:
                ctrl._thread.join(timeout=2.0)

        self.assertEqual(resolved, WHITE)
        self.assertTrue(any("执白后手" in line for line in logs))

        # 场景 B：无棋标，空盘等待 auto_color_wait 后自动试探天元并锁定执黑先手
        board_empty = [[EMPTY] * 15 for _ in range(15)]
        img_empty, _, _, _ = render_synthetic_board(
            board_empty,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )
        state = {"probed": False}
        locked_black = threading.Event()

        def fake_grab(*_a, **_k):
            return img_b1 if state["probed"] else img_empty

        def fake_down(*_a, **_k):
            state["probed"] = True

        def on_snap(snap: ControllerSnapshot):
            if snap.resolved_ai_color == BLACK:
                locked_black.set()

        cfg2 = AppConfig(
            region=BoardRegion(100, 100, int(100 + w_span), int(100 + h_span)),
            vision=VisionConfig(board_size=15, mode="luma", stable_frames=1, poll_interval=0.02),
            action=ActionConfig(
                mode="auto",
                ai_color=AUTO_COLOR,
                auto_color_wait=0.3,
                click_delay=0.0,
                post_click_wait=0.02,
                double_click_confirm=False,
            ),
        )
        ctrl2 = ConnectorController(cfg2, on_snapshot=on_snap)
        with (
            mock.patch.object(ctrl2, "_create_engine", return_value=_DummyEngine()),
            mock.patch("core.vision.grab_screen_rgb", side_effect=fake_grab),
            mock.patch("core.controller.pyautogui.mouseDown", side_effect=fake_down),
            mock.patch("core.controller.pyautogui.mouseUp"),
            mock.patch("core.controller.pyautogui.moveTo"),
        ):
            ctrl2.start()
            self.assertTrue(locked_black.wait(timeout=3.0), "空盘试探天元生效后应自动锁定执黑先手")
            ctrl2.stop()
            if ctrl2._thread is not None:
                ctrl2._thread.join(timeout=2.0)

    def test_background_mode_uses_printwindow_and_postmessage_without_touching_mouse(self) -> None:
        """验证后台无感模式：后台截屏 + 后台双击落子，全程不触碰物理鼠标。"""
        board = [[EMPTY] * 15 for _ in range(15)]
        img, pad, w_span, h_span = render_synthetic_board(
            board,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=24,
        )
        # 构造模拟完整目标窗口图（把棋盘贴到窗口偏移 (40, 80) 处）
        win_h, win_w = img.shape[0] + 120, img.shape[1] + 100
        win_rgb = np.full((win_h, win_w, 3), 150, dtype=np.uint8)
        off_x, off_y = 40, 80
        win_rgb[off_y : off_y + img.shape[0], off_x : off_x + img.shape[1]] = img

        rel_x1 = off_x + pad
        rel_y1 = off_y + pad
        rel_x2 = int(rel_x1 + w_span)
        rel_y2 = int(rel_y1 + h_span)

        bg_clicks: list[tuple[int, int, int]] = []
        done_event = threading.Event()

        def fake_bg_click(hwnd, sx, sy, hold_sec=0.055):
            bg_clicks.append((hwnd, sx, sy))
            if len(bg_clicks) >= 2:
                done_event.set()
            return True

        cfg = AppConfig(
            region=BoardRegion(
                x1=200 + rel_x1,
                y1=100 + rel_y1,
                x2=200 + rel_x2,
                y2=100 + rel_y2,
                window_hwnd=999001,
                window_title="欢乐五子棋",
                rel_x1=rel_x1,
                rel_y1=rel_y1,
                rel_x2=rel_x2,
                rel_y2=rel_y2,
            ),
            vision=VisionConfig(board_size=15, mode="luma", stable_frames=1, poll_interval=0.02),
            action=ActionConfig(
                mode="auto",
                ai_color=BLACK,
                background_mode=True,
                double_click_confirm=True,
                double_click_interval=0.01,
                click_delay=0.0,
                post_click_wait=0.05,
                move_away_after_click=True,
            ),
        )
        logs: list[str] = []
        ctrl = ConnectorController(cfg, on_log=logs.append)
        with (
            mock.patch.object(ctrl, "_create_engine", return_value=_DummyEngine(target_move=(7, 7))),
            mock.patch(
                "core.window_binder.resolve_bound_region",
                return_value=((cfg.region.x1, cfg.region.y1, cfg.region.x2, cfg.region.y2), "ok"),
            ),
            mock.patch("core.window_binder.capture_window_rgb", return_value=win_rgb),
            mock.patch("core.window_binder.post_background_click", side_effect=fake_bg_click),
            mock.patch("core.controller.pyautogui.mouseDown") as mock_down,
            mock.patch("core.controller.pyautogui.moveTo") as mock_move,
        ):
            ctrl.start()
            self.assertTrue(done_event.wait(timeout=3.0), "后台模式应触发两次 PostMessage 双击落子")
            ctrl.stop()
            if ctrl._thread is not None:
                ctrl._thread.join(timeout=2.0)

        self.assertGreaterEqual(len(bg_clicks), 2)
        self.assertEqual(bg_clicks[0][0], 999001)
        mock_down.assert_not_called()
        mock_move.assert_not_called()
        self.assertTrue(any("后台双击落子" in line for line in logs))

    def test_controller_move_tracking_eval_winrate_and_record_archive(self) -> None:
        """验证 V3.0 对局手数追踪、胜率快照透传、推荐屏幕坐标与自动归档。"""
        board_0 = [[EMPTY] * 15 for _ in range(15)]
        board_1 = [[EMPTY] * 15 for _ in range(15)]
        board_1[7][7] = BLACK
        board_2 = [row[:] for row in board_1]
        board_2[7][8] = WHITE

        img_0, _, w_span, h_span = render_synthetic_board(
            board_0,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )
        img_1, _, _, _ = render_synthetic_board(
            board_1,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )
        img_2, _, _, _ = render_synthetic_board(
            board_2,
            bg_rgb=(215, 176, 118),
            line_rgb=(70, 52, 32),
            black_rgb=(24, 24, 24),
            white_rgb=(242, 242, 242),
            cell_size=36,
            pad=12,
        )

        class _EvalDummyEngine(BaseEngine):
            def __init__(self) -> None:
                super().__init__(15)
                self.step = 0

            @property
            def name(self) -> str:
                return "Rapfi-Mock"

            def get_best_move(self, board, ai_color, timeout_ms=1200) -> EngineMove:
                self.step += 1
                if self.step == 1:
                    return EngineMove(
                        x=7,
                        y=7,
                        score=480,
                        depth=24,
                        elapsed_ms=35,
                        info="MESSAGE Speed 420K | Depth 24-35 | Eval +480 | Node 320K",
                    )
                return EngineMove(
                    x=8,
                    y=6,
                    score=563,
                    depth=26,
                    elapsed_ms=42,
                    info="MESSAGE Speed 510K | Depth 26-38 | Eval +563 | Node 410K",
                )

            def close(self) -> None:
                pass

        stage = {"idx": 0}
        got_second_eval = threading.Event()
        snapshots: list[ControllerSnapshot] = []

        def fake_grab(*_a, **_kw):
            return (img_0, img_1, img_2)[stage["idx"]]

        def on_snap(snap: ControllerSnapshot) -> None:
            snapshots.append(snap)
            if stage["idx"] == 0 and snap.recommended_move is not None and (snap.recommended_move.x, snap.recommended_move.y) == (7, 7):
                stage["idx"] = 1
            elif stage["idx"] == 1 and snap.move_count >= 1:
                stage["idx"] = 2
            elif stage["idx"] == 2 and snap.move_count >= 2 and snap.recommended_move is not None and (snap.recommended_move.x, snap.recommended_move.y) == (8, 6):
                got_second_eval.set()

        cfg = AppConfig(
            region=BoardRegion(100, 100, int(100 + w_span), int(100 + h_span)),
            vision=VisionConfig(board_size=15, mode="luma", patch_radius=4, stable_frames=1, poll_interval=0.02),
            action=ActionConfig(mode="assist", ai_color=BLACK),
        )
        ctrl = ConnectorController(cfg, on_snapshot=on_snap)

        with tempfile.TemporaryDirectory() as td:
            rec_dir = Path(td)
            with (
                mock.patch("core.game_record.DEFAULT_RECORDS_DIR", rec_dir),
                mock.patch.object(ctrl, "_create_engine", return_value=_EvalDummyEngine()),
                mock.patch("core.vision.grab_screen_rgb", side_effect=fake_grab),
            ):
                ctrl.start()
                self.assertTrue(got_second_eval.wait(timeout=4.0), "超时未收到第2步胜率与手数快照")
                ctrl.stop()
                if ctrl._thread is not None:
                    ctrl._thread.join(timeout=2.0)

                # 手动补足 4 手后测试 reset_record(archive=True) 归档
                rec = ctrl.current_record
                self.assertGreaterEqual(len(rec.moves), 2)
                self.assertEqual(rec.moves[0].x, 7)
                self.assertEqual(rec.moves[0].y, 7)
                self.assertEqual(rec.moves[1].x, 8)
                self.assertEqual(rec.moves[1].y, 7)
                rec.add_move(8, 6, BLACK, black_winrate=0.81, eval_text="黑优 +5.6")
                rec.add_move(6, 8, WHITE, black_winrate=0.76, eval_text="黑优 +4.5")
                ctrl.reset_record(archive=True)
                archived_files = list(rec_dir.glob("*.json"))
                self.assertEqual(len(archived_files), 1)
                self.assertEqual(len(ctrl.current_record.moves), 0)

        final_snaps = [
            s for s in snapshots if s.running and s.move_count >= 2 and s.recommended_move is not None
        ]
        self.assertTrue(final_snaps)
        last = final_snaps[-1]
        self.assertGreater(last.black_winrate, 0.75)
        self.assertIn("黑优", last.eval_text)
        self.assertEqual(last.move_numbers.get((7, 7)), 1)
        self.assertEqual(last.move_numbers.get((8, 7)), 2)
        self.assertGreaterEqual(len(last.winrate_history), 2)
        # (8, 6) 对应屏幕坐标 (100 + 8*36, 100 + 6*36) = (388, 316)
        self.assertEqual(last.recommended_screen_pos, (388, 316))

    def test_controller_humanize_delay_toggle_and_jitter(self) -> None:
        """验证拟人化延迟开关：关闭时精确点击且无停顿；开启时随机停顿并施加有界微抖动。"""
        region = BoardRegion(100, 100, 100 + 14 * 36, 100 + 14 * 36)

        # 1) 关闭拟人化：精确落点 (352, 352) 且不调用 _stop_event.wait
        cfg_off = AppConfig(
            region=region,
            vision=VisionConfig(board_size=15),
            action=ActionConfig(
                mode="auto",
                ai_color=BLACK,
                click_delay=0.0,
                double_click_confirm=False,
                move_away_after_click=False,
                background_mode=False,
                humanize_delay=False,
            ),
        )
        ctrl_off = ConnectorController(cfg_off)
        ctrl_off._vision = BoardVision(region, cfg_off.vision)
        clicks_off: list[tuple[int, int]] = []
        with mock.patch.object(ctrl_off, "_click_once", side_effect=lambda sx, sy: clicks_off.append((sx, sy)) or False):
            ctrl_off._perform_click(7, 7)
        self.assertEqual(clicks_off, [(352, 352)])

        # 2) 开启拟人化：施加延迟并按 jitter 偏移
        cfg_on = AppConfig(
            region=region,
            vision=VisionConfig(board_size=15),
            action=ActionConfig(
                mode="auto",
                ai_color=BLACK,
                click_delay=0.0,
                double_click_confirm=False,
                move_away_after_click=False,
                background_mode=False,
                humanize_delay=True,
                humanize_min_sec=0.05,
                humanize_max_sec=0.08,
                humanize_jitter_px=3,
            ),
        )
        ctrl_on = ConnectorController(cfg_on)
        ctrl_on._vision = BoardVision(region, cfg_on.vision)
        clicks_on: list[tuple[int, int]] = []
        with (
            mock.patch("core.controller.random.uniform", return_value=0.06) as mock_uniform,
            mock.patch("core.controller.random.randint", side_effect=[2, -3]),
            mock.patch.object(ctrl_on, "_click_once", side_effect=lambda sx, sy: clicks_on.append((sx, sy)) or False),
        ):
            t0 = time.perf_counter()
            ctrl_on._perform_click(7, 7)
            elapsed = time.perf_counter() - t0
        mock_uniform.assert_called_once_with(0.05, 0.08)
        self.assertGreaterEqual(elapsed, 0.04)
        self.assertEqual(clicks_on, [(354, 349)])

        # 3) 停顿期间收到 stop 信号立即中断，不执行点击
        ctrl_on._stop_event.set()
        clicks_aborted: list[tuple[int, int]] = []
        with (
            mock.patch("core.controller.random.uniform", return_value=2.0),
            mock.patch.object(ctrl_on, "_click_once", side_effect=lambda sx, sy: clicks_aborted.append((sx, sy)) or False),
        ):
            ctrl_on._perform_click(7, 7)
        self.assertEqual(clicks_aborted, [])


class TestEvalParser(unittest.TestCase):
    """测试 core/eval_parser.py：Rapfi ±M / 数值评分、执黑执白翻转与内置 AI 评分转换。"""

    def test_none_move_returns_default_metrics(self) -> None:
        m = parse_engine_eval(None, ai_color=BLACK)
        self.assertEqual(m, EvalMetrics())
        self.assertAlmostEqual(m.black_winrate, 0.5, places=4)
        self.assertEqual(m.eval_text, "均势")

    def test_rapfi_mate_and_perspective_flip(self) -> None:
        mv_plus = EngineMove(
            x=7,
            y=7,
            score=None,
            depth=None,
            elapsed_ms=120,
            info="MESSAGE Speed 612K | Depth 22-36 | Eval +M3 | Node 180K",
        )
        m_black = parse_engine_eval(mv_plus, ai_color=BLACK)
        self.assertAlmostEqual(m_black.black_winrate, 0.99, places=4)
        self.assertEqual(m_black.mate_in, 3)
        self.assertEqual(m_black.eval_text, "黑 +M3")
        self.assertEqual(m_black.depth, 22)
        self.assertEqual(m_black.speed, "612K")

        # 执白算出 +M3（白必杀） -> 黑视角应翻转为 0.01、mate_in=-3、白 +M3
        m_white = parse_engine_eval(mv_plus, ai_color=WHITE)
        self.assertAlmostEqual(m_white.black_winrate, 0.01, places=4)
        self.assertEqual(m_white.mate_in, -3)
        self.assertEqual(m_white.eval_text, "白 +M3")

        mv_minus = EngineMove(
            x=8,
            y=8,
            score=None,
            depth=18,
            elapsed_ms=200,
            info="MESSAGE Depth 20-31 | Eval -M8",
        )
        m_b_loss = parse_engine_eval(mv_minus, ai_color=BLACK)
        self.assertAlmostEqual(m_b_loss.black_winrate, 0.01, places=4)
        self.assertEqual(m_b_loss.mate_in, -8)
        self.assertEqual(m_b_loss.eval_text, "白 +M8")

        # 执白算出 -M8（白被杀） -> 黑视角应翻转为 0.99、mate_in=+8、黑 +M8
        m_w_loss = parse_engine_eval(mv_minus, ai_color=WHITE)
        self.assertAlmostEqual(m_w_loss.black_winrate, 0.99, places=4)
        self.assertEqual(m_w_loss.mate_in, 8)
        self.assertEqual(m_w_loss.eval_text, "黑 +M8")

    def test_rapfi_numeric_eval_and_flip(self) -> None:
        mv = EngineMove(
            x=7,
            y=8,
            score=563,
            depth=19,
            elapsed_ms=340,
            info="MESSAGE Speed 359K | Depth 19-33 | Eval 563 | Node 277K",
        )
        m_b = parse_engine_eval(mv, ai_color=BLACK)
        self.assertGreater(m_b.black_winrate, 0.78)
        self.assertLess(m_b.black_winrate, 0.90)
        self.assertEqual(m_b.eval_text, "黑优 +5.6")
        self.assertIsNone(m_b.mate_in)
        self.assertEqual(m_b.depth, 19)
        self.assertEqual(m_b.speed, "359K")
        self.assertEqual(m_b.raw_score, 563)

        m_w = parse_engine_eval(mv, ai_color=WHITE)
        self.assertAlmostEqual(m_b.black_winrate + m_w.black_winrate, 1.0, places=4)
        self.assertEqual(m_w.eval_text, "白优 +5.6")

        mv_eq = EngineMove(x=7, y=7, score=10, depth=14, elapsed_ms=90, info="MESSAGE Depth 14 | Eval 10")
        m_eq = parse_engine_eval(mv_eq, ai_color=BLACK)
        self.assertEqual(m_eq.eval_text, "均势")
        self.assertAlmostEqual(m_eq.black_winrate, 0.5, delta=0.05)

    def test_builtin_ai_score_conversion_and_flip(self) -> None:
        mv_mid = EngineMove(x=7, y=7, score=60_000, depth=4, elapsed_ms=25, info="内置AI 深度4 节点1200")
        m_b = parse_engine_eval(mv_mid, ai_color=BLACK)
        self.assertGreater(m_b.black_winrate, 0.70)
        self.assertEqual(m_b.eval_text, "黑优 +3.0")
        self.assertEqual(m_b.depth, 4)

        m_w = parse_engine_eval(mv_mid, ai_color=WHITE)
        self.assertLess(m_w.black_winrate, 0.30)
        self.assertEqual(m_w.eval_text, "白优 +3.0")

        mv_five = EngineMove(x=9, y=7, score=10_000_000, depth=1, elapsed_ms=2, info="一步成五必杀")
        m_five_b = parse_engine_eval(mv_five, ai_color=BLACK)
        self.assertAlmostEqual(m_five_b.black_winrate, 0.99, places=4)
        self.assertEqual(m_five_b.mate_in, 1)
        self.assertEqual(m_five_b.eval_text, "黑 +M1")

        m_five_w = parse_engine_eval(mv_five, ai_color=WHITE)
        self.assertAlmostEqual(m_five_w.black_winrate, 0.01, places=4)
        self.assertEqual(m_five_w.mate_in, -1)
        self.assertEqual(m_five_w.eval_text, "白 +M1")

        mv_four = EngineMove(x=6, y=6, score=1_000_000, depth=4, elapsed_ms=10, info="活四必杀")
        m_four = parse_engine_eval(mv_four, ai_color=BLACK)
        self.assertEqual(m_four.eval_text, "黑胜势")
        self.assertGreaterEqual(m_four.black_winrate, 0.95)


class TestGameRecord(unittest.TestCase):
    """测试 core/game_record.py：着法追踪、步进回放、SGF/PNG/JSON 导出与读写。"""

    def _sample_record(self) -> GameRecord:
        rec = GameRecord(board_size=15, engine_name="Rapfi AVX2", rule=0)
        sample_moves = [
            (7, 7, BLACK, 0.54, "黑优 +0.5"),
            (8, 7, WHITE, 0.51, "均势"),
            (8, 6, BLACK, 0.62, "黑优 +1.8"),
            (6, 8, WHITE, 0.58, "黑优 +1.2"),
            (6, 6, BLACK, 0.72, "黑优 +3.6"),
            (7, 6, WHITE, 0.78, "黑优 +4.8"),
        ]
        for x, y, c, wr, txt in sample_moves:
            rec.add_move(x, y, c, elapsed_ms=45, black_winrate=wr, eval_text=txt, depth=24)
        rec.winner = BLACK
        return rec

    def test_add_move_validation_board_at_step_and_clear(self) -> None:
        rec = self._sample_record()
        self.assertEqual(len(rec.moves), 6)
        self.assertEqual(len(rec.winrate_series()), 6)
        self.assertAlmostEqual(rec.winrate_series()[-1], 0.78, places=3)

        b0 = rec.board_at_step(0)
        self.assertTrue(all(cell == EMPTY for row in b0 for cell in row))
        self.assertEqual(rec.move_numbers_at_step(0), {})

        b3 = rec.board_at_step(3)
        self.assertEqual(b3[7][7], BLACK)
        self.assertEqual(b3[7][8], WHITE)
        self.assertEqual(b3[6][8], BLACK)
        self.assertEqual(b3[8][6], EMPTY)
        self.assertEqual(rec.move_numbers_at_step(3), {(7, 7): 1, (8, 7): 2, (8, 6): 3})

        with self.assertRaises(ValueError):
            rec.add_move(15, 0, BLACK)
        with self.assertRaises(ValueError):
            rec.add_move(0, 0, EMPTY)

        rec.clear()
        self.assertEqual(len(rec.moves), 0)
        self.assertEqual(rec.winner, EMPTY)

    def test_sgf_export_and_json_roundtrip_and_recent_list(self) -> None:
        rec = self._sample_record()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            sgf_path = rec.export_sgf(tmp / "match.sgf")
            self.assertTrue(sgf_path.is_file())
            sgf_text = sgf_path.read_text(encoding="utf-8")
            self.assertIn("FF[4]GM[4]SZ[15]", sgf_text)
            self.assertIn("AP[YilianGomoku:3.0]", sgf_text)
            self.assertIn("RE[B+]", sgf_text)
            self.assertIn(";B[hh];W[ih];B[ig]", sgf_text)

            json_path = rec.save_json(tmp / "records")
            self.assertTrue(json_path.is_file())
            loaded = GameRecord.load_json(json_path)
            self.assertEqual(loaded.board_size, rec.board_size)
            self.assertEqual(loaded.winner, BLACK)
            self.assertEqual(loaded.engine_name, "Rapfi AVX2")
            self.assertEqual(len(loaded.moves), len(rec.moves))
            self.assertEqual(loaded.moves[0].x, 7)
            self.assertEqual(loaded.moves[-1].eval_text, "黑优 +4.8")

            recent = GameRecord.list_recent_records(tmp / "records", limit=5)
            self.assertEqual(len(recent), 1)
            self.assertEqual(recent[0]["move_count"], 6)
            self.assertEqual(recent[0]["winner"], BLACK)

    def test_export_board_png_all_themes_and_dimensions(self) -> None:
        from PIL import Image

        rec = self._sample_record()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            for theme_name in ("paper", "celadon", "ink"):
                out_path = rec.export_board_png(tmp / f"board_{theme_name}.png", theme=theme_name)
                self.assertTrue(out_path.is_file())
                self.assertGreater(out_path.stat().st_size, 10_000)
                with Image.open(out_path) as im:
                    self.assertEqual(im.size, (900, 980))

            partial_path = rec.export_board_png(tmp / "board_step3.png", step_index=3, theme="paper")
            self.assertTrue(partial_path.is_file())
            with Image.open(partial_path) as im:
                self.assertEqual(im.size, (900, 980))


class TestProfilesAndPaths(unittest.TestCase):
    """测试 core/profiles.py 预设 CRUD、安全文件名清洗与 core/paths.py 路径解析。"""

    def test_sanitize_profile_name_security(self) -> None:
        self.assertEqual(sanitize_profile_name("  微信对战  "), "微信对战")
        self.assertEqual(sanitize_profile_name("   "), "")
        self.assertEqual(sanitize_profile_name("..."), "")
        sanitized_traversal = sanitize_profile_name("../../evil/path:name*?")
        self.assertNotIn("..", sanitized_traversal)
        self.assertNotIn("/", sanitized_traversal)
        self.assertNotIn("\\", sanitized_traversal)
        self.assertNotIn(":", sanitized_traversal)
        self.assertEqual(sanitize_profile_name("CON"), "_CON")
        self.assertEqual(sanitize_profile_name("nul"), "_nul")
        self.assertLessEqual(len(sanitize_profile_name("A" * 120)), 80)

    def test_profile_manager_crud_and_builtins(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mgr = ProfileManager(Path(td) / "profiles")
            builtins = mgr.list_profiles()
            self.assertIn("微信小程序·欢乐五子棋", builtins)
            self.assertIn("本地测试棋盘", builtins)
            self.assertTrue(mgr.is_builtin("微信小程序·欢乐五子棋"))
            self.assertFalse(mgr.is_builtin("自定义平台"))

            wechat_cfg = mgr.load_profile("微信小程序·欢乐五子棋")
            self.assertIsNotNone(wechat_cfg)
            assert wechat_cfg is not None
            self.assertTrue(wechat_cfg.action.background_mode)
            self.assertTrue(wechat_cfg.action.double_click_confirm)

            custom_cfg = AppConfig(
                ui_theme="ink",
                show_move_numbers=False,
                action=ActionConfig(humanize_delay=True, show_overlay_hint=True),
            )
            saved_path = mgr.save_profile("QQ五子棋/夜场", custom_cfg)
            self.assertTrue(saved_path.is_file())
            self.assertEqual(saved_path.parent.resolve(), (Path(td) / "profiles").resolve())
            self.assertIn("QQ五子棋_夜场", mgr.list_profiles())

            loaded = mgr.load_profile("QQ五子棋/夜场")
            self.assertEqual(loaded, custom_cfg)

            self.assertTrue(mgr.delete_profile("QQ五子棋/夜场"))
            self.assertFalse(mgr.delete_profile("QQ五子棋/夜场"))
            self.assertIsNone(mgr.load_profile("不存在的预设"))
            with self.assertRaises(ValueError):
                mgr.save_profile("   ", custom_cfg)

    def test_paths_source_and_frozen_resolution(self) -> None:
        self.assertFalse(app_paths.is_frozen())
        self.assertEqual(app_paths.get_app_dir().resolve(), PROJECT_ROOT.resolve())
        self.assertEqual(app_paths.get_bundle_dir().resolve(), PROJECT_ROOT.resolve())
        src_cmd = app_paths.get_test_board_launch_cmd("--skin", "green")
        self.assertEqual(src_cmd[0], sys.executable)
        self.assertTrue(src_cmd[1].endswith("test_board.py"))
        self.assertEqual(src_cmd[2:], ["--skin", "green"])

        with tempfile.TemporaryDirectory() as td:
            fake_app = Path(td) / "dist_dir"
            fake_meipass = Path(td) / "meipass_dir"
            (fake_meipass / "assets").mkdir(parents=True)
            (fake_meipass / "assets" / "yilian.ico").write_bytes(b"ICO")
            fake_exe = fake_app / "YilianGomoku.exe"
            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "_MEIPASS", str(fake_meipass), create=True),
                mock.patch.object(sys, "executable", str(fake_exe)),
            ):
                self.assertTrue(app_paths.is_frozen())
                self.assertEqual(app_paths.get_app_dir().resolve(), fake_app.resolve())
                self.assertEqual(app_paths.get_bundle_dir().resolve(), fake_meipass.resolve())
                self.assertEqual(
                    app_paths.get_asset_path("yilian.ico").resolve(),
                    (fake_meipass / "assets" / "yilian.ico").resolve(),
                )
                frozen_cmd = app_paths.get_test_board_launch_cmd("--skin", "dark")
                self.assertEqual(frozen_cmd, [str(fake_exe), "--test-board", "--skin", "dark"])


class TestRapfiInstaller(unittest.TestCase):
    """测试 core/rapfi_installer.py：CPU 候选排序、本地扫描与离线 Mock 下载解压全流程（0 外网依赖）。"""

    def test_detect_best_rapfi_candidates_avx2_and_sse(self) -> None:
        with mock.patch.object(rapfi_installer, "_has_avx2_windows", return_value=True):
            self.assertEqual(
                rapfi_installer.detect_best_rapfi_candidates(),
                ["pbrain-rapfi-windows-avx2.exe", "pbrain-rapfi-windows-sse.exe"],
            )
        with mock.patch.object(rapfi_installer, "_has_avx2_windows", return_value=False):
            self.assertEqual(
                rapfi_installer.detect_best_rapfi_candidates(),
                ["pbrain-rapfi-windows-sse.exe"],
            )

    def test_find_installed_rapfi_requires_companion_files_and_prefers_cpu_match(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng_dir = Path(td) / "engines"
            rapfi_dir = eng_dir / "rapfi"
            rapfi_dir.mkdir(parents=True)

            # 仅有孤立 exe（缺少 config.toml / 权重）不应被误判为有效安装
            (rapfi_dir / "pbrain-rapfi-windows-avx2.exe").write_bytes(b"MZ")
            (rapfi_dir / "pbrain-rapfi-windows-sse.exe").write_bytes(b"MZ")
            self.assertIsNone(rapfi_installer.find_installed_rapfi(eng_dir))

            # 补齐 config.toml 后，按 CPU 优先级命中 avx2 或 sse
            (rapfi_dir / "config.toml").write_text("[general]\n", encoding="utf-8")
            with mock.patch.object(rapfi_installer, "_has_avx2_windows", return_value=True):
                found_avx2 = rapfi_installer.find_installed_rapfi(eng_dir)
                self.assertIsNotNone(found_avx2)
                assert found_avx2 is not None
                self.assertEqual(found_avx2.name, "pbrain-rapfi-windows-avx2.exe")

            with mock.patch.object(rapfi_installer, "_has_avx2_windows", return_value=False):
                found_sse = rapfi_installer.find_installed_rapfi(eng_dir)
                self.assertIsNotNone(found_sse)
                assert found_sse is not None
                self.assertEqual(found_sse.name, "pbrain-rapfi-windows-sse.exe")

    def test_resolve_latest_url_mock_success_and_fallback(self) -> None:
        class _FakeResp:
            def __init__(self, url: str, body: bytes = b"") -> None:
                self._url = url
                self._body = body

            def geturl(self) -> str:
                return self._url

            def read(self) -> bytes:
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        html = b'<a href="/dotb1ue/rapfi/releases/download/260101/Rapfi-engine.7z">Rapfi</a>'
        resps = [
            _FakeResp("https://github.com/dotb1ue/rapfi/releases/tag/260101"),
            _FakeResp("https://github.com/dotb1ue/rapfi/releases/expanded_assets/260101", html),
        ]
        with mock.patch("urllib.request.urlopen", side_effect=resps):
            url = rapfi_installer.resolve_latest_rapfi_archive_url(timeout=5)
        self.assertEqual(url, "https://github.com/dotb1ue/rapfi/releases/download/260101/Rapfi-engine.7z")

        # 网络异常时安全兜底返回 FALLBACK_ARCHIVE_URL
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            fallback = rapfi_installer.resolve_latest_rapfi_archive_url(timeout=5)
        self.assertEqual(fallback, rapfi_installer.FALLBACK_ARCHIVE_URL)

    def test_download_and_install_rapfi_local_hit_and_full_mock_flow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng_dir = Path(td) / "engines"
            progress_msgs: list[str] = []

            # 1) 完整离线 Mock 下载 + tar 解压 + 自动清理 .7z 临时包
            payload = b"7z-mock-binary-payload" * 4096

            class _FakeStreamResp:
                def __init__(self, data: bytes) -> None:
                    self._data = data
                    self._pos = 0
                    self.headers = {"Content-Length": str(len(data))}

                def read(self, n: int = -1) -> bytes:
                    if self._pos >= len(self._data):
                        return b""
                    chunk = self._data[self._pos : self._pos + (len(self._data) if n < 0 else n)]
                    self._pos += len(chunk)
                    return chunk

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

            def _fake_extract(archive_path: Path, dest_dir: Path) -> None:
                self.assertTrue(archive_path.is_file())
                (dest_dir / "pbrain-rapfi-windows-avx2.exe").write_bytes(b"MZ")
                (dest_dir / "mix9s.bin.lz4").write_bytes(b"weights")

            with (
                mock.patch.object(rapfi_installer, "_has_avx2_windows", return_value=True),
                mock.patch.object(
                    rapfi_installer,
                    "resolve_latest_rapfi_archive_url",
                    return_value=rapfi_installer.FALLBACK_ARCHIVE_URL,
                ),
                mock.patch("urllib.request.urlopen", return_value=_FakeStreamResp(payload)),
                mock.patch.object(rapfi_installer, "_extract_7z_archive", side_effect=_fake_extract) as mock_ext,
            ):
                installed = rapfi_installer.download_and_install_rapfi(
                    on_progress=progress_msgs.append,
                    engines_dir=eng_dir,
                    force=False,
                )

            mock_ext.assert_called_once()
            self.assertEqual(installed.name, "pbrain-rapfi-windows-avx2.exe")
            self.assertFalse((eng_dir / "rapfi" / "Rapfi-engine.7z").exists(), "临时 .7z 压缩包应自动清理")
            self.assertTrue(any("正在下载 Rapfi" in m for m in progress_msgs))
            self.assertTrue(any("Rapfi 引擎已就绪" in m for m in progress_msgs))

            # 2) 二次调用命中本地缓存，不再联网下载
            progress_local: list[str] = []
            with mock.patch("urllib.request.urlopen", side_effect=AssertionError("不应触发网络请求")):
                reused = rapfi_installer.download_and_install_rapfi(
                    on_progress=progress_local.append,
                    engines_dir=eng_dir,
                    force=False,
                )
            self.assertEqual(reused, installed)
            self.assertIn("已检测到本地 Rapfi 引擎，自动配置完成", progress_local)


if __name__ == "__main__":
    unittest.main(verbosity=2)
