"""改名流程：改名框回调 → names.json 落盘 → 立刻重绘。"""
import main
from tasklight.names import NameStore
from tests.test_settings_save import make_app


def test_改名写入_names_json_并立即重绘(monkeypatch, tmp_path):
    app, _ = make_app(monkeypatch)
    app._names = NameStore(tmp_path)
    refreshed = []
    monkeypatch.setattr(app, "_refresh", lambda: refreshed.append(1))
    app._rename_session("s1", "  我的会话 ")
    assert NameStore(tmp_path).get("s1") == "我的会话"
    assert refreshed == [1]


def test_清空即恢复自动名(monkeypatch, tmp_path):
    app, _ = make_app(monkeypatch)
    app._names = NameStore(tmp_path)
    monkeypatch.setattr(app, "_refresh", lambda: None)
    app._rename_session("s1", "名")
    app._rename_session("s1", "")
    assert NameStore(tmp_path).all() == {}


def test_余额明细文本无轮询线程时为暂无数据(monkeypatch):
    app, _ = make_app(monkeypatch)
    assert app._balance_details_text() == "暂无数据"
    assert main.format_details(None, app._config) == "暂无数据"


def test_改名写盘失败时提示用户(monkeypatch, tmp_path):
    app, _ = make_app(monkeypatch)
    app._names = NameStore(tmp_path)
    monkeypatch.setattr(app, "_refresh", lambda: None)
    errors = []
    monkeypatch.setattr(main.messagebox, "showerror", lambda title, text: errors.append(title))

    def boom(*_a):
        raise PermissionError("names.json 被占用")

    monkeypatch.setattr("tasklight.names.os.replace", boom)
    app._rename_session("s1", "新名")
    assert errors == ["改名失败"]
    assert app._names.get("s1") == ""
