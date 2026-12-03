"""闪烁引擎的纯逻辑测试：不起真窗口，替换掉绘制。tk_root / widget 见 conftest.py。"""
from tasklight import panel
from tasklight.config import Config
from tasklight.state import Light, ProjectRow
from tasklight.widget import lit_phase


def test_等待确认按快速间隔闪():
    c = Config(blink_fast_ms=200)
    assert lit_phase(Light.WAITING, c, now=0.0) is True
    assert lit_phase(Light.WAITING, c, now=0.25) is False
    assert lit_phase(Light.WAITING, c, now=0.45) is True


def test_等待确认无法被关闭():
    """它是唯一「不回去就一直卡着」的状态，不给关。"""
    c = Config(blink_busy=False, blink_background=False, blink_fast_ms=200)
    assert lit_phase(Light.WAITING, c, now=0.25) is False


def test_忙碌按常规间隔闪():
    c = Config(blink_normal_ms=600)
    assert lit_phase(Light.BUSY, c, now=0.7) is False
    assert lit_phase(Light.BUSY, c, now=1.3) is True


def test_关闭忙碌闪烁后常亮():
    c = Config(blink_busy=False, blink_normal_ms=600)
    assert all(lit_phase(Light.BUSY, c, now=t) for t in (0.0, 0.7, 1.3))


def test_关闭后台闪烁后常亮():
    c = Config(blink_background=False)
    assert all(lit_phase(Light.BACKGROUND, c, now=t) for t in (0.0, 0.7, 1.3))


def test_常驻服务按自己的间隔闪():
    """它跟后台任务共用一个间隔就没法「一眼区分」了，所以独立成一档。"""
    c = Config(blink_service_ms=1000, blink_normal_ms=200)
    assert lit_phase(Light.SERVICE, c, now=0.3) is True
    assert lit_phase(Light.SERVICE, c, now=1.2) is False
    assert lit_phase(Light.SERVICE, c, now=2.1) is True


def test_关闭常驻服务闪烁后常亮():
    c = Config(blink_service=False, blink_service_ms=1000)
    assert all(lit_phase(Light.SERVICE, c, now=t) for t in (0.0, 1.2, 2.5))


def test_关闭后台闪烁不影响常驻服务():
    c = Config(blink_background=False, blink_service_ms=1000)
    assert lit_phase(Light.SERVICE, c, now=1.2) is False


def test_待机永远常亮():
    assert all(lit_phase(Light.IDLE, Config(), now=t) for t in (0.0, 0.7, 1.3))


def test_快慢间隔产生不同频率():
    c = Config(blink_fast_ms=100, blink_normal_ms=400)
    ticks = [i * 0.05 for i in range(16)]
    fast_flips = sum(
        lit_phase(Light.WAITING, c, a) != lit_phase(Light.WAITING, c, b)
        for a, b in zip(ticks, ticks[1:])
    )
    slow_flips = sum(
        lit_phase(Light.BUSY, c, a) != lit_phase(Light.BUSY, c, b)
        for a, b in zip(ticks, ticks[1:])
    )
    assert fast_flips > slow_flips


def rows(*lights):
    return [ProjectRow(name=f"p{i}", light=l) for i, l in enumerate(lights)]


def test_行未变化时render不重绘(widget, monkeypatch):
    calls = []
    monkeypatch.setattr(widget, "_paint", lambda: calls.append(1))
    widget.render(rows(Light.BUSY))
    widget.render(rows(Light.BUSY))
    assert len(calls) == 1


def test_行变化时render重绘(widget, monkeypatch):
    calls = []
    monkeypatch.setattr(widget, "_paint", lambda: calls.append(1))
    widget.render(rows(Light.BUSY))
    widget.render(rows(Light.WAITING))
    assert len(calls) == 2


def test_tick仅在相位翻转时重绘(widget, monkeypatch):
    # render 内部的强制刷新用真实时钟取相位，钉死为 0 避免相位随机落点导致测试抖动
    monkeypatch.setattr("tasklight.widget.time.monotonic", lambda: 0.0)
    widget.render(rows(Light.WAITING))
    calls = []
    monkeypatch.setattr(widget, "_paint", lambda: calls.append(1))
    c = widget._config
    interval = c.blink_fast_ms / 1000
    widget.tick_blink(now=interval * 0.5)   # 相位未变
    widget.tick_blink(now=interval * 1.5)   # 翻转
    widget.tick_blink(now=interval * 1.7)   # 相位未变
    assert len(calls) == 1


def test_混合灯态下各行相位独立(widget, monkeypatch):
    monkeypatch.setattr("tasklight.widget.time.monotonic", lambda: 0.0)
    widget.render(rows(Light.WAITING, Light.IDLE))
    widget.tick_blink(now=widget._config.blink_fast_ms / 1000 * 1.5)
    assert widget._lit_flags == (False, True)


def test_窗口高度随行数变化(widget):
    widget.set_config(Config(show_system_header=False))  # 只验证行数的影响
    widget.render(rows(Light.BUSY))
    h1 = widget._height()
    widget.render(rows(Light.BUSY, Light.IDLE, Light.WAITING))
    # panel_height = 行数 × row_height，三行恰为一行的 3 倍
    assert widget._height() == 3 * h1


def test_总览区计入窗口总高度且开关即时生效(widget):
    widget.set_config(Config(show_system_header=False))
    plain = widget._height()
    widget.set_config(Config(show_system_header=True))
    assert widget._height() == plain + panel.header_block_height(widget._width)
