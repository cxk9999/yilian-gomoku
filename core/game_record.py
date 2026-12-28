"""棋谱记录、复盘回放、SGF/JSON 持久化与高清棋谱 PNG 导出模块。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFont

from .engine_base import BLACK, EMPTY, WHITE
from .paths import get_app_dir

DEFAULT_RECORDS_DIR = get_app_dir() / "records"

_RULE_SGF_NAMES = {
    0: "Freestyle",
    1: "Standard",
    4: "Renju",
}

_RULE_CN_NAMES = {
    0: "无禁手自由规则",
    1: "标准五子棋",
    4: "Renju 禁手规则",
}

# 与 ui/theme.py 对齐的三套东方美学棋谱导出配色
_EXPORT_PALETTES: dict[str, dict[str, str]] = {
    "paper": {
        "bg": "#F3EFE6",
        "card": "#FAF8F3",
        "border": "#DDD6C8",
        "shadow": "#D0C6B2",
        "board_outer": "#A87E4C",
        "board_wood": "#DFBF82",
        "board_wood_alt": "#D6B371",
        "board_line": "#5A4228",
        "board_coord": "#6E5538",
        "stone_black": "#22201D",
        "stone_black_hi": "#4C4740",
        "stone_black_num": "#F6F2E9",
        "stone_white": "#F6F2E9",
        "stone_white_shade": "#E5DEC9",
        "stone_white_border": "#B9AE9A",
        "stone_white_num": "#1E1C19",
        "stone_shadow": "#A88958",
        "accent": "#B63D2B",
        "text_primary": "#1E1C19",
        "text_secondary": "#6A645B",
        "text_muted": "#9A9387",
        "badge_bg": "#F4E2DE",
        "badge_fg": "#9A2E1E",
    },
    "celadon": {
        "bg": "#EDF2EF",
        "card": "#F7FAF8",
        "border": "#CEDAD4",
        "shadow": "#C3CFC9",
        "board_outer": "#9B8259",
        "board_wood": "#DFC690",
        "board_wood_alt": "#D6BA80",
        "board_line": "#53422B",
        "board_coord": "#6D5C43",
        "stone_black": "#1F2625",
        "stone_black_hi": "#485452",
        "stone_black_num": "#F5F8F6",
        "stone_white": "#F7FAF8",
        "stone_white_shade": "#E2EAE5",
        "stone_white_border": "#AEBEB7",
        "stone_white_num": "#1B2A28",
        "stone_shadow": "#A69065",
        "accent": "#B84333",
        "text_primary": "#1B2A28",
        "text_secondary": "#586E6A",
        "text_muted": "#8AA09B",
        "badge_bg": "#E2EAE5",
        "badge_fg": "#213A36",
    },
    "ink": {
        "bg": "#171614",
        "card": "#201E1B",
        "border": "#34302A",
        "shadow": "#0D0C0B",
        "board_outer": "#7A5A35",
        "board_wood": "#CFAF73",
        "board_wood_alt": "#C5A365",
        "board_line": "#46331E",
        "board_coord": "#5B4429",
        "stone_black": "#1B1917",
        "stone_black_hi": "#45413B",
        "stone_black_num": "#EFEAE0",
        "stone_white": "#EFEAE0",
        "stone_white_shade": "#DCD4C4",
        "stone_white_border": "#9D927F",
        "stone_white_num": "#1B1917",
        "stone_shadow": "#8F7143",
        "accent": "#C94B38",
        "text_primary": "#EDE8DF",
        "text_secondary": "#A39B8F",
        "text_muted": "#736C62",
        "badge_bg": "#38221E",
        "badge_fg": "#EC806F",
    },
}


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _escape_sgf_text(text: str) -> str:
    """转义 SGF 属性值中的反斜杠与右方括号。"""
    return text.replace("\\", "\\\\").replace("]", "\\]")


def _coord_to_sgf(x: int, y: int) -> str:
    """将 0-based (x, y) 转换为标准 SGF 两位小写字母坐标。"""
    return f"{chr(ord('a') + x)}{chr(ord('a') + y)}"


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _blend_rgb(
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    t: float,
) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.ImageFont:
    """按优先级加载系统字体，缺失时平滑降级为 Pillow 默认字体。"""
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    fonts_dir = Path(windir) / "Fonts"

    if mono:
        candidates = (
            ("consolab.ttf", "consola.ttf", "arialbd.ttf", "arial.ttf")
            if bold
            else ("consola.ttf", "arial.ttf")
        )
    else:
        candidates = (
            ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "segoeuib.ttf", "arialbd.ttf")
            if bold
            else ("msyh.ttc", "simhei.ttf", "segoeui.ttf", "arial.ttf")
        )

    for fname in candidates:
        fpath = fonts_dir / fname
        if fpath.is_file():
            try:
                return ImageFont.truetype(str(fpath), size=size)
            except Exception:
                continue
        try:
            return ImageFont.truetype(fname, size=size)
        except Exception:
            continue

    return ImageFont.load_default()


@dataclass
class MoveEntry:
    """单步着法记录。"""

    step: int
    x: int
    y: int
    color: int
    elapsed_ms: int = 0
    black_winrate: float = 0.5
    eval_text: str = ""
    depth: Optional[int] = None
    timestamp: str = ""


@dataclass
class GameRecord:
    """完整对局棋谱数据结构，支持复盘回放、SGF/JSON/PNG 导出。"""

    board_size: int = 15
    moves: list[MoveEntry] = field(default_factory=list)
    winner: int = EMPTY
    engine_name: str = ""
    created_at: str = ""
    rule: int = 0

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = _now_str()

    def add_move(
        self,
        x: int,
        y: int,
        color: int,
        elapsed_ms: int = 0,
        black_winrate: float = 0.5,
        eval_text: str = "",
        depth: Optional[int] = None,
        timestamp: str = "",
    ) -> MoveEntry:
        """追加一步着法并返回创建的 ``MoveEntry``。"""
        ix, iy = int(x), int(y)
        if not (0 <= ix < self.board_size and 0 <= iy < self.board_size):
            raise ValueError(f"落子坐标 ({ix}, {iy}) 超出 {self.board_size}×{self.board_size} 棋盘范围")
        if color not in (BLACK, WHITE):
            raise ValueError(f"无效的棋子颜色: {color}，仅支持 BLACK(1) 或 WHITE(2)")

        wr = max(0.0, min(1.0, float(black_winrate)))
        entry = MoveEntry(
            step=len(self.moves) + 1,
            x=ix,
            y=iy,
            color=int(color),
            elapsed_ms=max(0, int(elapsed_ms)),
            black_winrate=wr,
            eval_text=str(eval_text or ""),
            depth=int(depth) if depth is not None else None,
            timestamp=timestamp or _now_str(),
        )
        self.moves.append(entry)
        return entry

    def clear(self) -> None:
        """清空棋谱并重置对局状态。"""
        self.moves.clear()
        self.winner = EMPTY
        self.created_at = _now_str()

    def _clamp_step(self, step_index: int) -> int:
        return max(0, min(int(step_index), len(self.moves)))

    def board_at_step(self, step_index: int) -> list[list[int]]:
        """重建第 ``step_index`` 手后的 2D 棋盘（0 表示空盘）。"""
        n = self.board_size
        board = [[EMPTY] * n for _ in range(n)]
        count = self._clamp_step(step_index)
        for entry in self.moves[:count]:
            if 0 <= entry.x < n and 0 <= entry.y < n:
                board[entry.y][entry.x] = entry.color
        return board

    def move_numbers_at_step(self, step_index: int) -> dict[tuple[int, int], int]:
        """返回第 ``step_index`` 手时盘面各棋子坐标到 1-based 手数的映射。"""
        count = self._clamp_step(step_index)
        mapping: dict[tuple[int, int], int] = {}
        for idx, entry in enumerate(self.moves[:count], start=1):
            mapping[(entry.x, entry.y)] = entry.step if entry.step > 0 else idx
        return mapping

    def winrate_series(self) -> list[float]:
        """返回逐手黑方胜率序列。"""
        return [entry.black_winrate for entry in self.moves]

    def to_sgf(self) -> str:
        """序列化为标准 SGF 五子棋格式（``GM[4]SZ[15]``）。"""
        date_str = (self.created_at or _now_str())[:10]
        rule_name = _RULE_SGF_NAMES.get(self.rule, "Freestyle")
        header_parts = [
            f"(;FF[4]GM[4]SZ[{self.board_size}]",
            "AP[YilianGomoku:3.0]",
            f"DT[{_escape_sgf_text(date_str)}]",
            f"RU[{_escape_sgf_text(rule_name)}]",
        ]
        if self.engine_name:
            header_parts.append(f"GN[{_escape_sgf_text(self.engine_name)}]")
        if self.winner == BLACK:
            header_parts.append("RE[B+]")
        elif self.winner == WHITE:
            header_parts.append("RE[W+]")

        move_parts: list[str] = []
        for entry in self.moves:
            tag = "B" if entry.color == BLACK else "W"
            coord = _coord_to_sgf(entry.x, entry.y)
            move_parts.append(f";{tag}[{coord}]")

        return "".join(header_parts) + "".join(move_parts) + ")"

    def export_sgf(self, path: Path) -> Path:
        """将当前棋谱导出为 ``.sgf`` 文件并返回写入路径。"""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_sgf(), encoding="utf-8")
        return target

    def to_dict(self) -> dict[str, Any]:
        """转换为纯 JSON 可序列化字典。"""
        return {
            "board_size": self.board_size,
            "winner": self.winner,
            "engine_name": self.engine_name,
            "created_at": self.created_at,
            "rule": self.rule,
            "moves": [asdict(m) for m in self.moves],
        }

    def save_json(self, records_dir: Optional[Path] = None) -> Path:
        """将棋谱归档为 JSON 文件至 ``records_dir``（默认 ``DEFAULT_RECORDS_DIR``）并返回文件路径。"""
        target_dir = Path(records_dir) if records_dir is not None else DEFAULT_RECORDS_DIR
        target_dir.mkdir(parents=True, exist_ok=True)

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base_name = f"game_{stamp}_{len(self.moves)}m"
        target = target_dir / f"{base_name}.json"
        suffix = 1
        while target.exists():
            target = target_dir / f"{base_name}_{suffix}.json"
            suffix += 1

        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return target

    @classmethod
    def load_json(cls, path: Path) -> "GameRecord":
        """从 JSON 文件恢复 ``GameRecord`` 实例。"""
        src = Path(path)
        raw = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"棋谱文件格式错误: {src}")

        board_size = int(raw.get("board_size", 15))
        winner = int(raw.get("winner", EMPTY))
        engine_name = str(raw.get("engine_name", ""))
        created_at = str(raw.get("created_at", ""))
        rule = int(raw.get("rule", 0))

        moves: list[MoveEntry] = []
        raw_moves = raw.get("moves", [])
        if isinstance(raw_moves, list):
            for idx, item in enumerate(raw_moves, start=1):
                if not isinstance(item, dict):
                    continue
                depth_raw = item.get("depth")
                moves.append(
                    MoveEntry(
                        step=int(item.get("step", idx)),
                        x=int(item.get("x", 0)),
                        y=int(item.get("y", 0)),
                        color=int(item.get("color", BLACK)),
                        elapsed_ms=int(item.get("elapsed_ms", 0)),
                        black_winrate=float(item.get("black_winrate", 0.5)),
                        eval_text=str(item.get("eval_text", "")),
                        depth=int(depth_raw) if depth_raw is not None else None,
                        timestamp=str(item.get("timestamp", "")),
                    )
                )

        return cls(
            board_size=board_size,
            moves=moves,
            winner=winner,
            engine_name=engine_name,
            created_at=created_at,
            rule=rule,
        )

    @staticmethod
    def list_recent_records(records_dir: Optional[Path] = None, limit: int = 15) -> list[dict[str, Any]]:
        """列出 ``records_dir`` 中最近的棋谱摘要（按修改时间倒序）。"""
        target_dir = Path(records_dir) if records_dir is not None else DEFAULT_RECORDS_DIR
        if not target_dir.is_dir() or limit <= 0:
            return []

        files = sorted(
            target_dir.glob("*.json"),
            key=lambda p: (p.stat().st_mtime, p.name),
            reverse=True,
        )
        results: list[dict[str, Any]] = []
        for fpath in files:
            if len(results) >= limit:
                break
            try:
                raw = json.loads(fpath.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    continue
                moves = raw.get("moves", [])
                move_count = len(moves) if isinstance(moves, list) else 0
                results.append(
                    {
                        "path": str(fpath),
                        "filename": fpath.name,
                        "created_at": str(raw.get("created_at", "")),
                        "move_count": move_count,
                        "winner": int(raw.get("winner", EMPTY)),
                        "engine_name": str(raw.get("engine_name", "")),
                        "board_size": int(raw.get("board_size", 15)),
                        "rule": int(raw.get("rule", 0)),
                    }
                )
            except Exception:
                continue
        return results

    def export_board_png(
        self,
        path: Path,
        step_index: Optional[int] = None,
        theme: str = "paper",
    ) -> Path:
        """导出带手数编号、A-O / 15-1 坐标及底栏信息的 900×980 高清棋谱 PNG。"""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)

        pal = _EXPORT_PALETTES.get(str(theme).lower(), _EXPORT_PALETTES["paper"])
        width, height = 900, 980
        scale = 2  # 2x 超采样抗锯齿，绘制完成后下采样至 900x980
        W, H = width * scale, height * scale

        img = Image.new("RGB", (W, H), _hex_to_rgb(pal["bg"]))
        draw = ImageDraw.Draw(img)

        # 1. 棋盘木板区域（带柔和阴影与木纹层次）
        board_left = 28 * scale
        board_top = 24 * scale
        board_size_px = 844 * scale
        board_right = board_left + board_size_px
        board_bottom = board_top + board_size_px
        radius = 16 * scale

        # 底座柔影
        draw.rounded_rectangle(
            [
                board_left + 4 * scale,
                board_top + 6 * scale,
                board_right + 4 * scale,
                board_bottom + 6 * scale,
            ],
            radius=radius,
            fill=_hex_to_rgb(pal["shadow"]),
        )
        # 外框胡桃/原木边框
        draw.rounded_rectangle(
            [board_left, board_top, board_right, board_bottom],
            radius=radius,
            fill=_hex_to_rgb(pal["board_outer"]),
        )
        # 内板榧木面
        rim = 8 * scale
        inner_l = board_left + rim
        inner_t = board_top + rim
        inner_r = board_right - rim
        inner_b = board_bottom - rim
        wood_a = _hex_to_rgb(pal["board_wood"])
        wood_b = _hex_to_rgb(pal["board_wood_alt"])
        draw.rounded_rectangle(
            [inner_l, inner_t, inner_r, inner_b],
            radius=max(4, radius - rim // 2),
            fill=wood_a,
        )

        # 细腻水平木纹条带
        stripe_step = 18 * scale
        stripe_idx = 0
        y_cursor = inner_t + 10 * scale
        while y_cursor < inner_b - 10 * scale:
            c_grain = _blend_rgb(wood_a, wood_b, 0.35 if stripe_idx % 2 == 0 else 0.15)
            draw.line(
                [(inner_l + 6 * scale, y_cursor), (inner_r - 6 * scale, y_cursor)],
                fill=c_grain,
                width=2 * scale,
            )
            y_cursor += stripe_step
            stripe_idx += 1

        # 2. 网格与星位
        n = max(5, self.board_size)
        grid_pad = 58 * scale
        gx0 = inner_l + grid_pad
        gy0 = inner_t + grid_pad
        gx1 = inner_r - grid_pad
        gy1 = inner_b - grid_pad
        cell = (gx1 - gx0) / float(n - 1)

        line_rgb = _hex_to_rgb(pal["board_line"])
        coord_rgb = _hex_to_rgb(pal["board_coord"])

        for i in range(n):
            px = round(gx0 + i * cell)
            py = round(gy0 + i * cell)
            lw = (2 * scale) if (i == 0 or i == n - 1) else max(2, scale)
            draw.line([(gx0, py), (gx1, py)], fill=line_rgb, width=lw)
            draw.line([(px, gy0), (px, gy1)], fill=line_rgb, width=lw)

        # 星位点（15x15 标准五星，其它奇数盘绘制天元）
        star_points: list[tuple[int, int]] = []
        if n == 15:
            star_points = [(3, 3), (3, 11), (11, 3), (11, 11), (7, 7)]
        elif n >= 9 and n % 2 == 1:
            c_mid = n // 2
            star_points = [(c_mid, c_mid)]
        star_r = max(4, round(cell * 0.085))
        for sx, sy in star_points:
            cx = round(gx0 + sx * cell)
            cy = round(gy0 + sy * cell)
            draw.ellipse(
                [cx - star_r, cy - star_r, cx + star_r, cy + star_r],
                fill=line_rgb,
            )

        # 3. 棋盘坐标（A-O / 15-1）
        coord_font = _load_font(size=14 * scale, bold=True, mono=True)
        coord_offset = 28 * scale
        for i in range(n):
            col_label = chr(ord("A") + i)
            cx = round(gx0 + i * cell)
            draw.text((cx, gy0 - coord_offset), col_label, fill=coord_rgb, font=coord_font, anchor="mm")
            draw.text((cx, gy1 + coord_offset), col_label, fill=coord_rgb, font=coord_font, anchor="mm")

            row_label = str(n - i)
            cy = round(gy0 + i * cell)
            draw.text((gx0 - coord_offset, cy), row_label, fill=coord_rgb, font=coord_font, anchor="mm")
            draw.text((gx1 + coord_offset, cy), row_label, fill=coord_rgb, font=coord_font, anchor="mm")

        # 4. 棋子与手数编号
        shown_steps = len(self.moves) if step_index is None else self._clamp_step(step_index)
        active_moves = self.moves[:shown_steps]
        stone_r = max(10, round(cell * 0.44))

        black_rgb = _hex_to_rgb(pal["stone_black"])
        black_hi = _hex_to_rgb(pal["stone_black_hi"])
        black_num_rgb = _hex_to_rgb(pal["stone_black_num"])
        white_rgb = _hex_to_rgb(pal["stone_white"])
        white_shade = _hex_to_rgb(pal["stone_white_shade"])
        white_border = _hex_to_rgb(pal["stone_white_border"])
        white_num_rgb = _hex_to_rgb(pal["stone_white_num"])
        stone_shadow = _hex_to_rgb(pal["stone_shadow"])
        accent_rgb = _hex_to_rgb(pal["accent"])

        font_1d = _load_font(size=max(12, round(stone_r * 0.96)), bold=True, mono=True)
        font_2d = _load_font(size=max(11, round(stone_r * 0.84)), bold=True, mono=True)
        font_3d = _load_font(size=max(10, round(stone_r * 0.68)), bold=True, mono=True)

        for idx, entry in enumerate(active_moves, start=1):
            if not (0 <= entry.x < n and 0 <= entry.y < n):
                continue
            cx = round(gx0 + entry.x * cell)
            cy = round(gy0 + entry.y * cell)
            is_last = idx == len(active_moves)
            num_val = entry.step if entry.step > 0 else idx
            num_str = str(num_val)
            num_font = font_1d if len(num_str) == 1 else (font_2d if len(num_str) == 2 else font_3d)

            # 柔和投影
            sh_off = max(2, round(stone_r * 0.11))
            draw.ellipse(
                [cx - stone_r + sh_off, cy - stone_r + sh_off, cx + stone_r + sh_off, cy + stone_r + sh_off],
                fill=stone_shadow,
            )

            if entry.color == BLACK:
                draw.ellipse(
                    [cx - stone_r, cy - stone_r, cx + stone_r, cy + stone_r],
                    fill=black_rgb,
                    outline=_blend_rgb(black_rgb, black_hi, 0.45),
                    width=max(2, scale),
                )
                # 左上温润高光月牙
                hi_r = max(3, round(stone_r * 0.34))
                hi_cx = cx - round(stone_r * 0.28)
                hi_cy = cy - round(stone_r * 0.28)
                draw.ellipse(
                    [hi_cx - hi_r, hi_cy - hi_r, hi_cx + hi_r, hi_cy + hi_r],
                    fill=_blend_rgb(black_rgb, black_hi, 0.55),
                )
                num_color = accent_rgb if is_last else black_num_rgb
            else:
                draw.ellipse(
                    [cx - stone_r, cy - stone_r, cx + stone_r, cy + stone_r],
                    fill=white_shade,
                    outline=white_border,
                    width=max(2, scale),
                )
                # 贝壳白子主高光面
                in_r = max(4, round(stone_r * 0.84))
                draw.ellipse(
                    [
                        cx - in_r - scale,
                        cy - in_r - scale,
                        cx + in_r - scale,
                        cy + in_r - scale,
                    ],
                    fill=white_rgb,
                )
                num_color = accent_rgb if is_last else white_num_rgb

            # 最后一手朱砂外环点缀（不遮挡手数数字）
            if is_last:
                ring_r = stone_r - max(2, round(stone_r * 0.10))
                draw.ellipse(
                    [cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r],
                    outline=accent_rgb,
                    width=max(3, 2 * scale),
                )

            draw.text((cx, cy), num_str, fill=num_color, font=num_font, anchor="mm")

        # 5. 底栏信息卡片（胜负、手数、引擎、胜率、日期）
        footer_top = 886 * scale
        footer_bottom = 960 * scale
        draw.rounded_rectangle(
            [board_left, footer_top, board_right, footer_bottom],
            radius=12 * scale,
            fill=_hex_to_rgb(pal["card"]),
            outline=_hex_to_rgb(pal["border"]),
            width=scale,
        )

        title_font = _load_font(size=18 * scale, bold=True)
        sub_font = _load_font(size=13 * scale, bold=False)
        badge_font = _load_font(size=13 * scale, bold=True)

        text_pri = _hex_to_rgb(pal["text_primary"])
        text_sec = _hex_to_rgb(pal["text_secondary"])
        text_mut = _hex_to_rgb(pal["text_muted"])

        # 左侧品牌与规则
        draw.text(
            (board_left + 20 * scale, footer_top + 24 * scale),
            "弈连 · 五子棋谱",
            fill=text_pri,
            font=title_font,
            anchor="lm",
        )
        rule_label = _RULE_CN_NAMES.get(self.rule, "自由规则")
        step_note = (
            f"第 {shown_steps} / {len(self.moves)} 手"
            if step_index is not None and shown_steps != len(self.moves)
            else f"共 {shown_steps} 手"
        )
        draw.text(
            (board_left + 20 * scale, footer_top + 52 * scale),
            f"{rule_label}  ·  {step_note}  ·  {self.created_at[:16]}",
            fill=text_sec,
            font=sub_font,
            anchor="lm",
        )

        # 胜负徽章
        if self.winner == BLACK:
            result_text = "黑方胜"
        elif self.winner == WHITE:
            result_text = "白方胜"
        else:
            result_text = "对局进行中" if shown_steps > 0 else "空盘棋谱"

        badge_x0 = board_left + 188 * scale
        badge_y0 = footer_top + 12 * scale
        badge_w = (26 + len(result_text) * 14) * scale
        badge_y1 = footer_top + 36 * scale
        draw.rounded_rectangle(
            [badge_x0, badge_y0, badge_x0 + badge_w, badge_y1],
            radius=11 * scale,
            fill=_hex_to_rgb(pal["badge_bg"]),
        )
        draw.text(
            (badge_x0 + badge_w // 2, (badge_y0 + badge_y1) // 2),
            result_text,
            fill=_hex_to_rgb(pal["badge_fg"]),
            font=badge_font,
            anchor="mm",
        )

        # 右侧引擎与最新胜率评估
        engine_label = self.engine_name or "内置 AI 引擎"
        draw.text(
            (board_right - 20 * scale, footer_top + 24 * scale),
            engine_label,
            fill=text_pri,
            font=sub_font,
            anchor="rm",
        )
        if active_moves:
            last_m = active_moves[-1]
            wr_pct = int(round(last_m.black_winrate * 100))
            eval_suffix = f" ({last_m.eval_text})" if last_m.eval_text else ""
            right_sub = f"黑胜率 {wr_pct}%{eval_suffix}"
        else:
            right_sub = "Yilian Gomoku V3.0"
        draw.text(
            (board_right - 20 * scale, footer_top + 52 * scale),
            right_sub,
            fill=text_mut,
            font=sub_font,
            anchor="rm",
        )

        # 下采样至 900×980 输出高清抗锯齿 PNG
        resampling = getattr(Image, "Resampling", Image).LANCZOS
        final_img = img.resize((width, height), resample=resampling)
        final_img.save(str(target), format="PNG", optimize=True)
        return target


__all__ = [
    "DEFAULT_RECORDS_DIR",
    "GameRecord",
    "MoveEntry",
]
