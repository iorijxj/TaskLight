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


def test_陈旧槽位被丢弃(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY)
    future = time.time() + store.STALE_SECONDS + 1
    assert store.read_slots(tmp_path, now=future) == []


def test_标记增删反映在计数上(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_IDLE)
    store.mark_add(tmp_path, "agents", "sess-1", "sub_1")
    store.mark_add(tmp_path, "agents", "sess-1", "sub_2")
    store.mark_add(tmp_path, "tasks", "sess-1", "task_1")
    slot = store.read_slots(tmp_path, now=time.time())[0]
    assert slot.pending_agents == 2
    assert slot.pending_tasks == 1

    store.mark_remove(tmp_path, "agents", "sess-1", "sub_1")
    slot = store.read_slots(tmp_path, now=time.time())[0]
    assert slot.pending_agents == 1


def test_重复删除标记不报错(tmp_path):
    store.mark_remove(tmp_path, "agents", "sess-1", "never_existed")


def test_删除会话连带清掉标记(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_IDLE)
    store.mark_add(tmp_path, "agents", "sess-1", "sub_1")
    store.drop_session(tmp_path, "sess-1")
    assert store.read_slots(tmp_path, now=time.time()) == []
    assert not (tmp_path / "agents" / "sess-1").exists()


def test_清理无主标记目录(tmp_path):
    store.mark_add(tmp_path, "agents", "ghost", "sub_1")
    store.prune_orphans(tmp_path, known_ids=set(), now=time.time())
    assert not (tmp_path / "agents" / "ghost").exists()


def test_清理超时标记文件(tmp_path):
    store.mark_add(tmp_path, "agents", "sess-1", "sub_1")
    store.prune_orphans(
        tmp_path, known_ids={"sess-1"}, now=time.time() + store.STALE_SECONDS + 1
    )
    assert not (tmp_path / "agents" / "sess-1" / "sub_1").exists()


def test_清理时不再重复读槽位(tmp_path, monkeypatch):
    """槽位由调用方读一次传进来。面板每 400ms 跑一轮，多读一遍既费 I/O，
    又多开一次文件句柄去撞 hook 的 os.replace。"""
    store.mark_add(tmp_path, "agents", "sess-1", "sub_1")

    def boom(*_a, **_k):
        raise AssertionError("prune_orphans 不该自己读槽位")

    monkeypatch.setattr(store, "read_slots", boom)
    store.prune_orphans(tmp_path, known_ids={"sess-1"}, now=time.time())
    assert (tmp_path / "agents" / "sess-1" / "sub_1").exists()


def test_清空全部(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY)
    store.mark_add(tmp_path, "agents", "sess-1", "sub_1")
    store.clear_all(tmp_path)
    assert store.read_slots(tmp_path, now=time.time()) == []


def test_损坏的槽位文件被跳过而不崩(tmp_path):
    store.write_slot(tmp_path, "good", state=SESSION_BUSY)
    (tmp_path / "sessions" / "broken.json").write_text("{ 不是 json", encoding="utf-8")
    slots = store.read_slots(tmp_path, now=time.time())
    assert [s.session_id for s in slots] == ["good"]


def test_槽位文件写的是合法json(tmp_path):
    store.write_slot(tmp_path, "sess-1", state=SESSION_BUSY)
    raw = (tmp_path / "sessions" / "sess-1.json").read_text(encoding="utf-8")
    assert json.loads(raw)["state"] == SESSION_BUSY


SCREEN = (2048, 1152)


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
