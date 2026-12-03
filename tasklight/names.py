"""会话自定义名：`~/.claude/tasklight/names.json`，格式 `{session_id: {"name", "seen"}}`。

Windows Terminal / VS Code 标签页里手改的名字 Claude Code 不记录，读不到，
所以名字只能由 TaskLight 自己存。`seen` 用来清理已经不存在的会话，免得文件无限增长。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

NAMES_FILE = "names.json"
MAX_NAME_LEN = 60
PRUNE_AFTER_SECONDS = 30 * 24 * 3600
# 会话一直开着时每 400ms 都会 touch，seen 只在落后超过这个间隔时才刷新落盘
TOUCH_INTERVAL = 24 * 3600


def clean_name(raw: str) -> str:
    return raw.strip()[:MAX_NAME_LEN]


class NameStore:
    def __init__(self, root: Path):
        self._path = root / NAMES_FILE
        self._entries: dict[str, dict] = self._load()

    def _load(self) -> dict[str, dict]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}  # 损坏或不存在都按空处理：自定义名丢了顶多回退成自动名
        if not isinstance(raw, dict):
            return {}
        return {
            sid: {"name": e["name"], "seen": _seen(e.get("seen"))}
            for sid, e in raw.items()
            if isinstance(e, dict) and isinstance(e.get("name"), str) and e["name"]
        }

    def _commit(self, entries: dict[str, dict]) -> None:
        """先落盘成功再换内存：写盘失败时不能让界面显示一个重启就丢的名字。"""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(f"{NAMES_FILE}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)
        self._entries = entries

    def all(self) -> dict[str, str]:
        return {sid: e["name"] for sid, e in self._entries.items()}

    def get(self, session_id: str) -> str:
        entry = self._entries.get(session_id)
        return entry["name"] if entry else ""

    def set(self, session_id: str, name: str, now: float) -> None:
        """清空（去空白后为空）即删除，回到自动名。"""
        cleaned = clean_name(name)
        entries = {k: v for k, v in self._entries.items() if k != session_id}
        if cleaned:
            entries[session_id] = {"name": cleaned, "seen": now}
        self._commit(entries)

    def touch(self, session_ids, now: float) -> None:
        """刷新仍在运行的会话的 seen；只有真的变了才落盘。"""
        entries = dict(self._entries)
        changed = False
        for sid in session_ids:
            entry = entries.get(sid)
            if entry and now - entry["seen"] >= TOUCH_INTERVAL:
                entries[sid] = {"name": entry["name"], "seen": now}
                changed = True
        if changed:
            self._commit(entries)

    def prune(self, now: float) -> None:
        kept = {
            k: v for k, v in self._entries.items()
            if now - v["seen"] < PRUNE_AFTER_SECONDS
        }
        if len(kept) != len(self._entries):
            self._commit(kept)


def _seen(value) -> float:
    """手改坏的 seen 按「刚见过」处理：当成 0 会在下一次 prune 里把名字删掉。"""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return time.time()
