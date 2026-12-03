import json
import time

from tasklight import store
from tasklight.state import SESSION_BUSY, SESSION_IDLE


def test_清洗非法字符():
    assert store.sanitize_id("a/../b c") == "a____b_c"


def test_清洗空值给出兜底名():
    assert store.sanitize_id("") == "unknown"


def test_写槽位后能读回(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY, cwd="E:\\p")
    slots = store.read_slots(tmp_path, now=time.time())
    assert len(slots) == 1
    assert slots[0].session_id == "sess-1"
    assert slots[0].state == SESSION_BUSY
    assert slots[0].cwd == "E:\\p"


def test_二次写入合并而非覆盖(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY, cwd="E:\\p")
    store.write_slot(tmp_path, "sess-1", bg_count=2)
    slot = store.read_slots(tmp_path, now=time.time())[0]
    assert slot.cwd == "E:\\p"
    assert slot.state == SESSION_BUSY
    assert slot.bg_count == 2


def test_缺bg_count字段时按零读(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY)
    assert store.read_slots(tmp_path, now=time.time())[0].bg_count == 0


def test_缺svc_count字段时按零读(tmp_path):
    """老版本写下的槽位不含这个字段，读到时不能崩也不能凭空亮灯。"""
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY)
    assert store.read_slots(tmp_path, now=time.time())[0].svc_count == 0


def test_服务计数往返读写(tmp_path):
    store.write_slot(tmp_path, "sess-1", svc_count=2)
    assert store.read_slots(tmp_path, now=time.time())[0].svc_count == 2


def test_claude_pid往返读写且缺省为零(tmp_path):
    store.write_slot(tmp_path, "a", state=SESSION_BUSY, claude_pid=1234)
    store.write_slot(tmp_path, "b", state=SESSION_BUSY)
    pids = {s.session_id: s.claude_pid for s in store.read_slots(tmp_path, now=time.time())}
    assert pids == {"a": 1234, "b": 0}


def test_删除超时槽位文件而保留新鲜的(tmp_path):
    store.write_slot(tmp_path, "old", state=SESSION_BUSY)
    future = time.time() + store.STALE_SECONDS + 1
    store.write_slot(tmp_path, "new", state=SESSION_BUSY)
    # 把 new 的 updated_at 改到「未来之前」：直接以 future 为 now，old 过期而 new 刚写
    import json as _json
    path = tmp_path / "sessions" / "new.json"
    data = _json.loads(path.read_text(encoding="utf-8"))
    data["updated_at"] = future - 10
    path.write_text(_json.dumps(data), encoding="utf-8")
    store.remove_stale_slots(tmp_path, now=future)
    assert sorted(p.stem for p in (tmp_path / "sessions").glob("*.json")) == ["new"]


def test_没有槽位目录时清理陈旧槽位不报错(tmp_path):
    store.remove_stale_slots(tmp_path, now=time.time())


def test_陈旧槽位被丢弃(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY)
    future = time.time() + store.STALE_SECONDS + 1
    assert store.read_slots(tmp_path, now=future) == []


def test_删除会话只删槽位文件(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_IDLE)
    store.drop_session(tmp_path, "sess-1")
    assert store.read_slots(tmp_path, now=time.time()) == []


def test_清理遗留的标记目录(tmp_path):
    for kind in ("agents", "tasks"):
        (tmp_path / kind / "sess-1").mkdir(parents=True)
        (tmp_path / kind / "sess-1" / "x").touch()
    store.write_slot(tmp_path, "sess-1", state=SESSION_IDLE)
    store.remove_legacy_marks(tmp_path)
    assert not (tmp_path / "agents").exists()
    assert not (tmp_path / "tasks").exists()
    assert (tmp_path / "sessions" / "sess-1.json").exists()


def test_没有遗留目录时清理不报错(tmp_path):
    store.remove_legacy_marks(tmp_path)


def test_损坏的槽位文件被跳过而不崩(tmp_path):
    store.write_slot(tmp_path, "good", state=SESSION_BUSY)
    (tmp_path / "sessions" / "broken.json").write_text("{ 不是 json", encoding="utf-8")
    slots = store.read_slots(tmp_path, now=time.time())
    assert [s.session_id for s in slots] == ["good"]


def test_槽位文件写的是合法json(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY)
    raw = (tmp_path / "sessions" / "sess-1.json").read_text(encoding="utf-8")
    assert json.loads(raw)["state"] == SESSION_BUSY


def SCREEN(x, y):
    """单块 2048x1152 的屏幕。"""
    return 0 <= x < 2048 and 0 <= y < 1152


def test_窗口几何往返(tmp_path):
    store.save_window(tmp_path, 100, 200, 420)
    assert store.load_window(tmp_path, SCREEN) == {"x": 100, "y": 200, "width": 420}


def test_没存过时返回None(tmp_path):
    assert store.load_window(tmp_path, SCREEN) is None


def test_损坏的窗口配置返回None(tmp_path):
    (tmp_path / store.WINDOW_FILE).write_text("{ 坏的", encoding="utf-8")
    assert store.load_window(tmp_path, SCREEN) is None


def test_缺字段的窗口配置返回None(tmp_path):
    (tmp_path / store.WINDOW_FILE).write_text('{"x": 1}', encoding="utf-8")
    assert store.load_window(tmp_path, SCREEN) is None


def test_屏幕外的位置被拒绝(tmp_path):
    """换了显示器或改了分辨率后，旧位置可能落在屏幕外，得回退默认。"""
    store.save_window(tmp_path, 5000, 200, 420)
    assert store.load_window(tmp_path, SCREEN) is None


def test_副屏上的位置被接受(tmp_path):
    """主屏 x 0–2048，副屏在右边：以前只按主屏宽度校验，副屏位置每次重启都被丢掉。"""
    store.save_window(tmp_path, 3267, 486, 340)
    on_either = lambda x, y: SCREEN(x, y) or (2048 <= x < 4096 and 0 <= y < 1152)
    assert store.load_window(tmp_path, on_either) == {"x": 3267, "y": 486, "width": 340}


def test_负坐标被拒绝(tmp_path):
    store.save_window(tmp_path, -50, 200, 420)
    assert store.load_window(tmp_path, SCREEN) is None


def test_窗口配置覆写而非追加(tmp_path):
    store.save_window(tmp_path, 100, 200, 420)
    store.save_window(tmp_path, 300, 400, 500)
    assert store.load_window(tmp_path, SCREEN) == {"x": 300, "y": 400, "width": 500}
    assert list(tmp_path.glob("*.tmp")) == []


def test_不残留临时文件(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY)
    assert list((tmp_path / "sessions").glob("*.tmp")) == []


def test_替换被占用时重试而非丢失更新(tmp_path, monkeypatch):
    """Windows 上面板正读着槽位时 os.replace 会抛 PermissionError，
    hook 的顶层 except 会把它吞掉 —— 那一次状态更新就永久丢了。"""
    store.write_slot(tmp_path, "sess-1", state=SESSION_IDLE)
    real_replace = store.os.replace
    calls = []

    def flaky_replace(src, dst):
        calls.append(1)
        if len(calls) <= 2:
            raise PermissionError(5, "被占用")
        return real_replace(src, dst)

    monkeypatch.setattr(store.os, "replace", flaky_replace)
    monkeypatch.setattr(store.time, "sleep", lambda _s: None)
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY)

    assert store.read_slots(tmp_path, time.time())[0].state == SESSION_BUSY
    assert list((tmp_path / "sessions").glob("*.tmp")) == []


def test_替换始终失败时不残留临时文件(tmp_path, monkeypatch):
    def always_busy(src, dst):
        raise PermissionError(5, "被占用")

    monkeypatch.setattr(store.os, "replace", always_busy)
    monkeypatch.setattr(store.time, "sleep", lambda _s: None)
    try:
        store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY)
    except PermissionError:
        pass
    assert list((tmp_path / "sessions").glob("*.tmp")) == []


def test_非dict的槽位json不让读写崩溃(tmp_path):
    """文件内容是合法 JSON 但不是对象（如 `[1]`）时，.get 会抛 AttributeError 卡死面板。"""
    directory = tmp_path / "sessions"
    directory.mkdir()
    (directory / "bad.json").write_text("[1]", encoding="utf-8")
    assert store.read_slots(tmp_path, now=time.time()) == []
    store.remove_stale_slots(tmp_path, now=time.time())
    store.write_slot(tmp_path, "bad", state=SESSION_BUSY, cwd="E:\p")
    assert store.read_slots(tmp_path, now=time.time())[0].state == SESSION_BUSY


def test_非dict的窗口json返回None(tmp_path):
    (tmp_path / store.WINDOW_FILE).write_text("[1]", encoding="utf-8")
    assert store.load_window(tmp_path, SCREEN) is None


def test_带pid的槽位不按四小时过期(tmp_path):
    """常驻服务会话可以很久不触发 hook；进程是否还在由 claude_pid 判，不靠时间。"""
    store.write_slot(tmp_path, "svc", state=SESSION_IDLE, svc_count=1, claude_pid=1234)
    store.write_slot(tmp_path, "old", state=SESSION_IDLE)
    later = time.time() + store.STALE_SECONDS + 60
    assert [s.session_id for s in store.read_slots(tmp_path, later)] == ["svc"]
    store.remove_stale_slots(tmp_path, later)
    assert sorted(p.stem for p in (tmp_path / "sessions").glob("*.json")) == ["svc"]


def test_字段坏掉的槽位只跳过它自己(tmp_path):
    store.write_slot(tmp_path, "good", state=SESSION_IDLE)
    store.write_slot(tmp_path, "bad", state=SESSION_IDLE, claude_pid="n/a")
    assert [s.session_id for s in store.read_slots(tmp_path, time.time())] == ["good"]
