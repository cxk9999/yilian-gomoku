"""标准 Gomocup 协议外接引擎驱动（无缝支持 Rapfi / Yixin 弈心 等开源强引擎）。"""

from __future__ import annotations

import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

from .engine_base import BLACK, EMPTY, WHITE, BaseEngine, EngineMove


class GomocupEngine(BaseEngine):
    """通过标准输入/输出流与 Gomocup 协议五子棋引擎通信。"""

    def __init__(
        self,
        exe_path: str,
        board_size: int = 15,
        rule: int = 0,
        timeout_ms: int = 1200,
    ):
        super().__init__(board_size)
        self.exe_path = str(Path(exe_path).resolve())
        self.rule = rule
        self.default_timeout_ms = timeout_ms
        self._proc: Optional[subprocess.Popen] = None
        self._stdout_queue: queue.Queue[str] = queue.Queue()
        self._reader_thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._start_process()

    @property
    def name(self) -> str:
        return f"外接引擎 ({Path(self.exe_path).name})"

    def _start_process(self) -> None:
        if not os.path.isfile(self.exe_path):
            raise FileNotFoundError(f"找不到 Gomocup 引擎文件: {self.exe_path}")

        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NO_WINDOW

        self._proc = subprocess.Popen(
            [self.exe_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=str(Path(self.exe_path).parent),
            creationflags=creationflags,
        )

        self._stdout_queue = queue.Queue()
        self._reader_thread = threading.Thread(
            target=self._read_stdout_loop,
            daemon=True,
        )
        self._reader_thread.start()

        self._send(f"START {self.board_size}")
        self._wait_for_ok(timeout=8.0)
        self._send(f"INFO timeout_turn {self.default_timeout_ms}")
        self._send("INFO timeout_match 0")
        self._send(f"INFO rule {self.rule}")
        self._send("INFO max_memory 268435456")

    def _read_stdout_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        for raw_line in iter(self._proc.stdout.readline, b""):
            try:
                text = raw_line.decode("utf-8", errors="ignore").strip()
            except Exception:
                text = raw_line.decode("gbk", errors="ignore").strip()
            if text:
                self._stdout_queue.put(text)

    def _send(self, cmd: str) -> None:
        if self._proc is None or self._proc.poll() is not None:
            raise RuntimeError("Gomocup 引擎进程已意外退出")
        assert self._proc.stdin is not None
        self._proc.stdin.write((cmd + "\n").encode("utf-8"))
        self._proc.stdin.flush()

    def _wait_for_ok(self, timeout: float = 5.0) -> None:
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            try:
                line = self._stdout_queue.get(timeout=0.1)
            except queue.Empty:
                if self._proc is not None and self._proc.poll() is not None:
                    raise RuntimeError("引擎启动失败并提前退出，请检查权重文件是否齐全")
                continue
            upper = line.upper()
            if upper.startswith("OK"):
                return
            if upper.startswith("ERROR"):
                raise RuntimeError(f"引擎返回错误: {line}")
        raise TimeoutError("等待引擎 START 响应超时")

    def _ensure_alive(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            self._start_process()

    def get_best_move(
        self,
        board: list[list[int]],
        ai_color: int,
        timeout_ms: int = 1200,
    ) -> EngineMove:
        with self._lock:
            self._ensure_alive()
            start_t = time.perf_counter()

            # 清空队列残留消息
            while not self._stdout_queue.empty():
                try:
                    self._stdout_queue.get_nowait()
                except queue.Empty:
                    break

            self._send(f"INFO timeout_turn {timeout_ms}")
            self._send(f"INFO rule {self.rule}")

            # 同步完整棋盘：
            # 重要协议细节：Rapfi 等顶级 Gomocup 引擎在解析 BOARD 时按「先手黑 -> 后手白」
            # 严格交替摆子（而不是只看末尾 field），若按行扫描连发同色子会导致黑白颠倒！
            # 因此这里把黑子、白子分别收集后，严格按 黑->白->黑->白... 交替顺序发送。
            blacks: list[tuple[int, int]] = []
            whites: list[tuple[int, int]] = []
            for y in range(self.board_size):
                for x in range(self.board_size):
                    cell = board[y][x]
                    if cell == BLACK:
                        blacks.append((x, y))
                    elif cell == WHITE:
                        whites.append((x, y))

            black_field = 1 if ai_color == BLACK else 2
            white_field = 2 if ai_color == BLACK else 1

            self._send("BOARD")
            max_len = max(len(blacks), len(whites))
            for i in range(max_len):
                if i < len(blacks):
                    bx, by = blacks[i]
                    self._send(f"{bx},{by},{black_field}")
                if i < len(whites):
                    wx, wy = whites[i]
                    self._send(f"{wx},{wy},{white_field}")
            self._send("DONE")

            last_depth: Optional[int] = None
            last_score: Optional[int] = None
            last_info = ""

            # 允许引擎比 timeout_ms 多出 3 秒的缓冲收尾时间
            deadline = start_t + max(3.0, timeout_ms / 1000.0 + 3.0)
            coord_re = re.compile(r"^\s*(\d+)\s*,\s*(\d+)\s*$")
            depth_re = re.compile(r"depth\s+(\d+)", re.IGNORECASE)
            score_re = re.compile(r"(?:ev|score)\s*([+-]?\d+)", re.IGNORECASE)

            while time.perf_counter() < deadline:
                try:
                    line = self._stdout_queue.get(timeout=0.1)
                except queue.Empty:
                    if self._proc is not None and self._proc.poll() is not None:
                        raise RuntimeError("引擎在计算过程中崩溃退出")
                    continue

                m_coord = coord_re.match(line)
                if m_coord:
                    x, y = int(m_coord.group(1)), int(m_coord.group(2))
                    elapsed = int((time.perf_counter() - start_t) * 1000)
                    return EngineMove(
                        x=x,
                        y=y,
                        score=last_score,
                        depth=last_depth,
                        elapsed_ms=elapsed,
                        info=last_info or "Gomocup 计算完成",
                    )

                upper = line.upper()
                if upper.startswith(("MESSAGE", "DEBUG", "INFO")):
                    last_info = line
                    md = depth_re.search(line)
                    if md:
                        last_depth = int(md.group(1))
                    ms = score_re.search(line)
                    if ms:
                        last_score = int(ms.group(1))
                elif upper.startswith("ERROR"):
                    raise RuntimeError(f"引擎报错: {line}")

            raise TimeoutError("等待外接引擎返回落子坐标超时")

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._send("END")
                    self._proc.wait(timeout=1.0)
            except Exception:
                pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.0)
            except Exception:
                pass
            for pipe in (self._proc.stdin, self._proc.stdout):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            self._proc = None
