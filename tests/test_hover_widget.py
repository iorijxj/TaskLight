"""悬停浮窗、双击改名与 widget 的交互。用真实 Tk（conftest 的会话级 root），
但绝不进入事件循环，也不碰真实目录。"""
from dataclasses import replace
from types import SimpleNamespace

from tasklight import panel
from tasklight.config import Config
from tasklight.header import GaugeView, HeaderCell, PerfView, empty_cells
from tasklight.hover import TipContent
from tasklight.state import Light, ProjectRow
from tasklight.tooltip import HOVER_DELAY_MS


def ev(x, y, x_root=500, y_root=400):
    return SimpleNamespace(x=x, y=y, x_root=x_root, y_root=y_root)


ROWS = [
    ProjectRow("alpha", Light.BUSY, key="sess-aaaa-1111", cwd="E:\\a", custom="我的名"),
    ProjectRow("beta", Light.IDLE, key="sess-bbbb-2222", cwd="E:\\b"),
]


def row_center(widget, index):
    region = [r for r in panel.hit_regions(
        len(widget._rows), widget._width, widget._active_balance() is not None,
        widget._config.show_system_header) if r.kind == panel.KIND_ROW][index]
    x0, y0, x1, y1 = region.rect
    return (x0 + x1) // 2, (y0 + y1) // 2


def test_悬浮窗不绑右键(widget):
    assert widget._root.bind("<Button-3>") == ""
    assert widget._root.bind("<Double-Button-3>") == ""


def test_双击某一行弹出改名框并预填自定义名(widget):
    widget.render(ROWS)
    widget._on_rename = lambda *_a: None
    x, y = row_center(widget, 0)
    widget._on_double_click(ev(x, y))
    try:
        assert widget._rename.is_open
        assert widget._rename._key == "sess-aaaa-1111"
        assert widget._rename._entry.get() == "我的名"
    finally:
        widget._rename.close()


def test_确定改名回调带会话id和文本(widget):
    calls = []
    widget._on_rename = lambda key, text: calls.append((key, text))
    widget.render(ROWS)
    x, y = row_center(widget, 1)
    widget._on_double_click(ev(x, y))
    widget._rename._entry.delete(0, "end")
    widget._rename._entry.insert(0, "新名字")
    widget._rename.submit()
    assert calls == [("sess-bbbb-2222", "新名字")]
    assert not widget._rename.is_open


def test_Esc取消不回调(widget):
    calls = []
    widget._on_rename = lambda key, text: calls.append((key, text))
    widget.render(ROWS)
    x, y = row_center(widget, 0)
    widget._on_double_click(ev(x, y))
    widget._rename.close()
    assert calls == [] and not widget._rename.is_open


def test_占位行与非行区域双击不弹改名框(widget):
    widget._on_rename = lambda *_a: None
    x, y = row_center(widget, 0)  # 默认只有无 key 的占位行
    widget._on_double_click(ev(x, y))
    assert not widget._rename.is_open
    widget.set_config(Config(show_system_header=True))
    widget.render(ROWS)
    widget._on_double_click(ev(widget._width // 2, 3))  # 总览区
    assert not widget._rename.is_open


def test_单击不落盘窗口位置_真拖动才落盘(widget, monkeypatch):
    saved = []
    monkeypatch.setattr("tasklight.store.save_window", lambda *a: saved.append(a))
    monkeypatch.setattr(widget, "_apply_geometry", lambda x, y: None)
    cx, cy = widget._width // 2, widget._height() // 2
    widget._on_press(ev(cx, cy, 0, 0))
    widget._on_release(None)
    assert saved == []
    widget._on_double_click(ev(cx, cy))
    widget._on_release(None)
    assert saved == []
    widget._on_press(ev(cx, cy, 0, 0))
    widget._on_drag_motion(ev(cx, cy, 5, 5))
    widget._on_release(None)
    assert len(saved) == 1


def test_悬停在行上排定浮窗_移开或按下立即取消(widget):
    widget.render(ROWS)
    x, y = row_center(widget, 0)
    widget._on_motion(ev(x, y))
    assert widget._tip.pending and not widget._tip.visible
    widget._on_press(ev(x, y, 0, 0))
    assert not widget._tip.pending
    widget._on_motion(ev(x, y))
    assert widget._tip.pending
    widget._tip.hide()
    assert not widget._tip.pending


def test_边缘条上不弹浮窗(widget):
    widget.render(ROWS)
    widget._on_motion(ev(1, widget._height() // 2))
    assert not widget._tip.pending


def test_同一目标上移动不重置计时(widget):
    widget.render(ROWS)
    x, y = row_center(widget, 0)
    widget._on_motion(ev(x, y))
    job = widget._tip._job
    widget._on_motion(ev(x + 3, y + 1))
    assert widget._tip._job == job


def test_浮窗显示后内容随数值刷新原地更新(widget):
    perf1 = PerfView(empty_cells(), {"sess-aaaa-1111": GaugeView(10, "300M")})
    widget.set_config(Config(show_row_gauges=True))
    widget.render(ROWS, perf=perf1)
    x, y = row_center(widget, 0)
    widget._on_motion(ev(x, y))
    widget._tip._show()
    assert widget._tip.visible
    first = widget._tip._shown
    assert "CPU 10% · 内存 300M" in first.lines
    perf2 = PerfView(empty_cells(), {"sess-aaaa-1111": GaugeView(25, "300M")})
    widget.render(ROWS, perf=perf2)
    assert "CPU 25% · 内存 300M" in widget._tip._shown.lines
    widget._tip.hide()


def test_行消失后浮窗隐藏而不是报错(widget):
    widget.render(ROWS)
    x, y = row_center(widget, 1)
    widget._on_motion(ev(x, y))
    widget._tip._show()
    assert widget._tip.visible
    widget.render(ROWS[:1])
    assert not widget._tip.visible


def test_总览格内容来自当前性能视图(widget):
    cells = tuple(
        HeaderCell("CPU", "x.exe", GaugeView(12, "12%"), (("x.exe", "12.3%"),))
        if i == 0 else cell
        for i, cell in enumerate(empty_cells())
    )
    widget.set_config(Config(show_system_header=True))
    widget.render(ROWS, perf=PerfView(cells))
    content = widget._tip_content((panel.KIND_GAUGE, 0))
    assert isinstance(content, TipContent) and "  x.exe  12.3%" in content.lines
    assert widget._tip_content((panel.KIND_GAUGE, 99)) is None


def test_铭牌内容取自注入的明细回调(widget):
    widget._balance_details = lambda: "余额：$1\n今日花费：$2"
    content = widget._tip_content((panel.KIND_BALANCE, 0))
    assert content.lines == ("余额：$1", "今日花费：$2")
    widget._balance_details = lambda: ""
    assert widget._tip_content((panel.KIND_BALANCE, 0)) is None


def test_hide_取消待执行的_after(widget):
    widget.render(ROWS)
    x, y = row_center(widget, 0)
    widget._on_motion(ev(x, y))
    job = widget._tip._job
    widget.hide()
    assert not widget._tip.pending
    assert job not in widget._root.tk.call("after", "info")
    widget.show()


def test_延迟常量约四百毫秒():
    assert HOVER_DELAY_MS == 400


def test_总览区开关改变命中区域(widget):
    widget.set_config(replace(widget._config, show_system_header=False))
    widget.render(ROWS)
    assert widget._region_at(widget._width // 2, 3).kind == panel.KIND_ROW
    widget.set_config(replace(widget._config, show_system_header=True))
    assert widget._region_at(widget._width // 2, 3).kind == panel.KIND_GAUGE
    assert widget._region_at(2, 3) is None  # 左侧留白不属于任何一格


def test_改名框打开时不弹悬停浮窗(widget):
    """浮窗是 topmost，位置又和改名框一样在鼠标右下方，会把输入框盖住。"""
    widget.render(ROWS)
    widget._on_rename = lambda *_a: None
    x, y = row_center(widget, 0)
    widget._on_double_click(ev(x, y))
    try:
        widget._on_motion(ev(x, y + 2))
        assert not widget._tip.pending
    finally:
        widget._rename.close()


def test_边缘条上双击不弹改名框(widget):
    widget.render(ROWS)
    widget._on_rename = lambda *_a: None
    _x, y = row_center(widget, 0)
    widget._on_double_click(ev(1, y))
    assert not widget._rename.is_open


def test_内容暂时为空时同一目标上再移动会重试(widget):
    texts = iter(["", "渠道：Demo"])
    widget._balance_details = lambda: next(texts)
    tip = widget._tip
    target = (panel.KIND_BALANCE, 0)
    tip.on_move(target, 10, 10)
    tip._show()  # 明细回调第一次给空串：不显示
    assert not tip.visible
    tip.on_move(target, 12, 10)
    assert tip.pending
    tip.hide()


def test_改名框关闭可重入(widget):
    widget.render(ROWS)
    widget._on_rename = lambda *_a: None
    x, y = row_center(widget, 0)
    widget._on_double_click(ev(x, y))
    dialog = widget._rename
    window = dialog._window
    window.bind("<Destroy>", lambda _e: dialog.close(), add="+")
    dialog.close()
    assert not dialog.is_open
