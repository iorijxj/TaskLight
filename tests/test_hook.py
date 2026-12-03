import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hooks.tasklight_hook import handle
from tasklight import store
from tasklight.state import SESSION_BUSY, SESSION_IDLE, SESSION_WAITING

HOOK = Path(__file__).resolve().parent.parent / "hooks" / "tasklight_hook.py"


def only_slot(tmp_path):
    slots = store.read_slots(tmp_path, now=time.time())
    assert len(slots) == 1
    return slots[0]


def test_会话开始建槽位(tmp_path):
    handle({"hook_event_name": "SessionStart", "session_id": "s1", "cwd": "E:\\p"}, tmp_path)
    slot = only_slot(tmp_path)
    assert slot.state == SESSION_IDLE
    assert slot.cwd == "E:\\p"


def test_提交提示转忙碌(tmp_path):
    handle({"hook_event_name": "SessionStart", "session_id": "s1", "cwd": "E:\\p"}, tmp_path)
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path)
    assert only_slot(tmp_path).state == SESSION_BUSY


def test_提交提示记录回合起点turn_at(tmp_path):
    before = time.time()
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path)
    assert only_slot(tmp_path).turn_at >= before


def test_后续写入不冲掉turn_at(tmp_path):
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path)
    turn_at = only_slot(tmp_path).turn_at
    handle({"hook_event_name": "SubagentStop", "session_id": "s1", "background_tasks": []}, tmp_path)
    assert only_slot(tmp_path).turn_at == turn_at


def test_权限通知转等待(tmp_path):
    handle(
        {
            "hook_event_name": "Notification",
            "session_id": "s1",
            "notification_type": "permission_prompt",
        },
        tmp_path,
    )
    assert only_slot(tmp_path).state == SESSION_WAITING


def test_其他类型通知不改状态(tmp_path):
    handle({"hook_event_name": "SessionStart", "session_id": "s1"}, tmp_path)
    handle(
        {"hook_event_name": "Notification", "session_id": "s1", "notification_type": "auth_success"},
        tmp_path,
    )
    assert only_slot(tmp_path).state == SESSION_IDLE


def test_停止转空闲(tmp_path):
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path)
    handle({"hook_event_name": "Stop", "session_id": "s1"}, tmp_path)
    assert only_slot(tmp_path).state == SESSION_IDLE


def test_停止失败也转空闲(tmp_path):
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path)
    handle({"hook_event_name": "StopFailure", "session_id": "s1"}, tmp_path)
    assert only_slot(tmp_path).state == SESSION_IDLE


def test_中断事件让忙碌转空闲(tmp_path):
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path)
    handle({"hook_event_name": "Interrupt", "session_id": "s1", "source": "user"}, tmp_path)
    assert only_slot(tmp_path).state == SESSION_IDLE


def test_中断不带后台任务字段时保留原计数(tmp_path):
    handle(
        {"hook_event_name": "Stop", "session_id": "s1", "background_tasks": [{"id": "b1"}]},
        tmp_path,
    )
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path)
    handle({"hook_event_name": "Interrupt", "session_id": "s1"}, tmp_path)
    slot = only_slot(tmp_path)
    assert slot.state == SESSION_IDLE
    assert slot.bg_count == 1


def test_中断带后台任务字段时更新计数(tmp_path):
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path)
    handle(
        {"hook_event_name": "Interrupt", "session_id": "s1", "background_tasks": [{"id": "b1"}]},
        tmp_path,
    )
    assert only_slot(tmp_path).bg_count == 1


def test_会话结束清空槽位(tmp_path):
    handle({"hook_event_name": "SessionStart", "session_id": "s1"}, tmp_path)
    handle({"hook_event_name": "SessionEnd", "session_id": "s1"}, tmp_path)
    assert store.read_slots(tmp_path, now=time.time()) == []


def test_不再处理子agent启动事件(tmp_path):
    handle({"hook_event_name": "SubagentStart", "session_id": "s1", "agent_id": "a1"}, tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "event", ["worker_permission_prompt", "agent_needs_input", "permission_prompt"]
)
def test_等待类通知都转等待(tmp_path, event):
    handle(
        {"hook_event_name": "Notification", "session_id": "s1", "notification_type": event},
        tmp_path,
    )
    assert only_slot(tmp_path).state == SESSION_WAITING


def stop_with(tasks, **extra):
    return {"hook_event_name": "Stop", "session_id": "s1", "background_tasks": tasks, **extra}


def test_内部任务类型不计数(tmp_path):
    handle(
        stop_with(
            [
                {"id": "d1", "type": "dream", "status": "running"},
                {"id": "m1", "type": "auto_mode_scan", "status": "running"},
            ]
        ),
        tmp_path,
    )
    slot = only_slot(tmp_path)
    assert (slot.bg_count, slot.svc_count) == (0, 0)


def test_shell和monitor按命令分服务与后台(tmp_path):
    handle(
        stop_with(
            [
                {"id": "1", "type": "shell", "status": "running", "command": "vite --port 1"},
                {"id": "2", "type": "monitor", "status": "running", "command": "uvicorn a:b"},
                {"id": "3", "type": "monitor", "status": "running", "command": "tail -f x.log"},
                {"id": "4", "type": "shell", "status": "running", "command": "sleep 300"},
            ]
        ),
        tmp_path,
    )
    slot = only_slot(tmp_path)
    assert (slot.bg_count, slot.svc_count) == (2, 2)


def test_子agent类型任务算后台且不看命令(tmp_path):
    handle(
        stop_with(
            [{"id": "a1", "type": "subagent", "status": "running", "command": "uvicorn a:b"}]
        ),
        tmp_path,
    )
    slot = only_slot(tmp_path)
    assert (slot.bg_count, slot.svc_count) == (1, 0)


def test_子agent结束时不把自己算进计数(tmp_path):
    handle(
        {
            "hook_event_name": "SubagentStop",
            "session_id": "s1",
            "agent_id": "a1",
            "background_tasks": [
                {"id": "a1", "type": "subagent", "status": "running"},
                {"id": "a2", "type": "subagent", "status": "running"},
            ],
        },
        tmp_path,
    )
    assert only_slot(tmp_path).bg_count == 1


def test_stop不排除任何id(tmp_path):
    handle(stop_with([{"id": "a1", "type": "subagent", "status": "running"}]), tmp_path)
    assert only_slot(tmp_path).bg_count == 1


def test_stop带运行中后台任务时记数(tmp_path):
    handle({"hook_event_name": "SessionStart", "session_id": "s1"}, tmp_path)
    handle(
        {
            "hook_event_name": "Stop",
            "session_id": "s1",
            "background_tasks": [
                {"id": "b1", "status": "running"},
                {"id": "b2", "status": "running"},
            ],
        },
        tmp_path,
    )
    assert only_slot(tmp_path).bg_count == 2


def test_已完成的后台任务不计数(tmp_path):
    handle(
        {
            "hook_event_name": "Stop",
            "session_id": "s1",
            "background_tasks": [
                {"id": "b1", "status": "completed"},
                {"id": "b2", "status": "running"},
            ],
        },
        tmp_path,
    )
    assert only_slot(tmp_path).bg_count == 1


def test_后台任务清空后归零(tmp_path):
    handle(
        {"hook_event_name": "Stop", "session_id": "s1", "background_tasks": [{"id": "b1"}]},
        tmp_path,
    )
    assert only_slot(tmp_path).bg_count == 1
    handle({"hook_event_name": "Stop", "session_id": "s1", "background_tasks": []}, tmp_path)
    assert only_slot(tmp_path).bg_count == 0


def test_缺status字段按运行中计(tmp_path):
    handle(
        {"hook_event_name": "Stop", "session_id": "s1", "background_tasks": [{"id": "b1"}]},
        tmp_path,
    )
    assert only_slot(tmp_path).bg_count == 1


def test_没有background_tasks字段时不动计数(tmp_path):
    handle(
        {"hook_event_name": "Stop", "session_id": "s1", "background_tasks": [{"id": "b1"}]},
        tmp_path,
    )
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path)
    assert only_slot(tmp_path).bg_count == 1


def test_常驻服务单独计数而不进后台计数(tmp_path):
    handle(
        {
            "hook_event_name": "Stop",
            "session_id": "s1",
            "background_tasks": [
                {"id": "b1", "status": "running", "command": "uvicorn app.main:app --port 18832"}
            ],
        },
        tmp_path,
    )
    slot = only_slot(tmp_path)
    assert slot.bg_count == 0
    assert slot.svc_count == 1


def test_服务与后台任务同时存在时分开计数(tmp_path):
    handle(
        {
            "hook_event_name": "Stop",
            "session_id": "s1",
            "background_tasks": [
                {"id": "b1", "status": "running", "command": "pnpm exec next dev -p 13002"},
                {"id": "b2", "status": "running", "command": "uvicorn app.main:app --port 19528"},
                {"id": "b3", "status": "running", "command": "sleep 295; tail -2 run.log"},
            ],
        },
        tmp_path,
    )
    slot = only_slot(tmp_path)
    assert slot.bg_count == 1
    assert slot.svc_count == 2


def test_已停掉的服务不计数(tmp_path):
    handle(
        {
            "hook_event_name": "Stop",
            "session_id": "s1",
            "background_tasks": [
                {"id": "b1", "status": "completed", "command": "uvicorn app.main:app"}
            ],
        },
        tmp_path,
    )
    assert only_slot(tmp_path).svc_count == 0


def test_服务计数清空后归零(tmp_path):
    handle(
        {
            "hook_event_name": "Stop",
            "session_id": "s1",
            "background_tasks": [{"id": "b1", "command": "uvicorn app.main:app"}],
        },
        tmp_path,
    )
    assert only_slot(tmp_path).svc_count == 1
    handle({"hook_event_name": "Stop", "session_id": "s1", "background_tasks": []}, tmp_path)
    assert only_slot(tmp_path).svc_count == 0


def test_没有command字段的后台任务算普通任务(tmp_path):
    """实测 payload 一直带 command，但缺了也不能把它错判成「不用管」的服务。"""
    handle(
        {
            "hook_event_name": "Stop",
            "session_id": "s1",
            "background_tasks": [{"id": "b1", "status": "running"}],
        },
        tmp_path,
    )
    slot = only_slot(tmp_path)
    assert slot.bg_count == 1
    assert slot.svc_count == 0


def test_子agent结束时也更新服务计数(tmp_path):
    handle({"hook_event_name": "SessionStart", "session_id": "s1"}, tmp_path)
    handle(
        {
            "hook_event_name": "SubagentStop",
            "session_id": "s1",
            "agent_id": "a1",
            "background_tasks": [
                {"id": "b1", "status": "running", "command": "vite --port 5173"}
            ],
        },
        tmp_path,
    )
    assert only_slot(tmp_path).svc_count == 1


def test_子agent结束时也更新后台计数(tmp_path):
    handle({"hook_event_name": "SessionStart", "session_id": "s1"}, tmp_path)
    handle(
        {
            "hook_event_name": "SubagentStop",
            "session_id": "s1",
            "agent_id": "a1",
            "background_tasks": [{"id": "b1", "status": "running"}],
        },
        tmp_path,
    )
    assert only_slot(tmp_path).bg_count == 1


def test_sdk会话不写任何文件(tmp_path):
    handle(
        {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": "E:\p"},
        tmp_path,
        env={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"},
    )
    assert list(tmp_path.iterdir()) == []


def test_交互式入口照常落盘(tmp_path):
    handle(
        {"hook_event_name": "UserPromptSubmit", "session_id": "s1"},
        tmp_path,
        env={"CLAUDE_CODE_ENTRYPOINT": "cli"},
    )
    assert only_slot(tmp_path).state == SESSION_BUSY


def test_没有入口变量时照常落盘(tmp_path):
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path, env={})
    assert only_slot(tmp_path).state == SESSION_BUSY


def test_槽位记录claude_pid(tmp_path):
    handle(
        {"hook_event_name": "UserPromptSubmit", "session_id": "s1"},
        tmp_path,
        env={"CLAUDE_PID": "4321"},
    )
    assert only_slot(tmp_path).claude_pid == 4321


def test_通知和子agent结束也带claude_pid(tmp_path):
    env = {"CLAUDE_PID": "4321"}
    handle(
        {"hook_event_name": "Notification", "session_id": "s1", "notification_type": "agent_needs_input"},
        tmp_path,
        env=env,
    )
    assert only_slot(tmp_path).claude_pid == 4321
    handle(
        {"hook_event_name": "SubagentStop", "session_id": "s2", "agent_id": "a", "background_tasks": []},
        tmp_path,
        env=env,
    )
    pids = {s.session_id: s.claude_pid for s in store.read_slots(tmp_path, now=time.time())}
    assert pids == {"s1": 4321, "s2": 4321}


@pytest.mark.parametrize("raw", ["", "abc", "12x", "-5", "1.5", "²"])
def test_claude_pid不是纯数字就不写(tmp_path, raw):
    handle(
        {"hook_event_name": "UserPromptSubmit", "session_id": "s1"},
        tmp_path,
        env={"CLAUDE_PID": raw},
    )
    assert only_slot(tmp_path).claude_pid == 0


def test_缺claude_pid时不覆盖已记录的值(tmp_path):
    handle({"hook_event_name": "SessionStart", "session_id": "s1"}, tmp_path, env={"CLAUDE_PID": "7"})
    handle({"hook_event_name": "Stop", "session_id": "s1"}, tmp_path, env={})
    assert only_slot(tmp_path).claude_pid == 7


def test_未知事件被忽略(tmp_path):
    handle({"hook_event_name": "PreCompact", "session_id": "s1"}, tmp_path)
    assert store.read_slots(tmp_path, now=time.time()) == []


def test_缺少session_id时不落盘(tmp_path):
    handle({"hook_event_name": "UserPromptSubmit"}, tmp_path)
    assert store.read_slots(tmp_path, now=time.time()) == []


def _run_hook_with_utf8(payload: dict, root: Path):
    """按 Claude Code 的真实方式喂 payload：UTF-8 字节流，不经 locale 编码。"""
    env = {**os.environ, "TASKLIGHT_ROOT": str(root)}
    return subprocess.run(
        [sys.executable, "-S", str(HOOK)],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        timeout=30,
        env=env,
    )


def test_中文payload不会让hook崩掉(tmp_path):
    """Windows 上 sys.stdin.read() 按 cp936 解码 UTF-8 payload 会产生 surrogate，
    写文件时抛 UnicodeEncodeError。实测中这让所有含中文的事件静默丢失。"""
    result = _run_hook_with_utf8(
        {
            "hook_event_name": "SessionStart",
            "session_id": "zh-1",
            "cwd": "E:\\项目\\测试目录",
        },
        tmp_path,
    )
    assert result.returncode == 0
    slots = store.read_slots(tmp_path, now=time.time())
    assert len(slots) == 1
    assert slots[0].cwd == "E:\\项目\\测试目录"


def test_中文助手消息不影响状态落盘(tmp_path):
    result = _run_hook_with_utf8(
        {
            "hook_event_name": "Stop",
            "session_id": "zh-2",
            "last_assistant_message": "这是一段中文回复，含全角标点：、。！",
        },
        tmp_path,
    )
    assert result.returncode == 0
    slots = store.read_slots(tmp_path, now=time.time())
    assert len(slots) == 1
    assert slots[0].state == SESSION_IDLE


def test_中文后台任务描述不影响计数(tmp_path):
    """background_tasks 里的 description 是中文，实测过它会触发编码崩溃。"""
    result = _run_hook_with_utf8(
        {
            "hook_event_name": "Stop",
            "session_id": "zh-3",
            "background_tasks": [
                {"id": "b1", "status": "running", "description": "起一个 5 分钟后台任务用于验证"}
            ],
        },
        tmp_path,
    )
    assert result.returncode == 0
    slots = store.read_slots(tmp_path, now=time.time())
    assert len(slots) == 1
    assert slots[0].bg_count == 1


def test_畸形输入脚本仍以0退出():
    result = subprocess.run(
        [sys.executable, str(HOOK)], input="不是 json", capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0


def test_空输入脚本仍以0退出():
    result = subprocess.run(
        [sys.executable, str(HOOK)], input="", capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0


def test_合法输入脚本以0退出并静默():
    payload = json.dumps({"hook_event_name": "PreCompact", "session_id": "s1"})
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=payload, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0
    assert result.stdout == ""


@pytest.mark.parametrize("entry", ["sdk-cli", "sdk-ts", "sdk-py"])
def test_所有_sdk_入口都不写文件(tmp_path, entry):
    """Agent SDK（TS/Python）发起的会话同样没人盯着，不该在面板上闪红灯。"""
    handle(
        {"hook_event_name": "UserPromptSubmit", "session_id": "s1"},
        tmp_path,
        env={"CLAUDE_CODE_ENTRYPOINT": entry},
    )
    assert list(tmp_path.iterdir()) == []


def notify(tmp_path, kind):
    handle({"hook_event_name": "Notification", "session_id": "s1", "notification_type": kind},
           tmp_path, env={})


def agent_stop(tmp_path, agent_id, others=()):
    tasks = [{"id": agent_id, "type": "subagent", "status": "running"}]
    tasks += [{"id": o, "type": "subagent", "status": "running"} for o in others]
    handle({"hook_event_name": "SubagentStop", "session_id": "s1", "agent_id": agent_id,
            "background_tasks": tasks}, tmp_path, env={})


def test_后台agent授权后结束_主会话恢复进入等待前的状态(tmp_path):
    """主会话已空闲，后台 agent 申请授权：批准后主 transcript 没有新行，
    只能靠 SubagentStop 解除，否则红灯一直闪到下一次发消息。"""
    handle({"hook_event_name": "Stop", "session_id": "s1"}, tmp_path, env={})
    notify(tmp_path, "worker_permission_prompt")
    assert only_slot(tmp_path).state == SESSION_WAITING
    agent_stop(tmp_path, "a1")
    assert only_slot(tmp_path).state == SESSION_IDLE


def test_还有别的子agent在跑时不解除等待(tmp_path):
    """不知道是哪个 agent 在等授权：宁可晚灭，不能早灭。"""
    handle({"hook_event_name": "Stop", "session_id": "s1"}, tmp_path, env={})
    notify(tmp_path, "agent_needs_input")
    agent_stop(tmp_path, "a1", others=["a2"])
    assert only_slot(tmp_path).state == SESSION_WAITING
    agent_stop(tmp_path, "a2")
    assert only_slot(tmp_path).state == SESSION_IDLE


def test_主会话自己的授权等待不被子agent结束解除(tmp_path):
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path, env={})
    notify(tmp_path, "worker_permission_prompt")
    notify(tmp_path, "permission_prompt")
    agent_stop(tmp_path, "a1")
    assert only_slot(tmp_path).state == SESSION_WAITING


def test_连续两次子agent等待记住最初的状态(tmp_path):
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path, env={})
    notify(tmp_path, "worker_permission_prompt")
    notify(tmp_path, "agent_needs_input")
    agent_stop(tmp_path, "a1")
    assert only_slot(tmp_path).state == SESSION_BUSY


def test_状态事件清掉子agent等待记录(tmp_path):
    handle({"hook_event_name": "Stop", "session_id": "s1"}, tmp_path, env={})
    notify(tmp_path, "worker_permission_prompt")
    handle({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, tmp_path, env={})
    notify(tmp_path, "permission_prompt")
    agent_stop(tmp_path, "a1")
    assert only_slot(tmp_path).state == SESSION_WAITING
