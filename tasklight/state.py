"""灯色判定。纯函数，不做任何 I/O。"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

SESSION_IDLE = "idle"
SESSION_BUSY = "busy"
SESSION_WAITING = "waiting"


class Light(Enum):
    """按语义命名而非按颜色 —— 颜色和闪不闪都属于表现层，由 widget 决定。"""

    WAITING = "waiting"
    BUSY = "busy"
    BACKGROUND = "background"
    IDLE = "idle"


LIGHT_LABELS = {
    Light.WAITING: "等待确认",
    Light.BUSY: "忙碌",
    Light.BACKGROUND: "后台运行",
    Light.IDLE: "待机",
}


@dataclass(frozen=True)
class Slot:
    session_id: str
    state: str
    cwd: str
    bg_count: int
    updated_at: float
    pending_agents: int
    pending_tasks: int

    @property
    def background_total(self) -> int:
        return self.bg_count + self.pending_agents + self.pending_tasks


def resolve(slots: list[Slot]) -> Light:
    if any(s.state == SESSION_WAITING for s in slots):
        return Light.WAITING
    if any(s.state == SESSION_BUSY for s in slots):
        return Light.BUSY
    if any(s.background_total for s in slots):
        return Light.BACKGROUND
    return Light.IDLE


MAX_TOOLTIP_NAMES = 3


def summarize(rows: list[ProjectRow]) -> str:
    """托盘 tooltip：最紧急状态 + 项目名列表。rows 已按紧急度排好序。"""
    names = [r.name for r in rows if r.name]
    if not names:
        return LIGHT_LABELS[Light.IDLE]
    text = f"{LIGHT_LABELS[rows[0].light]} · {'、'.join(names[:MAX_TOOLTIP_NAMES])}"
    if len(names) > MAX_TOOLTIP_NAMES:
        text += f" 等{len(names)}个项目"
    return text


_URGENCY = {Light.WAITING: 0, Light.BUSY: 1, Light.BACKGROUND: 2, Light.IDLE: 3}


@dataclass(frozen=True)
class ProjectRow:
    name: str
    light: Light


def project_name(cwd: str) -> str:
    # 手工切分而不用 pathlib：cwd 来自 hook 原样透传，可能混用正反斜杠。
    # 盘符根目录（"E:\\" → 切出 "E:"）没有目录名可言，一并归入未知。
    name = cwd.replace("\\", "/").rstrip("/").rpartition("/")[2]
    if not name or name.endswith(":"):
        return "(未知)"
    return name


def group_rows(slots: list[Slot]) -> list[ProjectRow]:
    """按 cwd 分组，组内取最紧急状态；无会话时给一行绿灯占位，保证窗口始终存在。"""
    if not slots:
        return [ProjectRow(name="", light=Light.IDLE)]
    # 分组键用归一化 cwd（大小写不敏感、统一斜杠），basename 只作显示名：
    # 否则不同路径同名会被误并（E:\work\web 与 D:\other\web），
    # Windows 下同一路径大小写/斜杠不同又会被误裂成两行。
    groups: dict[str, list[Slot]] = {}
    labels: dict[str, str] = {}
    for s in slots:
        key = s.cwd.replace("\\", "/").rstrip("/").lower()
        groups.setdefault(key, []).append(s)
        labels[key] = project_name(s.cwd)
    rows = [ProjectRow(name=labels[key], light=resolve(group)) for key, group in groups.items()]
    return sorted(rows, key=lambda r: (_URGENCY[r.light], r.name))
