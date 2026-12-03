"""悬停浮窗的内容生成。纯函数，不碰 tkinter —— 排版（分行、对齐）全在这里定好，
浮窗只负责把 TipContent 摆出来。"""
from __future__ import annotations

from dataclasses import dataclass

from .header import GaugeView, HeaderCell
from .metrics import TOP_N
from .state import LIGHT_LABELS, ProjectRow

NO_DATA = "暂无数据"
RENAME_HINT = "双击可改名"
SESSION_ID_LEN = 8
UNKNOWN_CWD = "(未知)"


@dataclass(frozen=True)
class TipContent:
    title: str
    lines: tuple[str, ...] = ()
    hint: str = ""


def gauge_tip(cell: HeaderCell) -> TipContent:
    """总览格：标签 + 数值，完整的占用最高进程，以及前 3 名。"""
    view = cell.gauge
    if view.pct is None:
        return TipContent(cell.label, (NO_DATA,))
    lines = [f"占用最高：{cell.top}"]
    if cell.tops:
        lines.append(f"前 {min(TOP_N, len(cell.tops))} 名")
        lines.extend(f"  {name}  {value}" for name, value in cell.tops)
    return TipContent(f"{cell.label}  {view.text}", tuple(lines))


def row_tip(row: ProjectRow, view: GaugeView | None) -> TipContent:
    lines: list[str] = []
    if row.title and row.title != row.name:
        lines.append(f"会话标题：{row.title}")
    lines.append(f"项目：{row.cwd or UNKNOWN_CWD}")
    lines.append(f"状态：{LIGHT_LABELS[row.light]}")
    lines.append(f"后台任务 {row.bg_count} · 常驻服务 {row.svc_count}")
    if view is None or view.pct is None:
        lines.append(f"进程：{NO_DATA}")
    else:
        lines.append(f"CPU {view.pct}% · 内存 {view.text}")
    if row.key:
        lines.append(f"会话：{row.key[:SESSION_ID_LEN]}")
    return TipContent(row.name, tuple(lines), RENAME_HINT)


def balance_tip(details: str) -> TipContent:
    """余额铭牌：正文沿用托盘「今日明细」的同一份文本。"""
    return TipContent("余额", tuple(details.splitlines()))
