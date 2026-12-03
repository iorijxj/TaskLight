import json

from tasklight.names import MAX_NAME_LEN, NAMES_FILE, PRUNE_AFTER_SECONDS, NameStore

DAY = 24 * 3600


def test_设置后可读且落盘重载仍在(tmp_path):
    store = NameStore(tmp_path)
    store.set("s1", "  我的会话  ", 1000.0)
    assert store.get("s1") == "我的会话"
    assert NameStore(tmp_path).get("s1") == "我的会话"


def test_清空即删除(tmp_path):
    store = NameStore(tmp_path)
    store.set("s1", "名字", 1000.0)
    store.set("s1", "   ", 1001.0)
    assert store.get("s1") == ""
    assert json.loads((tmp_path / NAMES_FILE).read_text(encoding="utf-8")) == {}


def test_名字截到上限(tmp_path):
    store = NameStore(tmp_path)
    store.set("s1", "长" * 200, 1000.0)
    assert len(store.get("s1")) == MAX_NAME_LEN


def test_文件损坏按空处理(tmp_path):
    (tmp_path / NAMES_FILE).write_text("{坏的", encoding="utf-8")
    store = NameStore(tmp_path)
    assert store.get("s1") == ""
    store.set("s1", "ok", 1.0)  # 损坏后仍能正常写
    assert NameStore(tmp_path).get("s1") == "ok"


def test_文件内容形状不对时丢弃坏条目(tmp_path):
    (tmp_path / NAMES_FILE).write_text(
        json.dumps({"a": {"name": "好", "seen": 1}, "b": "x", "c": {"name": 3}}),
        encoding="utf-8",
    )
    assert NameStore(tmp_path).all() == {"a": "好"}


def test_touch_只在落后超过一天时刷新并落盘(tmp_path):
    store = NameStore(tmp_path)
    store.set("s1", "名", 1000.0)
    store.touch(["s1"], 1000.0 + 60)
    assert json.loads((tmp_path / NAMES_FILE).read_text(encoding="utf-8"))["s1"]["seen"] == 1000.0
    store.touch(["s1", "unknown"], 1000.0 + 2 * DAY)
    saved = json.loads((tmp_path / NAMES_FILE).read_text(encoding="utf-8"))
    assert saved["s1"]["seen"] == 1000.0 + 2 * DAY
    assert "unknown" not in saved


def test_prune_删除三十天未见的(tmp_path):
    store = NameStore(tmp_path)
    store.set("old", "旧", 0.0)
    store.set("new", "新", PRUNE_AFTER_SECONDS)
    store.prune(PRUNE_AFTER_SECONDS + 10)
    assert store.all() == {"new": "新"}
    assert NameStore(tmp_path).all() == {"new": "新"}


def test_写入不留_tmp_文件(tmp_path):
    NameStore(tmp_path).set("s1", "名", 1.0)
    assert [p.name for p in tmp_path.iterdir()] == [NAMES_FILE]


def test_seen_字段损坏时按当前未知处理而不崩溃(tmp_path):
    (tmp_path / NAMES_FILE).write_text(
        json.dumps({"a": {"name": "好", "seen": "abc"}, "b": {"name": "坏", "seen": None}}),
        encoding="utf-8",
    )
    assert NameStore(tmp_path).all() == {"a": "好", "b": "坏"}


def test_写盘失败时内存里也不改(tmp_path, monkeypatch):
    names = NameStore(tmp_path)
    names.set("s1", "旧", 0)

    def boom(*_a):
        raise PermissionError("被占用")

    monkeypatch.setattr("tasklight.names.os.replace", boom)
    try:
        names.set("s1", "新", 0)
    except PermissionError:
        pass
    assert names.get("s1") == "旧"
