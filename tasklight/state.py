"""灯色判定。纯函数，不做任何 I/O。"""
from __future__ import annotations

import re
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
    SERVICE = "service"
    IDLE = "idle"


LIGHT_LABELS = {
    Light.WAITING: "等待确认",
    Light.BUSY: "忙碌",
    Light.BACKGROUND: "后台运行",
    Light.SERVICE: "常驻服务",
    Light.IDLE: "待机",
}

# 手动起来供人访问的开发服务：它们永不自行退出，「等它跑完」这个前提不成立，
# 所以不该和真后台任务共用橙灯。认不出的一律退回普通后台任务 —— 少提醒一次
# 比漏提醒一次糟得多。

# 右边界必须是命令真正结束的位置，光靠 `\b` 收不住：`vite build`、
# `npm run dev-check`、`cat vite.config.ts` 都能骗过 `\b`，一次性任务被降级成
# 「不用管我」的服务比漏判更糟。允许 `:` 收尾是因为 npm 用 `dev:mock` 这种
# 命名空间写法表示 dev server 的变体。
_ENDS = r"(?=[\s;|&:]|$)"
# 程序名还要容忍 Windows 装出来的 `uvicorn.exe`，但不能顺带把
# `tail -f /tmp/uvicorn.log` 里的文件名也算进来。
_PROG = r"(?=[\s;|&]|$|\.exe\b)"

SERVICE_PATTERNS = (
    rf"\b(uvicorn|gunicorn|hypercorn|daphne|waitress-serve|nodemon){_PROG}",
    rf"\b(npm|pnpm|yarn|bun)\s+(run\s+)?(dev|start|serve|preview){_ENDS}",
    rf"\bnext\s+(dev|start){_ENDS}",
    # vite 不带子命令就是起 dev server，带 build 却是跑完就退出的一次性任务
    rf"\bvite{_ENDS}(?!\s+build)",
    rf"\b(webpack-dev-server|webpack\s+serve|ng\s+serve){_ENDS}",
    rf"\bflask\s+run{_ENDS}",
    rf"\bmanage\.py\s+runserver{_ENDS}",
    rf"\bstreamlit\s+run{_ENDS}",
    rf"\bhttp\.server{_ENDS}",
    rf"\brails\s+s(erver)?{_ENDS}",
    rf"\bartisan\s+serve{_ENDS}",
    rf"\bdotnet\s+watch{_ENDS}",
    rf"\b(hugo\s+server|jekyll\s+serve|mkdocs\s+serve){_ENDS}",
)
_SERVICE_RE = re.compile("|".join(SERVICE_PATTERNS), re.IGNORECASE)


def is_service_command(command) -> bool:
    """命令看着像常驻开发服务就为真。

    只认命令文本，不查端口也不扫进程：判定要能在 hook 的冷启动进程里零成本
    跑完，也要能在测试里当纯函数验。`\\bvite\\b` 不会命中 `vitest`，
    `npm run build` 这类一次性命令也不在名单里。
    """
    if not isinstance(command, str):
        return False
    return _SERVICE_RE.search(command) is not None


@dataclass(frozen=True)
class Slot:
    session_id: str
    state: str
    cwd: str
    bg_count: int
    updated_at: float
    pending_agents: int
    pending_tasks: int
    svc_count: int = 0

    @property
    def background_total(self) -> int:
        """刻意不含 svc_count：两者要分成两种灯，混在一起就又只有一个橙灯了。"""
        return self.bg_count + self.pending_agents + self.pending_tasks


def resolve(slots: list[Slot]) -> Light:
    if any(s.state == SESSION_WAITING for s in slots):
        return Light.WAITING
    if any(s.state == SESSION_BUSY for s in slots):
        return Light.BUSY
    if any(s.background_total for s in slots):
        return Light.BACKGROUND
    if any(s.svc_count for s in slots):
        return Light.SERVICE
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


_URGENCY = {
    Light.WAITING: 0,
    Light.BUSY: 1,
    Light.BACKGROUND: 2,
    Light.SERVICE: 3,
    Light.IDLE: 4,
}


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
