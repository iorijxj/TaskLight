"""槽位目录读写。只用标准库 —— hook 进程要冷启动它。"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Callable

from .state import SESSION_IDLE, Slot

DEFAULT_ROOT = Path.home() / ".claude" / "tasklight"
STALE_SECONDS = 4 * 3600

_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")

REPLACE_RETRIES = 5
REPLACE_BACKOFF = 0.02


def _replace_retrying(tmp: Path, path: Path) -> None:
    """Windows 上目标被别的进程打开着读时，os.replace 抛 PermissionError（WinError 5）。

    面板每 400ms 读一遍全部槽位，hook 恰好在那几十微秒里落盘就会撞上，而 hook 的
    顶层 except 把异常吞掉 —— 那一次状态更新永久丢失，灯停在旧状态不动（实测
    sessions 目录里留下过三个内容完整的 .tmp，就是撞上的现场）。读句柄存在的时间
    极短，退避重试足以躲开；真的重试到底就删掉自己的 tmp，不留垃圾。
    """
    for attempt in range(REPLACE_RETRIES):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == REPLACE_RETRIES - 1:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(REPLACE_BACKOFF * (attempt + 1))


def _rmtree(path: Path) -> None:
    """按需引入 shutil：顶层 import 它要 20ms（连带 bz2/lzma），
    而只有清理路径用得到 rmtree，hook 每次调用都付这笔钱不值。"""
    import shutil

    shutil.rmtree(path, ignore_errors=True)


def sanitize_id(raw) -> str:
    cleaned = _UNSAFE.sub("_", str(raw))[:128]
    return cleaned or "unknown"


WINDOW_FILE = "window.json"


def save_window(root: Path, x: int, y: int, width: int) -> None:
    root.mkdir(parents=True, exist_ok=True)
    path = root / WINDOW_FILE
    tmp = path.with_name(f"{WINDOW_FILE}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"x": x, "y": y, "width": width}), encoding="utf-8")
    os.replace(tmp, path)


def load_window(root: Path, on_screen: Callable[[int, int], bool]) -> dict | None:
    """读回上次的位置与宽度。左上角不在任何显示器上（换了显示器、拔了副屏）或
    数据不合法时返回 None，由调用方用默认值。"""
    data = _load_json(root / WINDOW_FILE)
    if not data:
        return None
    try:
        x, y, width = int(data["x"]), int(data["y"]), int(data["width"])
    except (KeyError, TypeError, ValueError):
        return None
    if not on_screen(x, y):
        return None
    return {"x": x, "y": y, "width": width}


def _sessions_dir(root: Path) -> Path:
    return root / "sessions"


def _load_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    # 合法 JSON 但不是对象（如 `[1]`）：调用方都按 dict 用 .get，当损坏处理
    return data if isinstance(data, dict) else None


def write_slot(root: Path, session_id: str, **fields) -> None:
    sid = sanitize_id(session_id)
    path = _sessions_dir(root) / f"{sid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    merged = {**(_load_json(path) or {}), **fields}
    merged["session_id"] = sid
    merged["updated_at"] = time.time()
    tmp = path.with_name(f"{sid}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
    _replace_retrying(tmp, path)


def drop_session(root: Path, session_id: str) -> None:
    sid = sanitize_id(session_id)
    (_sessions_dir(root) / f"{sid}.json").unlink(missing_ok=True)


def clear_all(root: Path) -> None:
    _rmtree(_sessions_dir(root))


def read_slots(root: Path, now: float) -> list[Slot]:
    directory = _sessions_dir(root)
    if not directory.is_dir():
        return []
    slots = []
    for path in sorted(directory.glob("*.json")):
        data = _load_json(path)
        if not data:
            continue
        updated_at = float(data.get("updated_at") or 0.0)
        if now - updated_at > STALE_SECONDS:
            continue
        sid = data.get("session_id") or path.stem
        slots.append(
            Slot(
                session_id=sid,
                state=data.get("state") or SESSION_IDLE,
                cwd=data.get("cwd") or "",
                bg_count=int(data.get("bg_count") or 0),
                updated_at=updated_at,
                svc_count=int(data.get("svc_count") or 0),
                claude_pid=int(data.get("claude_pid") or 0),
                turn_at=float(data.get("turn_at") or 0.0),
            )
        )
    return slots


LEGACY_MARK_DIRS = ("agents", "tasks")


def remove_legacy_marks(root: Path) -> None:
    """旧版用「一个 ID 一个空文件」记子 Agent / Todo，现已改为只看 background_tasks，
    这些目录不再有人写，留着只会是垃圾。"""
    for kind in LEGACY_MARK_DIRS:
        _rmtree(root / kind)


def remove_stale_slots(root: Path, now: float) -> None:
    """read_slots 只是不读超过 STALE_SECONDS 的槽位，文件本身一直留着。
    低频调用即可。损坏的文件按 mtime 判断，免得它们永远清不掉。"""
    directory = _sessions_dir(root)
    if not directory.is_dir():
        return
    for path in directory.glob("*.json"):
        data = _load_json(path)
        try:
            stamp = float((data or {}).get("updated_at") or path.stat().st_mtime)
            if now - stamp > STALE_SECONDS:
                path.unlink(missing_ok=True)
        except (OSError, TypeError, ValueError):
            continue
