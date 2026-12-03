"""拖动与缩放的几何计算。走真实的 press → motion 路径，只把落地的
geometry 换成记录 —— 算错的表现是窗口拖着跑偏或缩放时乱抖，肉眼难查。"""
from types import SimpleNamespace

import pytest

from tasklight.config import Config
from tasklight.widget import EDGE, MAX_WIDTH, MIN_WIDTH


def event(x, y, x_root=0, y_root=0):
    return SimpleNamespace(x=x, y=y, x_root=x_root, y_root=y_root)


@pytest.fixture
def moves(widget, monkeypatch):
    """记录每次落地的 (x, y)，最后一项即当前位置。"""
    log = []
    monkeypatch.setattr(widget, "_apply_geometry", lambda x, y: log.append((x, y)))
    return log


def press(widget, x, y):
    widget._on_press(event(x, y, x_root=0, y_root=0))


def drag(widget, dx=0, dy=0):
    widget._on_drag_motion(event(0, 0, x_root=dx, y_root=dy))


# ---------- 边缘识别 ----------


def test_窗口中央不是边缘(widget):
    assert widget._edge_at(widget._width // 2, widget._height() // 2) == ""


def test_四边识别(widget):
    w, h = widget._width, widget._height()
    assert widget._edge_at(1, h // 2) == "w"
    assert widget._edge_at(w - 1, h // 2) == "e"
    assert widget._edge_at(w // 2, 1) == "n"
    assert widget._edge_at(w // 2, h - 1) == "s"


def test_四角识别(widget):
    w, h = widget._width, widget._height()
    assert widget._edge_at(1, 1) == "nw"
    assert widget._edge_at(w - 1, 1) == "ne"
    assert widget._edge_at(1, h - 1) == "sw"
    assert widget._edge_at(w - 1, h - 1) == "se"


def test_边缘判定用的是外侧_EDGE_像素(widget):
    mid_x, mid_y = widget._width // 2, widget._height() // 2
    assert widget._edge_at(EDGE - 1, mid_y) == "w"
    assert widget._edge_at(EDGE, mid_y) == ""
    assert widget._edge_at(mid_x, EDGE - 1) == "n"
    assert widget._edge_at(mid_x, EDGE) == ""
    assert widget._edge_at(widget._width - EDGE, mid_y) == "e"
    assert widget._edge_at(widget._width - EDGE - 1, mid_y) == ""
    assert widget._edge_at(mid_x, widget._height() - EDGE) == "s"
    assert widget._edge_at(mid_x, widget._height() - EDGE - 1) == ""


# ---------- 拖动 ----------


def test_中央按下是整窗移动(widget, moves):
    origin = (widget._root.winfo_x(), widget._root.winfo_y())
    width = widget._width
    press(widget, widget._width // 2, widget._height() // 2)
    drag(widget, dx=30, dy=-20)
    assert moves[-1] == (origin[0] + 30, origin[1] - 20)
    assert widget._width == width  # 移动不改尺寸


# ---------- 缩放 ----------


def test_东边右拖变宽且左上角不动(widget, moves):
    origin = (widget._root.winfo_x(), widget._root.winfo_y())
    width = widget._width
    press(widget, widget._width - 1, widget._height() // 2)
    drag(widget, dx=50)
    assert widget._width == width + 50
    assert moves[-1] == origin


def test_西边左拖变宽且右边缘不动(widget, moves):
    x0 = widget._root.winfo_x()
    width = widget._width
    press(widget, 1, widget._height() // 2)
    drag(widget, dx=-50)
    assert widget._width == width + 50
    # 右边缘 = x + width，缩放前后必须相等，否则窗口会一边缩一边跑
    assert moves[-1][0] + widget._width == x0 + width


def test_北边上拖变高且底边不动(widget, moves):
    y0 = widget._root.winfo_y()
    height = widget._height()
    press(widget, widget._width // 2, 1)
    drag(widget, dy=-40)
    assert widget._height() > height
    assert moves[-1][1] + widget._height() == y0 + height


def test_南北缩放按宽高比换算宽度(widget):
    width, height = widget._width, widget._height()
    press(widget, widget._width // 2, widget._height() - 1)
    drag(widget, dy=20)
    # 高度增量 20 换算成宽度增量 20 * width / height
    assert widget._width == width + round(20 * width / height)


def test_宽度不超过上限(widget):
    press(widget, widget._width - 1, widget._height() // 2)
    drag(widget, dx=10_000)
    assert widget._width == MAX_WIDTH


def test_宽度不低于下限(widget):
    press(widget, widget._width - 1, widget._height() // 2)
    drag(widget, dx=-10_000)
    assert widget._width == MIN_WIDTH


def test_夹到下限后回拖能立刻变宽(widget):
    """增量始终以按下时的宽度为基准，不能累积成「拖回来要先走完欠账」。"""
    width = widget._width
    press(widget, widget._width - 1, widget._height() // 2)
    drag(widget, dx=-10_000)
    drag(widget, dx=20)
    assert widget._width == width + 20


def test_未按下时的拖动被忽略(widget, moves):
    widget._on_release(None)
    drag(widget, dx=50)
    assert moves == []


def test_松手才记住几何(widget, monkeypatch):
    saved = []
    monkeypatch.setattr("tasklight.store.save_window", lambda *a: saved.append(a))
    press(widget, widget._width // 2, widget._height() // 2)
    drag(widget, dx=30)
    assert saved == []
    widget._on_release(None)
    assert len(saved) == 1


# ---------- 余额铭牌占高 ----------


def test_铭牌打开后总高度包含铭牌(widget):
    from tasklight import panel
    from tasklight.balance_view import BalanceView

    before = widget._height()
    widget.render(widget._rows, BalanceView("x", 0.1, "green"))
    assert widget._height() == before + panel.balance_block_height(widget._width)
    # 新总高度的下边缘仍被识别成 s 边
    assert widget._edge_at(widget._width // 2, widget._height() - 1) == "s"


def test_设置里关掉铭牌立刻恢复高度(widget):
    from dataclasses import replace

    from tasklight.balance_view import BalanceView

    before = widget._height()
    widget.render(widget._rows, BalanceView("x", 0.1, "green"))
    widget.set_config(replace(widget._config, show_balance=False))
    assert widget._height() == before


def test_view不变不重绘变了才重绘(widget, monkeypatch):
    from tasklight.balance_view import BalanceView

    paints = []
    monkeypatch.setattr(widget, "_paint", lambda: paints.append(1))
    widget.render(widget._rows, BalanceView("x", 0.1, "green"))
    assert len(paints) == 1
    widget.render(widget._rows, BalanceView("x", 0.1, "green"))
    assert len(paints) == 1
    widget.render(widget._rows, BalanceView("x", 0.1, "green", stale=True))
    assert len(paints) == 2


def test_总览区内可拖动且底边按含总览区的总高度判定(widget):
    widget.set_config(Config(show_system_header=True))
    from tasklight import panel
    total = widget._height()
    assert total >= panel.header_block_height(widget._width)
    mid_x = widget._width // 2
    assert widget._edge_at(mid_x, panel.header_block_height(widget._width) // 2) == ""
    assert widget._edge_at(mid_x, total - 1) == "s"
    assert widget._edge_at(mid_x, total) == "s"


# ---------- 长名字向左加宽 ----------

LONG_NAME = "一个特别长的会话标题-用来测试完整显示-" * 3


def _long_rows():
    from tasklight.state import Light, ProjectRow

    return [ProjectRow(LONG_NAME, Light.BUSY, key="s1")]


def test_出现长名字时窗口向左加宽_右边缘不动(widget, monkeypatch):
    sizes = []
    monkeypatch.setattr(widget._root, "winfo_x", lambda: 1000)
    monkeypatch.setattr(widget._root, "winfo_y", lambda: 50)
    monkeypatch.setattr(widget._root, "geometry", lambda g: sizes.append(g))
    right = 1000 + widget._width
    widget.render(_long_rows())
    w, rest = sizes[-1].split("x")
    x = int(rest.split("+")[1])
    assert int(w) > widget._width
    assert x + int(w) == right


def test_加宽后右边缘仍是缩放把手_行区域可命中(widget):
    widget.render(_long_rows())
    outer = widget._outer_width
    assert outer > widget._width
    mid_y = widget._height() // 2
    assert widget._edge_at(outer - 1, mid_y) == "e"
    assert widget._edge_at(widget._width, mid_y) == ""
    row_y = widget._height() - EDGE - 2  # 默认开着总览区，中线可能落在总览区
    assert widget._target_at(outer - EDGE - 2, row_y) == ("row", 0)


def test_存档记录未加宽时的位置_重启不会往左漂(widget, monkeypatch):
    widget.render(_long_rows())
    saved = []
    monkeypatch.setattr("tasklight.store.save_window", lambda _r, x, y, w: saved.append(x))
    monkeypatch.setattr(widget._root, "winfo_x", lambda: 500)
    widget._remember_geometry()
    assert saved == [500 + widget._outer_width - widget._width]


def test_加宽状态下西边缩放右边缘不动(widget, moves):
    widget.render(_long_rows())
    x0, outer0 = widget._root.winfo_x(), widget._outer_width
    press(widget, 1, widget._height() // 2)
    drag(widget, dx=-50)
    assert moves[-1][0] + widget._outer(widget._width) == x0 + outer0
