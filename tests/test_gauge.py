"""仪表盘：尺寸、取色阈值、点亮点数（采样像素）、缓存命中。"""
import math

import pytest

from tasklight import gauge, skin


def dot_pixel(image, index, count):
    """第 index 颗点中心的像素；几何与 gauge._dots 一致。"""
    c = image.width / 2
    ring = c * gauge._DOT_RING_R
    angle = math.radians(gauge._ARC_START + gauge._ARC_SWEEP * index / (count - 1))
    return image.getpixel((round(c + ring * math.cos(angle)), round(c + ring * math.sin(angle))))


def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def close(pixel, color, tol=40):
    return all(abs(a - b) <= tol for a, b in zip(pixel[:3], rgb(color)))


@pytest.mark.parametrize("diameter", [32, 64, 128])
def test_输出是正方形且边长等于直径(diameter):
    image = gauge.render_gauge(diameter, 45)
    assert image.size == (diameter, diameter) and image.mode == "RGBA"


@pytest.mark.parametrize(
    "pct,expected",
    [(0, skin.LED_GREEN), (49, skin.LED_GREEN), (50, skin.LED_ORANGE),
     (79, skin.LED_ORANGE), (80, skin.LED_RED), (100, skin.LED_RED)],
)
def test_颜色按阈值切换(pct, expected):
    assert gauge.gauge_color(pct) == expected


def test_没数据用熄灭灰():
    assert gauge.gauge_color(None) == skin.LED_OFF


def test_显式_alarm_优先于百分比():
    # 磁盘：活动时间 88% 但没排队，不告警 -> 不该红
    assert gauge.gauge_color(88, alarm=False) == skin.LED_ORANGE
    assert gauge.gauge_color(30, alarm=True) == skin.LED_RED


def test_0_百分比没有点亮的点():
    image = gauge.render_gauge(128, 0, "")
    count = gauge.dot_count(128)
    assert all(close(dot_pixel(image, i, count), skin.LED_OFF) for i in range(count))


def test_100_百分比全部点亮():
    image = gauge.render_gauge(128, 100, "")
    count = gauge.dot_count(128)
    assert all(close(dot_pixel(image, i, count), skin.LED_RED) for i in range(count))


def test_中间值只亮前一部分():
    image = gauge.render_gauge(128, 45, "")
    count = gauge.dot_count(128)
    lit = gauge.lit_dots(count, 45)
    assert 0 < lit < count
    assert close(dot_pixel(image, lit - 1, count), skin.LED_GREEN)
    assert close(dot_pixel(image, lit, count), skin.LED_OFF)


def test_小尺寸自动减点():
    assert gauge.dot_count(32) < gauge.dot_count(64) < gauge.dot_count(128)
    assert gauge.dot_count(8) >= 8


def test_有占用至少亮一颗():
    assert gauge.lit_dots(20, 1) == 1 and gauge.lit_dots(20, 0) == 0


def test_相同参数第二次命中缓存():
    gauge.render_gauge(77, 33, "33%")
    before = gauge._render.cache_info().hits
    first = gauge.render_gauge(77, 33.2, "33%")  # 量化后同键
    assert gauge._render.cache_info().hits == before + 1
    assert gauge.render_gauge(77, 33, "33%") is first


def test_空表盘显示破折号且不点亮():
    image = gauge.render_gauge(64, None)
    count = gauge.dot_count(64)
    assert all(close(dot_pixel(image, i, count), skin.LED_OFF) for i in range(count))


def test_圆外四角透明():
    image = gauge.render_gauge(64, 45)
    assert image.getpixel((0, 0))[3] == 0


@pytest.mark.parametrize(
    "text, expected",
    [
        ("35%", ("35", "%")),
        ("2.1G", ("2.1", "G")),
        ("690M", ("690", "M")),
        ("42.5M", ("42.5", "M")),
        ("—", ("—", "")),
        ("100%", ("100", "%")),
    ],
)
def test_数值与单位拆开(text, expected):
    # 单位单独用小号灰字画，数字才能放大：小表盘上 `690M` 挤成一团是看不清的主因之一
    assert gauge.split_value(text) == expected


def test_数字用状态色而单位是灰色():
    image = gauge.render_gauge(120, 88, "88%")
    pixels = list(image.crop((40, 50, 80, 70)).getdata())
    assert any(r > 200 and g < 60 and b < 60 for r, g, b, a in pixels)  # 红色数字
