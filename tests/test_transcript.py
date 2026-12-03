import dataclasses
import json
import os

from tasklight.state import SESSION_BUSY, SESSION_IDLE, SESSION_WAITING, Slot
from tasklight.transcript import (
    TAIL_BYTES,
    TranscriptWatcher,
    clear_interrupted_busy,
    clear_resumed_waiting,
)


def slot(session_id="s1", state=SESSION_WAITING, updated_at=1000.0):
    return Slot(
        session_id=session_id,
        state=state,
        cwd="E:\\proj",
        bg_count=0,
        updated_at=updated_at,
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
        "".join(json.dumps(l, separators=(",", ":")) + "\n" for l in lines) or "{}\n", encoding="utf-8"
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
    original = TranscriptWatcher._last_turn_info
    watcher._last_turn_info = lambda *a: (reads.append(1), original(watcher, *a))[1]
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


# ---------- 打断兜底 ----------


def interrupt_row(ts, content, role="user"):
    return {"type": role, "timestamp": iso(ts), "message": {"content": content}}


def test_末行是打断标记则busy显示为idle(tmp_path):
    row = interrupt_row(1005.0, "[Request interrupted by user]")
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, [turn(999.0), row])
    rows = clear_interrupted_busy(
        [slot(state=SESSION_BUSY, updated_at=1000.0)], TranscriptWatcher(tmp_path)
    )
    assert rows[0].state == SESSION_IDLE


def test_打断标记为列表形式也能识别(tmp_path):
    content = [{"type": "text", "text": "[Request interrupted by user for tool use]"}]
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, [interrupt_row(1005.0, content)])
    rows = clear_interrupted_busy(
        [slot(state=SESSION_BUSY, updated_at=1000.0)], TranscriptWatcher(tmp_path)
    )
    assert rows[0].state == SESSION_IDLE


def test_打断之后又有新对话行则仍为busy(tmp_path):
    lines = [interrupt_row(1003.0, "[Request interrupted by user]"), turn(1005.0, "assistant")]
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, lines)
    rows = clear_interrupted_busy(
        [slot(state=SESSION_BUSY, updated_at=1000.0)], TranscriptWatcher(tmp_path)
    )
    assert rows[0].state == SESSION_BUSY


def test_打断后槽位被刷新时仍以turn_at为界判为idle(tmp_path):
    """打断行写入后又有一次 SubagentStop 计数写入，updated_at 被刷到 200，
    只看 updated_at 就判不出打断了。"""
    make_transcript(
        tmp_path, "E--proj", "s1", 150.0, [interrupt_row(150.0, "[Request interrupted by user]")]
    )
    busy = dataclasses.replace(slot(state=SESSION_BUSY, updated_at=200.0), turn_at=100.0)
    rows = clear_interrupted_busy([busy], TranscriptWatcher(tmp_path))
    assert rows[0].state == SESSION_IDLE


def test_打断早于槽位更新时间则不算(tmp_path):
    """槽位在打断之后又被 UserPromptSubmit 置回 busy，旧的打断标记不能再生效。"""
    row = interrupt_row(990.0, "[Request interrupted by user]")
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, [row])
    rows = clear_interrupted_busy(
        [slot(state=SESSION_BUSY, updated_at=1000.0)], TranscriptWatcher(tmp_path)
    )
    assert rows[0].state == SESSION_BUSY


def test_普通文本不算打断(tmp_path):
    make_transcript(
        tmp_path, "E--proj", "s1", 1005.0, [interrupt_row(1005.0, "请继续")]
    )
    rows = clear_interrupted_busy(
        [slot(state=SESSION_BUSY, updated_at=1000.0)], TranscriptWatcher(tmp_path)
    )
    assert rows[0].state == SESSION_BUSY


def test_非busy槽位不受打断兜底影响(tmp_path):
    row = interrupt_row(1005.0, "[Request interrupted by user]")
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, [row])
    original = slot(state=SESSION_WAITING)
    assert clear_interrupted_busy([original], TranscriptWatcher(tmp_path)) == [original]


def test_打断判定与等待解除共用一次读取(tmp_path, monkeypatch):
    row = interrupt_row(1005.0, "[Request interrupted by user]")
    make_transcript(tmp_path, "E--proj", "s1", 1005.0, [row])
    watcher = TranscriptWatcher(tmp_path)
    assert watcher.resumed("s1", 1000.0) is True
    calls = []
    monkeypatch.setattr(watcher, "_tail_lines", lambda p: calls.append(p) or [])
    assert watcher.interrupted("s1", 1000.0) is True
    assert calls == []


# ---------- 会话标题 ----------


class Ticker:
    """每读一次前进 10 秒：越过标题重读节流和全量扫描限速。"""

    def __init__(self, start=0.0, step=10.0):
        self.now, self.step = start, step

    def __call__(self):
        self.now += self.step
        return self.now


def title_line(kind, text):
    key = "customTitle" if kind == "custom-title" else "aiTitle"
    return {"type": kind, key: text, "sessionId": "s1"}


def test_自定义标题优先于自动标题(tmp_path):
    make_transcript(
        tmp_path, "E--proj", "s1", 1000.0,
        [title_line("ai-title", "自动"), title_line("custom-title", "手改"), turn(999.0)],
    )
    assert TranscriptWatcher(tmp_path).title("s1") == "手改"


def test_只有自动标题时取最后一条(tmp_path):
    make_transcript(
        tmp_path, "E--proj", "s1", 1000.0,
        [title_line("ai-title", "旧"), turn(999.0), title_line("ai-title", "新")],
    )
    assert TranscriptWatcher(tmp_path).title("s1") == "新"


def test_没有标题或文件不存在返回_None(tmp_path):
    make_transcript(tmp_path, "E--proj", "s1", 1000.0, [turn(999.0)])
    watcher = TranscriptWatcher(tmp_path)
    assert watcher.title("s1") is None
    assert watcher.title("nope") is None


def test_尾部没有标题时退回全量扫描且只扫一次(tmp_path):
    filler = {"type": "user", "timestamp": iso(999.0), "message": {"content": "x" * 2000}}
    lines = [title_line("ai-title", "开头的标题")] + [filler] * (TAIL_BYTES // 1000)
    path = make_transcript(tmp_path, "E--proj", "s1", 1000.0, lines)
    assert path.stat().st_size > TAIL_BYTES
    watcher = TranscriptWatcher(tmp_path, clock=Ticker())
    scans = []
    original = watcher._scan_all
    watcher._scan_all = lambda p: scans.append(p) or original(p)
    assert watcher.title("s1") == "开头的标题"
    # 文件增长（mtime 变）后尾部仍无标题：沿用缓存，不再全量扫
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(filler, separators=(",", ":")) + "\n")
    os.utime(path, (2000.0, 2000.0))
    assert watcher.title("s1") == "开头的标题"
    assert len(scans) == 1


def test_文件增长后读到尾部的新标题(tmp_path):
    path = make_transcript(tmp_path, "E--proj", "s1", 1000.0, [title_line("ai-title", "旧")])
    watcher = TranscriptWatcher(tmp_path, clock=Ticker())
    assert watcher.title("s1") == "旧"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(title_line("ai-title", "新"), separators=(",", ":")) + "\n")
    os.utime(path, (2000.0, 2000.0))
    assert watcher.title("s1") == "新"


def test_标题行内容损坏时忽略(tmp_path):
    directory = tmp_path / "E--proj"
    directory.mkdir()
    (directory / "s1.jsonl").write_text(
        '{"type":"ai-title","aiTitle":\n' + json.dumps(title_line("ai-title", "好"), separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    assert TranscriptWatcher(tmp_path).title("s1") == "好"


def big_transcript(tmp_path, sid, head, tail):
    filler = {"type": "user", "timestamp": iso(999.0), "message": {"content": "x" * 2000}}
    lines = head + [filler] * (TAIL_BYTES // 1000) + tail
    return make_transcript(tmp_path, "E--proj", sid, 1000.0, lines)


def test_尾部只有自动标题时仍全量扫一次找出_rename_名(tmp_path):
    # /rename 只写一次 custom-title 而 ai-title 周期性重复时，尾部只剩 ai-title
    big_transcript(
        tmp_path, "s1", [title_line("custom-title", "手改")], [title_line("ai-title", "自动")]
    )
    assert TranscriptWatcher(tmp_path, clock=Ticker()).title("s1") == "手改"


def test_同一会话节流期内不重读文件(tmp_path):
    path = make_transcript(tmp_path, "E--proj", "s1", 1000.0, [title_line("ai-title", "旧")])
    clock = Ticker(step=0.0)
    watcher = TranscriptWatcher(tmp_path, clock=clock)
    assert watcher.title("s1") == "旧"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(title_line("ai-title", "新"), separators=(",", ":")) + "\n")
    os.utime(path, (2000.0, 2000.0))
    assert watcher.title("s1") == "旧"
    clock.now += 5
    assert watcher.title("s1") == "新"


def test_全量扫描限速_同一时刻只扫一个文件(tmp_path):
    for sid in ("s1", "s2"):
        big_transcript(tmp_path, sid, [title_line("custom-title", f"名{sid}")], [])
    clock = Ticker(start=100.0, step=0.0)
    watcher = TranscriptWatcher(tmp_path, clock=clock)
    assert watcher.title("s1") == "名s1"
    assert watcher.title("s2") is None  # 本秒的扫描额度已用掉，下次再扫
    clock.now += 5
    assert watcher.title("s2") == "名s2"
