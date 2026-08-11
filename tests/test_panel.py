"""panel 合成的冒烟测试：只验证尺寸、模式与不抛异常，不做像素级断言。"""
import pytest
from PIL import Image

from tasklight import panel
from tasklight.state import Light, ProjectRow

ALL_LIGHTS = [Light.WAITING, Light.BUSY, Light.BACKGROUND, Light.IDLE]


def rows_of(*lights, name="proj"):
    return [ProjectRow(name=f"{name}{i}", light=l) for i, l in enumerate(lights)]


@pytest.mark.parametrize("light", ALL_LIGHTS)
def test_单行各灯态渲染成功(light):
    image = panel.render_panel(rows_of(light), (True,), 340)
    assert isinstance(image, Image.Image)
    assert image.mode == "RGBA"
    assert image.size == (340, panel.panel_height(1, 340))


def test_多行高度随行数增长():
    rows = rows_of(*ALL_LIGHTS)
    image = panel.render_panel(rows, (True,) * 4, 340)
    assert image.size == (340, panel.panel_height(4, 340))
    assert panel.panel_height(4, 340) == 4 * panel.row_height(340)


def test_熄灭相位不抛异常():
    image = panel.render_panel(rows_of(Light.WAITING, Light.BUSY), (False, False), 340)
    assert image.size[1] == panel.panel_height(2, 340)


def test_长名字与中文名不抛异常():
    rows = [
        ProjectRow(name="一个特别长的中文项目目录名称超出宽度限制" * 3, light=Light.BUSY),
        ProjectRow(name="x" * 200, light=Light.IDLE),
    ]
    panel.render_panel(rows, (True, True), 180)


def test_占位行无名字渲染成功():
    panel.render_panel([ProjectRow(name="", light=Light.IDLE)], (True,), 340)


def test_最小宽度渲染成功():
    panel.render_panel(rows_of(Light.IDLE), (True,), 180)


def test_面板底图非全透明以保证可点击():
    img = panel.render_panel([ProjectRow("a", Light.IDLE)], (True,), 340)
    assert min(img.split()[3].getdata()) > 0


def test_超长名字截断结果以省略号结尾且不超宽():
    from PIL import ImageDraw

    image = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(image)
    font = panel._load_font(20)
    text = "项目" * 100
    max_width = 100
    result = panel._truncate(draw, text, font, max_width)
    assert result.endswith(panel.ELLIPSIS)
    assert draw.textlength(result, font=font) <= max_width
