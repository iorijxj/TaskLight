"""等待状态的解除判定。

`Notification(permission_prompt)` 把会话置为 waiting，但授权通过后 Claude Code
不再发任何状态事件（下一个只有本轮结束的 `Stop`），槽位会一直停在 waiting ——
红灯闪到你提交下一条消息为止。补这个缺口的正路是挂 `PostToolUse`，但那是每次
工具调用都要冷启动一个 Python 进程的中频 hook，设计上刻意否决过。

这里改从面板侧读会话 transcript：等待期间文件不动，你一授权 Claude 立刻写入
tool_result，mtime 就变。判据是文件写没写，不是等了多久 —— 真没授权时红灯照常闪。
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

from .state import SESSION_BUSY, SESSION_WAITING, Slot
from .store import sanitize_id

PROJECTS_DIR = Path.home() / ".claude" / "projects"


class TranscriptWatcher:
    """session_id → transcript 路径。路径一旦找到就缓存，之后每次只 stat 一下。"""

    def __init__(self, projects_dir: Path = PROJECTS_DIR):
        self._projects_dir = projects_dir
        self._paths: dict[str, Path] = {}

    def resumed(self, session_id: str, since: float) -> bool:
        path = self._locate(session_id)
        if path is None:
            return False
        try:
            return path.stat().st_mtime > since
        except OSError:
            # 文件没了（被清理工具删掉等）就丢掉缓存，下次重新找 ——
            # 否则这个会话的等待状态永远解不掉，退回本模块要修的那个 bug。
            self._paths.pop(session_id, None)
            return False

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


def clear_resumed_waiting(slots: list[Slot], watcher: TranscriptWatcher) -> list[Slot]:
    """把已授权继续的 waiting 槽位当作 busy。只改这一次的显示，不回写槽位文件 ——
    下一次权限提示仍要能重新亮红灯。"""
    return [
        dataclasses.replace(s, state=SESSION_BUSY)
        if s.state == SESSION_WAITING and watcher.resumed(s.session_id, s.updated_at)
        else s
        for s in slots
    ]
