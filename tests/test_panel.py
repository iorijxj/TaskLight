"""panel 合成的冒烟测试：只验证尺寸、模式与不抛异常，不做像素级断言。"""
import pytest
from PIL import Image

from tasklight import panel
from tasklight.state import Light, ProjectRow

ALL_LIGHTS = [Light.WAITING, Light.BUSY, Light.BACKGROUND, Light.SERVICE, Light.IDLE]


def rows_of(*lights, name="proj"):
    return [ProjectRow(name=f"{name}{i}", light=l) for i, l in enumerate(lights)]


@pytest.mark.parametrize("light", ALL_LIGHTS)
def test_单行各灯态渲染成功(light):
    image = panel.render_panel(rows_of(light), (True,), 340)
    assert isinstance(image, Image.Image)
    assert image.mode == "RGBA"
    assert image.size == (340, panel.panel_height(1, 340))


def test_多行高度随行数增长():
    count = len(ALL_LIGHTS)
    rows = rows_of(*ALL_LIGHTS)
    image = panel.render_panel(rows, (True,) * count, 340)
    assert image.size == (340, panel.panel_height(count, 340))
    assert panel.panel_height(count, 340) == count * panel.row_height(340)


def test_常驻服务用橙加绿的帧():
    """橙+绿必须跟单橙、单绿、红+橙都不同，否则四种状态在面板上分不开。"""
    from tasklight import assets

    frames = assets.build_frames()
    combined = frames[panel.LIGHT_TO_FRAME[Light.SERVICE]]
    for other in (
        assets.FRAME_ORANGE,
        assets.FRAME_GREEN,
        assets.FRAME_RED_ORANGE,
        assets.FRAME_DARK,
    ):
        assert combined.tobytes() != frames[other].tobytes()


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


def test_文字颜色跟随配置():
    from tasklight.config import Config

    red = panel.render_panel(rows_of(Light.IDLE), (True,), 340, Config(text_color="#ff0000"))
    default = panel.render_panel(rows_of(Light.IDLE), (True,), 340)
    assert red.tobytes() != default.tobytes()


def test_底板开启后文字区域不透明():
    from tasklight.config import Config

    img = panel.render_panel(
        rows_of(Light.IDLE), (True,), 340, Config(text_backplate=True)
    )
    plain = panel.render_panel(rows_of(Light.IDLE), (True,), 340)
    # 底板画在灯图右侧文字区，该区域 alpha 应显著高于无底板时
    text_zone = (200, 10, 330, 60)
    assert _mean_alpha(img, text_zone) > _mean_alpha(plain, text_zone)


def _mean_alpha(img, box):
    data = list(img.crop(box).split()[3].getdata())
    return sum(data) / len(data)


def test_传入配置的各种组合不抛异常():
    from tasklight.config import Config

    for c in (
        Config(text_color="#000000", text_stroke_color="#ffffff"),
        Config(text_backplate=True, text_color="#ffaa00"),
        None,
    ):
        panel.render_panel(rows_of(*ALL_LIGHTS), (True,) * len(ALL_LIGHTS), 180, c)
