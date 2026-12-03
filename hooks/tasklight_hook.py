"""Claude Code hook 入口。任何异常都吞掉并以 0 退出 —— 红绿灯坏掉绝不能拖累写代码。"""
from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tasklight import store  # noqa: E402
from tasklight.state import (  # noqa: E402
    SESSION_BUSY,
    SESSION_IDLE,
    SESSION_WAITING,
    is_service_command,
)

# 这三类通知都表示「Claude 停在那儿等人」，对用户来说都是该亮红橙快闪的等待
WAITING_NOTIFICATIONS = frozenset(
    {"permission_prompt", "worker_permission_prompt", "agent_needs_input"}
)
# 子 agent 发起的等待：批准后写的是子 agent 自己的 transcript，主文件不动，
# 面板侧的 transcript 兜底解不开，只能靠 SubagentStop 恢复（见 _maybe_end_agent_wait）
AGENT_WAIT_NOTIFICATIONS = frozenset({"worker_permission_prompt", "agent_needs_input"})
# Claude Code 内部的后台活动，用户不需要等它，不计入任何灯
IGNORED_TASK_TYPES = frozenset({"dream", "auto_mode_scan"})
# 只有这两类带 command，才能区分常驻服务与普通后台任务
COMMAND_TASK_TYPES = frozenset({"shell", "monitor"})
# `claude -p`（sdk-cli）和 Agent SDK（sdk-ts / sdk-py）是脚本发起的一次性会话，
# 没人盯着看，不该在面板上闪一下红灯
SDK_ENTRYPOINT_PREFIX = "sdk-"
STATE_EVENTS = {
    "SessionStart": SESSION_IDLE,
    "UserPromptSubmit": SESSION_BUSY,
    "Stop": SESSION_IDLE,
    "StopFailure": SESSION_IDLE,
    # 按 Esc / 拒绝授权不发 Stop，不处理的话槽位会卡在 busy 直到过期。
    # 载荷未必带 background_tasks，没带就保留原计数（_write_state 已按此处理）。
    "Interrupt": SESSION_IDLE,
}


def handle(payload: dict, root: Path, env: Mapping[str, str] | None = None) -> None:
    env = os.environ if env is None else env
    if env.get("CLAUDE_CODE_ENTRYPOINT", "").startswith(SDK_ENTRYPOINT_PREFIX):
        return
    event = payload.get("hook_event_name")
    session_id = payload.get("session_id")
    if not event or not session_id:
        return

    pid = _claude_pid_fields(env)
    if event in STATE_EVENTS:
        _write_state(root, session_id, event, payload, pid)
    elif event == "Notification":
        kind = payload.get("notification_type")
        if kind in WAITING_NOTIFICATIONS:
            _write_waiting(root, session_id, kind, pid)
    elif event == "SubagentStop":
        _write_background_count(root, session_id, payload, pid)
    elif event == "SessionEnd":
        store.drop_session(root, session_id)


def _claude_pid_fields(env: Mapping[str, str]) -> dict[str, int]:
    """CLAUDE_PID 就是该会话的 claude.exe（hook 的直接父进程是临时 shell，不能用 ppid）。
    面板靠它判断会话进程是否还活着；环境变量来自外部，必须是纯数字才信。"""
    raw = env.get("CLAUDE_PID", "")
    return {"claude_pid": int(raw)} if raw.isascii() and raw.isdigit() else {}


def _write_state(
    root: Path, session_id: str, event: str, payload: dict, pid: dict[str, int]
) -> None:
    # 状态事件说明主会话已经往前走了，子 agent 等待的记录随之作废
    fields = {"state": STATE_EVENTS[event], "wait_from": "", **pid}
    if payload.get("cwd"):
        fields["cwd"] = payload["cwd"]
    if "background_tasks" in payload:
        fields.update(_running_counts(payload))
    if event == "UserPromptSubmit":
        # 每次写槽位 updated_at 都会刷新，回合起点单独记，给打断兜底当 since 用
        fields["turn_at"] = time.time()
    store.write_slot(root, session_id, **fields)


def _write_background_count(
    root: Path, session_id: str, payload: dict, pid: dict[str, int]
) -> None:
    if "background_tasks" not in payload:
        return
    # 结束中的子 agent 仍把自己列为 running（实测），不排除就会多算一个
    exclude = payload.get("agent_id")
    fields = {**_running_counts(payload, exclude), **pid}
    fields.update(_maybe_end_agent_wait(root, session_id, payload, exclude))
    store.write_slot(root, session_id, **fields)


def _write_waiting(root: Path, session_id: str, kind: str, pid: dict[str, int]) -> None:
    """wait_from 记进入等待前的主会话状态，空串表示主会话自己在等授权。
    已经在等时不覆盖：主会话的等待优先，子 agent 连续等待记住最初的状态。"""
    current = store.read_fields(root, session_id)
    state = current.get("state") or SESSION_IDLE
    if state == SESSION_WAITING:
        wait_from = current.get("wait_from") or ""
    else:
        wait_from = state
    if kind not in AGENT_WAIT_NOTIFICATIONS:
        wait_from = ""
    store.write_slot(root, session_id, state=SESSION_WAITING, wait_from=wait_from, **pid)


def _maybe_end_agent_wait(
    root: Path, session_id: str, payload: dict, exclude_id: str | None
) -> dict[str, str]:
    """子 agent 结束时恢复主会话状态 —— 但只在再没有别的 agent 在跑时：
    通知不带是哪个 agent 在等（未实测到），宁可晚灭，不能早灭。"""
    current = store.read_fields(root, session_id)
    wait_from = current.get("wait_from")
    if current.get("state") != SESSION_WAITING or not wait_from:
        return {}
    if _running_agents(payload, exclude_id):
        return {}
    return {"state": wait_from, "wait_from": ""}


def _running_agents(payload: dict, exclude_id: str | None) -> int:
    """仍在跑、可能在等授权的 agent 类任务数（shell / monitor 不会申请授权）。"""
    count = 0
    for task in payload.get("background_tasks") or []:
        task = task or {}
        if task.get("status", "running") != "running" or task.get("id") == exclude_id:
            continue
        kind = task.get("type") or "shell"
        if kind not in COMMAND_TASK_TYPES and kind not in IGNORED_TASK_TYPES:
            count += 1
    return count


def _running_counts(payload: dict, exclude_id: str | None = None) -> dict[str, int]:
    """Stop / SubagentStop 的 payload 直接给出该会话的后台任务列表，无需扫进程推断。

    按 `type` 分类：dream / auto_mode_scan 是内部任务，不计；shell / monitor 按命令
    分成手动起的常驻开发服务（`svc_count`）与「等它跑完」的后台任务（`bg_count`）——
    前者永不自己退出，跟后者共用一盏橙灯的话，橙灯就永远亮着，也就不再有提醒意义；
    其余运行中的类型（subagent 等）都算后台任务。缺少 status 字段的按运行中计。
    """
    plain = services = 0
    for task in payload.get("background_tasks") or []:
        task = task or {}
        if task.get("status", "running") != "running":
            continue
        if task.get("type") in IGNORED_TASK_TYPES:
            continue
        if exclude_id is not None and task.get("id") == exclude_id:
            continue
        # 缺 type 的老格式载荷同样可能带 command，按 shell 处理
        kind = task.get("type") or "shell"
        if kind in COMMAND_TASK_TYPES and is_service_command(task.get("command")):
            services += 1
        else:
            plain += 1
    return {"bg_count": plain, "svc_count": services}


def main() -> None:
    # 必须从 buffer 读原始字节自行按 UTF-8 解码：sys.stdin.read() 在 Windows 上
    # 会用 locale 编码（cp936）去解 UTF-8 的 payload，遇到解不了的字节就产生
    # surrogate 字符，写槽位时抛 UnicodeEncodeError —— 实测会让所有含中文的
    # 事件静默丢失，红绿灯彻底失灵。
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    root = Path(os.environ.get("TASKLIGHT_ROOT") or store.DEFAULT_ROOT)
    handle(json.loads(raw), root)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        if os.environ.get("TASKLIGHT_DEBUG"):
            import traceback

            log = store.DEFAULT_ROOT / "hook.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as f:
                f.write(f"{time.time()} {traceback.format_exc()}\n")
    sys.exit(0)
