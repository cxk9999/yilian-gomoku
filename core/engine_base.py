"""五子棋引擎统一抽象接口。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

# 棋盘格状态常量
EMPTY = 0
BLACK = 1
WHITE = 2


@dataclass
class EngineMove:
    """引擎返回的落子结果与附加评估信息。"""
    x: int  # 列索引 (0 ~ board_size-1)
    y: int  # 行索引 (0 ~ board_size-1)
    score: Optional[int] = None
    depth: Optional[int] = None
    elapsed_ms: int = 0
    info: str = ""


class BaseEngine(ABC):
    """所有五子棋引擎（内置 AI / 外接 Gomocup 协议引擎）的基类。"""

    def __init__(self, board_size: int = 15):
        self.board_size = board_size

    @property
    @abstractmethod
    def name(self) -> str:
        """引擎显示名称。"""

    @abstractmethod
    def get_best_move(
        self,
        board: list[list[int]],
        ai_color: int,
        timeout_ms: int = 1200,
    ) -> EngineMove:
        """根据当前 2D 棋盘 board[y][x] 与执棋颜色，返回最佳落子。"""

    def stop(self) -> None:
        """请求中断当前思考（可选实现）。"""

    def close(self) -> None:
        """释放引擎资源。"""


def check_winner(board: list[list[int]]) -> int:
    """检查当前棋盘是否已有五连胜负。返回 0=未分胜负, 1=黑胜, 2=白胜。"""
    n = len(board)
    directions = ((1, 0), (0, 1), (1, 1), (1, -1))
    for y in range(n):
        for x in range(n):
            color = board[y][x]
            if color == EMPTY:
                continue
            for dx, dy in directions:
                cnt = 1
                nx, ny = x + dx, y + dy
                while 0 <= nx < n and 0 <= ny < n and board[ny][nx] == color:
                    cnt += 1
                    if cnt >= 5:
                        return color
                    nx += dx
                    ny += dy
    return EMPTY
