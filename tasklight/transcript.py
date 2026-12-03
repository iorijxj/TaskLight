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
import math
import os
import time
from pathlib import Path
from typing import Callable, NamedTuple

from .state import SESSION_BUSY, SESSION_IDLE, SESSION_WAITING, Slot
from .store import sanitize_id

PROJECTS_DIR = Path.home() / ".claude" / "projects"
# 只有这两类算「会话在推进」。attachment / file-history-delta / queue-operation
# 也带 timestamp，但它们是旁路记录，不代表 Claude 从权限提示上走下来了。
TURN_TYPES = frozenset({"user", "assistant"})
TAIL_BYTES = 65536
# 用户按 Esc / 拒绝授权后 Claude Code 写进 transcript 的那条 user 行，后面可能
# 跟 ` for tool use]` 之类的后缀，所以只比前缀。
INTERRUPT_PREFIX = "[Request interrupted by user"


# 标题行只认固定前缀：对 2 万条里的每一行都 json.loads 太贵，前缀匹配是字节比较
CUSTOM_TITLE_PREFIX = b'{"type":"custom-title"'
AI_TITLE_PREFIX = b'{"type":"ai-title"'
TITLE_RECHECK_SECONDS = 2.0
FULL_SCAN_GAP_SECONDS = 1.0


class Titles(NamedTuple):
    custom: str | None = None
    ai: str | None = None

    def best(self) -> str | None:
        return self.custom or self.ai

    def merged(self, newer: "Titles") -> "Titles":
        """尾部只覆盖一部分历史：新读到的字段赢，没读到的沿用旧值。"""
        return Titles(newer.custom or self.custom, newer.ai or self.ai)


class TurnInfo(NamedTuple):
    stamp: float
    interrupted: bool


class TranscriptWatcher:
    """session_id → transcript 路径。路径找到就缓存，判定结果按 mtime 缓存。"""

    def __init__(
        self, projects_dir: Path = PROJECTS_DIR, clock: Callable[[], float] = time.monotonic
    ):
        self._projects_dir = projects_dir
        self._clock = clock
        self._paths: dict[str, Path] = {}
        self._last_turn: dict[str, tuple[float, TurnInfo]] = {}
        # session_id → (上次检查时刻, 当时的 mtime, 已知标题)
        self._titles: dict[str, tuple[float, float | None, Titles]] = {}
        self._scanned: set[str] = set()
        self._scan_at = -math.inf

    def resumed(self, session_id: str, since: float) -> bool:
        return self._fresh_turn(session_id, since) is not None

    def interrupted(self, session_id: str, since: float) -> bool:
        """最后一条对话行是「被用户打断」且写于 since 之后。

        `Interrupt` hook 是主路径；这是兜底，覆盖 hook 没挂上、或事件没发的情况。
        """
        turn = self._fresh_turn(session_id, since)
        return turn is not None and turn.interrupted

    def title(self, session_id: str) -> str | None:
        """会话标题：custom-title（/rename）优先，其次 ai-title；都没有返回 None。

        每个 400ms tick 都会对所有会话调用，所以同一会话 TITLE_RECHECK_SECONDS
        内直接用缓存：忙碌会话的文件一直在长，不节流就是每 tick 读一遍尾部。
        """
        now = self._clock()
        cached = self._titles.get(session_id)
        if cached and now - cached[0] < TITLE_RECHECK_SECONDS:
            return cached[2].best()
        mtime, titles = (cached[1], cached[2]) if cached else (None, Titles())
        path = self._locate(session_id)
        stat_mtime = self._mtime(session_id, path)
        if path is not None and stat_mtime is not None:
            if stat_mtime != mtime:
                titles = titles.merged(_title_lines(self._tail_lines(path)))
            titles = self._maybe_scan_all(session_id, path, titles, now)
            mtime = stat_mtime
        self._titles[session_id] = (now, mtime, titles)
        return titles.best()

    def _mtime(self, session_id: str, path: Path | None) -> float | None:
        if path is None:
            return None
        try:
            return path.stat().st_mtime
        except OSError:
            self._paths.pop(session_id, None)
            return None

    def _maybe_scan_all(self, session_id: str, path: Path, titles: Titles, now: float) -> Titles:
        """/rename 可能只写一次 custom-title，之后 ai-title 照常重复，尾部就只剩
        ai-title —— 所以只要还没见过 custom-title，就对该文件全量扫一次。
        每会话只扫一次；全局每 FULL_SCAN_GAP_SECONDS 最多扫一个文件，免得重启时
        N 个大文件挤在同一个 tick 里把主线程卡住几秒。"""
        if titles.custom or session_id in self._scanned:
            return titles
        if now - self._scan_at < FULL_SCAN_GAP_SECONDS:
            return titles
        self._scanned.add(session_id)
        self._scan_at = now
        return titles.merged(self._scan_all(path))

    def _scan_all(self, path: Path) -> Titles:
        try:
            with path.open("rb") as handle:
                return _title_lines(handle)
        except OSError:
            return Titles()

    def _fresh_turn(self, session_id: str, since: float) -> TurnInfo | None:
        """最后一条对话行，仅当它写于 since 之后才返回。"""
        path = self._locate(session_id)
        if path is None:
            return None
        try:
            mtime = path.stat().st_mtime
        except OSError:
            # 文件没了（被清理工具删掉等）就丢掉缓存，下次重新找 ——
            # 否则这个会话的等待状态永远解不掉，退回本模块要修的那个 bug。
            self._paths.pop(session_id, None)
            return None
        # 文件根本没动就不必读内容：等待期间的绝大多数 tick 都走这条路径
        if mtime <= since:
            return None
        turn = self._turn_at(session_id, path, mtime)
        return turn if turn.stamp > since else None

    def _turn_at(self, session_id: str, path: Path, mtime: float) -> TurnInfo:
        cached = self._last_turn.get(session_id)
        if cached and cached[0] == mtime:
            return cached[1]
        turn = self._last_turn_info(path)
        self._last_turn[session_id] = (mtime, turn)
        return turn

    def _last_turn_info(self, path: Path) -> TurnInfo:
        """最后一条对话行的时间戳与是否为打断标记，读不出来就给 0（保守，维持原状态）。"""
        for line in reversed(self._tail_lines(path)):
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if not isinstance(row, dict) or row.get("type") not in TURN_TYPES:
                continue
            stamp = _parse_time(row.get("timestamp"))
            if stamp:
                return TurnInfo(stamp, _is_interrupt(row))
        return TurnInfo(0.0, False)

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


def _title_lines(lines) -> Titles:
    custom = ai = None
    for line in lines:
        if line.startswith(CUSTOM_TITLE_PREFIX):
            custom = _title_value(line, "customTitle") or custom
        elif line.startswith(AI_TITLE_PREFIX):
            ai = _title_value(line, "aiTitle") or ai
    return Titles(custom, ai)


def _title_value(line: bytes, key: str) -> str | None:
    try:
        value = json.loads(line).get(key)
    except (ValueError, AttributeError):
        return None
    return value.strip() or None if isinstance(value, str) else None


def _parse_time(raw) -> float:
    if not isinstance(raw, str):
        return 0.0
    try:
        return datetime.datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return 0.0


def _is_interrupt(row: dict) -> bool:
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        texts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        content = texts[0] if texts else None
    return isinstance(content, str) and content.startswith(INTERRUPT_PREFIX)


def clear_resumed_waiting(slots: list[Slot], watcher: TranscriptWatcher) -> list[Slot]:
    """把已授权继续的 waiting 槽位当作 busy。只改这一次的显示，不回写槽位文件 ——
    下一次权限提示仍要能重新亮红灯。"""
    return [
        dataclasses.replace(s, state=SESSION_BUSY)
        if s.state == SESSION_WAITING and watcher.resumed(s.session_id, s.updated_at)
        else s
        for s in slots
    ]


def clear_interrupted_busy(slots: list[Slot], watcher: TranscriptWatcher) -> list[Slot]:
    """把已被用户打断的 busy 槽位显示成 idle，与 clear_resumed_waiting 对称：
    只改显示不回写，下一条 UserPromptSubmit 照常把它置回 busy。"""
    return [
        dataclasses.replace(s, state=SESSION_IDLE)
        if s.state == SESSION_BUSY and watcher.interrupted(s.session_id, s.turn_at or s.updated_at)
        else s
        for s in slots
    ]
