import json
import os

from tasklight.state import SESSION_BUSY, SESSION_IDLE, SESSION_WAITING, Slot
from tasklight.transcript import TAIL_BYTES, TranscriptWatcher, clear_resumed_waiting


def slot(session_id="s1", state=SESSION_WAITING, updated_at=1000.0):
    return Slot(
        session_id=session_id,
        state=state,
        cwd="E:\\proj",
        bg_count=0,
        updated_at=updated_at,
        pending_agents=0,
        pending_tasks=0,
    )


def iso(ts):
    import datetime

    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).isoformat()


def turn(ts, role="user"):
    """一条实质对话行：授权通过后 Claude 立刻写的就是这个。"""
    return {"type": role, "timestamp": iso(ts), "message": {"content": []}}


def meta(kind="ai-title"):
    """会话元数据行，不带 timestamp —— 等授权期间照样会写，不代表会话在动。"""
    return {"type": kind, "value": "x"}


def make_transcript(projects_dir, project, session_id, mtime, lines=()):
    directory = projects_dir / project
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{session_id}.jsonl"
    path.write_text(
        "".join(json.dumps(l) + "\n" for l in lines) or "{}\n", encoding="utf-8"
    )
    os.utime(path, (mtime, mtime))
    return path


# ---------- 判定 ----------


def test_授权后写入对话行则解除等待(tmp_path):
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, [turn(999.0), turn(1005.0)])
    rows = clear_resumed_waiting([slot(updated_at=1000.0)], TranscriptWatcher(tmp_path))
    assert rows[0].state == SESSION_BUSY


def test_仍在等待时保持等待(tmp_path):
    make_transcript(tmp_path, "E--proj", "s1", 999.0, [turn(999.0)])
    rows = clear_resumed_waiting([slot(updated_at=1000.0)], TranscriptWatcher(tmp_path))
    assert rows[0].state == SESSION_WAITING


def test_只写了元数据不算已继续(tmp_path):
    """last-prompt / ai-title / mode 这些等授权期间照写，会把 mtime 顶新。
    只看 mtime 的话红灯会提前熄灭 —— 而人恰恰是在离开时才等授权的。"""
    make_transcript(
        tmp_path, "E--proj", "s1", 1005.0, [turn(999.0), meta("ai-title"), meta("mode")]
    )
    rows = clear_resumed_waiting([slot(updated_at=1000.0)], TranscriptWatcher(tmp_path))
    assert rows[0].state == SESSION_WAITING


def test_排队输入不算已继续(tmp_path):
    """你在等授权时先把下一句话打进去了：queue-operation 带 timestamp 且更新
    mtime，但 Claude 还卡在权限提示上，红灯必须继续闪。"""
    lines = [turn(999.0), {"type": "queue-operation", "timestamp": iso(1005.0)}]
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, lines)
    rows = clear_resumed_waiting([slot(updated_at=1000.0)], TranscriptWatcher(tmp_path))
    assert rows[0].state == SESSION_WAITING


def test_附件与文件快照不算已继续(tmp_path):
    lines = [
        turn(999.0),
        {"type": "attachment", "timestamp": iso(1005.0)},
        {"type": "file-history-delta", "timestamp": iso(1006.0)},
    ]
    make_transcript(tmp_path, "E--proj", "s1", 1006.0, lines)
    rows = clear_resumed_waiting([slot(updated_at=1000.0)], TranscriptWatcher(tmp_path))
    assert rows[0].state == SESSION_WAITING


def test_助手行同样算已继续(tmp_path):
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, [turn(1005.0, role="assistant")])
    rows = clear_resumed_waiting([slot(updated_at=1000.0)], TranscriptWatcher(tmp_path))
    assert rows[0].state == SESSION_BUSY


def test_找不到_transcript_时保持等待(tmp_path):
    rows = clear_resumed_waiting([slot(updated_at=1000.0)], TranscriptWatcher(tmp_path))
    assert rows[0].state == SESSION_WAITING


def test_非等待状态原样返回(tmp_path):
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, [turn(1005.0)])
    original = slot(state=SESSION_IDLE)
    assert clear_resumed_waiting([original], TranscriptWatcher(tmp_path)) == [original]


def test_只影响已继续的那个会话(tmp_path):
    make_transcript(tmp_path, "E--a", "s1", 1005.0, [turn(1005.0)])
    make_transcript(tmp_path, "E--b", "s2", 999.0, [turn(999.0)])
    rows = clear_resumed_waiting([slot("s1"), slot("s2")], TranscriptWatcher(tmp_path))
    assert [r.state for r in rows] == [SESSION_BUSY, SESSION_WAITING]


# ---------- 读取与容错 ----------


def test_文件没动时不读内容(tmp_path, monkeypatch):
    """绝大多数 tick 都是这条路径：只 stat，不碰文件内容。"""
    path = make_transcript(tmp_path, "E--proj", "s1", 999.0, [turn(999.0)])
    watcher = TranscriptWatcher(tmp_path)

    def boom(*_a, **_k):
        raise AssertionError("mtime 没超过 since 时不该读文件")

    monkeypatch.setattr(type(path), "open", boom)
    assert watcher.resumed("s1", since=1000.0) is False


def test_同一_mtime_不重复读文件(tmp_path):
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, [turn(1005.0)])
    watcher = TranscriptWatcher(tmp_path)
    assert watcher.resumed("s1", since=1000.0) is True
    reads = []
    original = TranscriptWatcher._last_turn_at
    watcher._last_turn_at = lambda *a: (reads.append(1), original(watcher, *a))[1]
    assert watcher.resumed("s1", since=1000.0) is True
    assert reads == []


def test_超长尾部只读末尾且不被截断行噎住(tmp_path):
    fat = {"type": "user", "timestamp": iso(999.0), "pad": "x" * TAIL_BYTES}
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, [fat, turn(1005.0)])
    watcher = TranscriptWatcher(tmp_path)
    assert watcher.resumed("s1", since=1000.0) is True


def test_尾部全是坏行时保持等待(tmp_path):
    path = make_transcript(tmp_path, "E--proj", "s1", 1005.0, [turn(999.0)])
    path.write_text("{坏的\n还是坏的\n", encoding="utf-8")
    os.utime(path, (1005.0, 1005.0))
    assert TranscriptWatcher(tmp_path).resumed("s1", since=1000.0) is False


def test_缺时间戳的对话行被跳过(tmp_path):
    lines = [turn(1005.0), {"type": "user", "message": {"content": []}}]
    make_transcript(tmp_path, "E--proj", "s1", 1006.0, lines)
    assert TranscriptWatcher(tmp_path).resumed("s1", since=1000.0) is True


# ---------- 路径定位 ----------


def test_缓存的文件被删后能重新找到(tmp_path):
    path = make_transcript(tmp_path, "E--old", "s1", 1005.0, [turn(1005.0)])
    watcher = TranscriptWatcher(tmp_path)
    assert watcher.resumed("s1", since=1000.0) is True
    path.unlink()
    assert watcher.resumed("s1", since=1000.0) is False
    make_transcript(tmp_path, "E--new", "s1", 1005.0, [turn(1005.0)])
    assert watcher.resumed("s1", since=1000.0) is True


def test_槽位里的越界_session_id_不越出_projects_目录(tmp_path):
    outside = tmp_path.parent / "outside.jsonl"
    outside.write_text("{}\n", encoding="utf-8")
    os.utime(outside, (9999.0, 9999.0))
    (tmp_path / "E--proj").mkdir(parents=True)
    watcher = TranscriptWatcher(tmp_path)
    assert watcher.resumed("../../outside", since=1000.0) is False


def test_transcript_目录不存在不抛异常(tmp_path):
    assert TranscriptWatcher(tmp_path / "missing").resumed("s1", since=0.0) is False
