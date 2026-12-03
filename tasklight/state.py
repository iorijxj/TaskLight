"""灯色判定。纯函数，不做任何 I/O。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Mapping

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
# 命名空间写法表示 dev server 的变体。收尾的引号、右括号对应 `bash -c "npm run dev"`
# 和子 shell `(cd web && npm run dev)`。
_ENDS = r"""(?=[\s;|&:"')]|$)"""
# 程序名还要容忍 Windows 装出来的 `uvicorn.exe`，但不能顺带把
# `tail -f /tmp/uvicorn.log` 里的文件名也算进来。
_PROG = r"""(?=[\s;|&"')]|$|\.exe\b)"""

# 程序名只在「命令位置」匹配：行首或 `;`、`|`、`&`、引号、左括号之后（后两者覆盖
# `bash -c "npm run dev"` 和子 shell）。否则
# `pip install uvicorn`、`cd packages/vite && ...`、`npm run vite:build` 里的
# 包名、路径、脚本名都会被当成在执行服务。
_DIR = r"(?:[^\s;|&]*[/\\])?"  # 可带路径前缀，如 ./.venv/Scripts/uvicorn.exe
_PY = r"(?:python3?|py)(?:\.exe)?"
# 允许的启动器前缀：它们只是转手执行后面的程序
_LAUNCHER = rf"(?:{_DIR}(?:npx|pnpm\s+exec|uv\s+run|{_PY}\s+-m)\s+)*"
_CMD = rf"""(?:^|[;|&"'(])\s*{_LAUNCHER}{_DIR}"""

SERVICE_PATTERNS = (
    rf"{_CMD}(uvicorn|gunicorn|hypercorn|daphne|waitress-serve|nodemon){_PROG}",
    rf"{_CMD}(npm|pnpm|yarn|bun)\s+(run\s+)?(dev|start|serve|preview){_ENDS}",
    rf"{_CMD}next\s+(dev|start){_ENDS}",
    # vite 不带子命令就是起 dev server，带 build 却是跑完就退出的一次性任务
    rf"{_CMD}vite{_ENDS}(?!\s+build)",
    rf"{_CMD}(webpack-dev-server|webpack\s+serve|ng\s+serve){_ENDS}",
    rf"{_CMD}flask\s+run{_ENDS}",
    rf"{_CMD}(?:{_PY}\s+)?manage\.py\s+runserver{_ENDS}",
    rf"{_CMD}streamlit\s+run{_ENDS}",
    rf"{_CMD}http\.server{_ENDS}",
    rf"{_CMD}rails\s+s(erver)?{_ENDS}",
    rf"{_CMD}artisan\s+serve{_ENDS}",
    rf"{_CMD}dotnet\s+watch{_ENDS}",
    rf"{_CMD}(hugo\s+server|jekyll\s+serve|mkdocs\s+serve){_ENDS}",
)
_SERVICE_RE = re.compile("|".join(SERVICE_PATTERNS), re.IGNORECASE | re.MULTILINE)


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
    svc_count: int = 0
    claude_pid: int = 0
    # 本轮对话起点（UserPromptSubmit 时写入）。updated_at 每次写槽位都会刷新，
    # 打断兜底拿它当 since 会被后续的计数写入冲掉
    turn_at: float = 0.0

    @property
    def background_total(self) -> int:
        """刻意不含 svc_count：两者要分成两种灯，混在一起就又只有一个橙灯了。"""
        return self.bg_count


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
    """一个会话一行。key 是 session_id，用来对上性能采样的 ProjectLoad。
    cwd / title / custom / 计数只给悬停浮窗用，渲染只看 name 和 light。"""

    name: str
    light: Light
    key: str = ""
    cwd: str = ""
    title: str = ""   # transcript 里的会话标题（custom-title 优先于 ai-title）
    custom: str = ""  # TaskLight 里的自定义名
    bg_count: int = 0
    svc_count: int = 0


def project_name(cwd: str) -> str:
    # 手工切分而不用 pathlib：cwd 来自 hook 原样透传，可能混用正反斜杠。
    # 盘符根目录（"E:\\" → 切出 "E:"）没有目录名可言，一并归入未知。
    name = cwd.replace("\\", "/").rstrip("/").rpartition("/")[2]
    if not name or name.endswith(":"):
        return "(未知)"
    return name


def resolve_name(custom: str, title: str, cwd: str) -> str:
    """显示名优先级：自定义名 > 会话标题（/rename 或 Claude 自动标题）> 目录名。"""
    return custom or title or project_name(cwd)


def project_pids(slots: list[Slot]) -> dict[str, list[int]]:
    """{session_id: [claude_pid...]}，交给性能采样线程；claude_pid 未知（0）的跳过。"""
    return {s.session_id: [s.claude_pid] for s in slots if s.claude_pid}


def group_rows(
    slots: list[Slot],
    titles: Mapping[str, str] | None = None,
    customs: Mapping[str, str] | None = None,
) -> list[ProjectRow]:
    """每个会话一行；无会话时给一行绿灯占位，保证窗口始终存在。

    不再按项目合并：同一项目开两个会话，用户要分别知道哪个在等确认。
    排序末位用 session_id，保证同名、同紧急度的行顺序稳定，不会来回跳。
    """
    if not slots:
        return [ProjectRow(name="", light=Light.IDLE)]
    titles = titles or {}
    customs = customs or {}
    rows = [_session_row(s, titles.get(s.session_id, ""), customs.get(s.session_id, "")) for s in slots]
    return sorted(rows, key=lambda r: (_URGENCY[r.light], r.name, r.key))


def _session_row(slot: Slot, title: str, custom: str) -> ProjectRow:
    return ProjectRow(
        name=resolve_name(custom, title, slot.cwd),
        light=resolve([slot]),
        key=slot.session_id,
        cwd=slot.cwd,
        title=title,
        custom=custom,
        bg_count=slot.bg_count,
        svc_count=slot.svc_count,
    )
