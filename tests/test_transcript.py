import os

from tasklight.state import SESSION_BUSY, SESSION_IDLE, SESSION_WAITING, Slot
from tasklight.transcript import TranscriptWatcher, clear_resumed_waiting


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


def make_transcript(projects_dir, project, session_id, mtime):
    directory = projects_dir / project
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{session_id}.jsonl"
    path.write_text("{}\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def test_授权后继续写入则解除等待(tmp_path):
    make_transcript(tmp_path, "E--proj", "s1", mtime=1005.0)
    watcher = TranscriptWatcher(tmp_path)
    rows = clear_resumed_waiting([slot(updated_at=1000.0)], watcher)
    assert rows[0].state == SESSION_BUSY


def test_仍在等待时保持等待(tmp_path):
    make_transcript(tmp_path, "E--proj", "s1", mtime=999.0)
    watcher = TranscriptWatcher(tmp_path)
    rows = clear_resumed_waiting([slot(updated_at=1000.0)], watcher)
    assert rows[0].state == SESSION_WAITING


def test_找不到_transcript_时保持等待(tmp_path):
    watcher = TranscriptWatcher(tmp_path)
    rows = clear_resumed_waiting([slot(updated_at=1000.0)], watcher)
    assert rows[0].state == SESSION_WAITING


def test_非等待状态原样返回(tmp_path):
    make_transcript(tmp_path, "E--proj", "s1", mtime=1005.0)
    watcher = TranscriptWatcher(tmp_path)
    original = slot(state=SESSION_IDLE)
    assert clear_resumed_waiting([original], watcher) == [original]


def test_只影响已继续的那个会话(tmp_path):
    make_transcript(tmp_path, "E--a", "s1", mtime=1005.0)
    make_transcript(tmp_path, "E--b", "s2", mtime=999.0)
    watcher = TranscriptWatcher(tmp_path)
    rows = clear_resumed_waiting([slot("s1"), slot("s2")], watcher)
    assert [r.state for r in rows] == [SESSION_BUSY, SESSION_WAITING]


def test_路径缓存后目录变动不再重扫(tmp_path):
    path = make_transcript(tmp_path, "E--proj", "s1", mtime=1005.0)
    watcher = TranscriptWatcher(tmp_path)
    assert watcher.resumed("s1", since=1000.0) is True
    os.utime(path, (999.0, 999.0))
    assert watcher.resumed("s1", since=1000.0) is False


def test_缓存的文件被删后能重新找到(tmp_path):
    """transcript 被清理工具删掉、之后又重建时，不能一直用死掉的缓存路径。"""
    path = make_transcript(tmp_path, "E--old", "s1", mtime=1005.0)
    watcher = TranscriptWatcher(tmp_path)
    assert watcher.resumed("s1", since=1000.0) is True
    path.unlink()
    assert watcher.resumed("s1", since=1000.0) is False
    make_transcript(tmp_path, "E--new", "s1", mtime=1005.0)
    assert watcher.resumed("s1", since=1000.0) is True


def test_槽位里的越界_session_id_不越出_projects_目录(tmp_path):
    outside = tmp_path.parent / "outside.jsonl"
    outside.write_text("{}\n", encoding="utf-8")
    os.utime(outside, (9999.0, 9999.0))
    (tmp_path / "E--proj").mkdir(parents=True)
    watcher = TranscriptWatcher(tmp_path)
    assert watcher.resumed("../../outside", since=1000.0) is False


def test_transcript_目录不存在不抛异常(tmp_path):
    watcher = TranscriptWatcher(tmp_path / "missing")
    assert watcher.resumed("s1", since=0.0) is False
