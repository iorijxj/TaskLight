"""等待状态的解除判定。

`Notification(permission_prompt)` 把会话置为 waiting，但授权通过后 Claude Code
不再发任何状态事件（下一个只有本轮结束的 `Stop`），槽位会一直停在 waiting ——
红灯闪到你提交下一条消息为止。补这个缺口的正路是挂 `PostToolUse`，但那是每次
工具调用都要冷启动一个 Python 进程的中频 hook，设计上刻意否决过。

这里改从面板侧读会话 transcript：授权通过后 Claude 立刻写下一条对话行。
判据是「最后一条对话行写于何时」，不是文件的 mtime —— 实测 12.6% 的等待窗口
里夹着 `ai-title` / `mode` / `queue-operation` 这类非对话写入（你在等待时先把
下一句打进去就会产生），只看 mtime 会让红灯提前熄灭。而人恰恰是在离开时才等
授权的，这个失效方向最不能接受。
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import os
from pathlib import Path

from .state import SESSION_BUSY, SESSION_WAITING, Slot
from .store import sanitize_id

PROJECTS_DIR = Path.home() / ".claude" / "projects"
# 只有这两类算「会话在推进」。attachment / file-history-delta / queue-operation
# 也带 timestamp，但它们是旁路记录，不代表 Claude 从权限提示上走下来了。
TURN_TYPES = frozenset({"user", "assistant"})
TAIL_BYTES = 65536


class TranscriptWatcher:
    """session_id → transcript 路径。路径找到就缓存，判定结果按 mtime 缓存。"""

    def __init__(self, projects_dir: Path = PROJECTS_DIR):
        self._projects_dir = projects_dir
        self._paths: dict[str, Path] = {}
        self._last_turn: dict[str, tuple[float, float]] = {}

    def resumed(self, session_id: str, since: float) -> bool:
        path = self._locate(session_id)
        if path is None:
            return False
        try:
            mtime = path.stat().st_mtime
        except OSError:
            # 文件没了（被清理工具删掉等）就丢掉缓存，下次重新找 ——
            # 否则这个会话的等待状态永远解不掉，退回本模块要修的那个 bug。
            self._paths.pop(session_id, None)
            return False
        # 文件根本没动就不必读内容：等待期间的绝大多数 tick 都走这条路径
        if mtime <= since:
            return False
        return self._turn_at(session_id, path, mtime) > since

    def _turn_at(self, session_id: str, path: Path, mtime: float) -> float:
        cached = self._last_turn.get(session_id)
        if cached and cached[0] == mtime:
            return cached[1]
        stamp = self._last_turn_at(path)
        self._last_turn[session_id] = (mtime, stamp)
        return stamp

    def _last_turn_at(self, path: Path) -> float:
        """最后一条对话行的时间戳，读不出来就给 0（保守，维持等待）。"""
        for line in reversed(self._tail_lines(path)):
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if not isinstance(row, dict) or row.get("type") not in TURN_TYPES:
                continue
            stamp = _parse_time(row.get("timestamp"))
            if stamp:
                return stamp
        return 0.0

    def _tail_lines(self, path: Path) -> list[bytes]:
        try:
            with path.open("rb") as handle:
                size = handle.seek(0, os.SEEK_END)
                handle.seek(max(0, size - TAIL_BYTES))
                chunk = handle.read()
        except OSError:
            return []
        lines = chunk.split(b"\n")
        # 从中间切进去的话首行是残缺的，丢掉；单条工具结果可能比 TAIL_BYTES 还长，
        # 那就一行都拿不到，_last_turn_at 会返回 0，维持等待。
        return lines[1:] if size > TAIL_BYTES else lines

    def _locate(self, session_id: str) -> Path | None:
        """按 session_id 扫目录，而不是从 cwd 推项目目录名。

        目录名是 cwd 把非字母数字换成 `-` 得来的，实测同一项目会因盘符大小写
        产生两个目录（`E--Github-X` 与 `e--Github-X`）；session_id 是 UUID，
        全局唯一，直接找文件不受编码规则影响。
        """
        cached = self._paths.get(session_id)
        if cached is not None:
            return cached
        # 槽位文件是用户可手改的，session_id 直接拼进路径会被 `..` 带出 projects
        # 目录；store 在拿它拼路径前也一律先洗，这里保持一致。
        safe_id = sanitize_id(session_id)
        try:
            projects = list(self._projects_dir.iterdir())
        except OSError:
            return None
        for project in projects:
            candidate = project / f"{safe_id}.jsonl"
            if candidate.is_file():
                self._paths[session_id] = candidate
                return candidate
        return None


def _parse_time(raw) -> float:
    if not isinstance(raw, str):
        return 0.0
    try:
        return datetime.datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return 0.0


def clear_resumed_waiting(slots: list[Slot], watcher: TranscriptWatcher) -> list[Slot]:
    """把已授权继续的 waiting 槽位当作 busy。只改这一次的显示，不回写槽位文件 ——
    下一次权限提示仍要能重新亮红灯。"""
    return [
        dataclasses.replace(s, state=SESSION_BUSY)
        if s.state == SESSION_WAITING and watcher.resumed(s.session_id, s.updated_at)
        else s
        for s in slots
    ]
