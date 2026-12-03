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


# ---------- 余额铭牌 ----------

from tasklight.balance_view import BalanceView  # noqa: E402

NORMAL = BalanceView("$1.00 · 今日 $2.00/$300.00 · 1%", 0.01, "green")


def _bar_colors(image, width):
    """铭牌进度条所在横线上出现过的像素集合。"""
    plate_h = panel.balance_plate_height(width)
    y = round(plate_h * 0.64) + max(4, round(plate_h * 0.17)) // 2
    return {image.getpixel((x, y))[:3] for x in range(width)}


def test_关闭铭牌时与只画行的结果逐像素一致():
    rows = rows_of(Light.WAITING, Light.SERVICE)
    lit = (True, False)
    expected = panel._render_rows(rows, lit, 340, panel.Config())
    assert panel.render_panel(rows, lit, 340, None, None).tobytes() == expected.tobytes()
    assert panel.panel_height(2, 340) == expected.height


def test_铭牌下方的行区域与无铭牌渲染逐像素一致():
    rows = rows_of(Light.BUSY)
    plain = panel.render_panel(rows, (True,), 340)
    with_plate = panel.render_panel(rows, (True,), 340, None, NORMAL)
    top = panel.balance_block_height(340)
    assert with_plate.size == (340, panel.panel_height(1, 340, True))
    assert with_plate.crop((0, top, 340, with_plate.height)).tobytes() == plain.tobytes()


def test_铭牌高度按宽度等比():
    assert panel.balance_plate_height(600) > panel.balance_plate_height(340)
    assert panel.panel_height(1, 340, True) - panel.panel_height(1, 340) == (
        panel.balance_block_height(340)
    )


@pytest.mark.parametrize(
    "tone,color",
    [("green", "#73f903"), ("orange", "#feda00"), ("red", "#fc0903")],
)
def test_三档进度条取色(tone, color):
    rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    view = BalanceView("x", 1.0, tone)
    image = panel.render_panel(rows_of(Light.IDLE), (True,), 340, None, view)
    near = [c for c in _bar_colors(image, 340) if all(abs(c[i] - rgb[i]) <= 8 for i in range(3))]
    assert near


def test_过期时文字比正常暗():
    def brightness(stale):
        view = BalanceView("$1.00 · 今日 $2.00/$300.00 · 1%", 0.0, "green", stale)
        image = panel.render_panel(rows_of(Light.IDLE), (True,), 340, None, view)
        plate_h = panel.balance_plate_height(340)
        crop = image.crop((20, 10, 320, round(plate_h * 0.55))).convert("RGB")
        return max(g for _r, g, _b in crop.getdata())

    assert brightness(True) < brightness(False)


@pytest.mark.parametrize("width", [180, 340, 600])
def test_各种铭牌状态渲染不抛异常(width):
    for view in (
        NORMAL,
        BalanceView("⚠ " + "网络不可达 " * 20, 0.0, "orange"),
        BalanceView("正在读取 CC-Switch…", 0.0, "green", True),
        BalanceView("", 1.0, "red"),
    ):
        panel.render_panel(rows_of(Light.IDLE), (True,), width, None, view)


# ---------- 总览区 + 行仪表盘 ----------

import hashlib  # noqa: E402
import json  # noqa: E402
from pathlib import Path  # noqa: E402

from tasklight import header  # noqa: E402
from tasklight.config import Config  # noqa: E402

BASELINE = json.loads(
    (Path(__file__).parent / "data" / "panel_baseline.json").read_text(encoding="utf-8")
)
BASE_ROWS = [
    ProjectRow("alpha", Light.WAITING),
    ProjectRow("busy-中文", Light.BUSY),
    ProjectRow("svc", Light.SERVICE),
    ProjectRow("bg", Light.BACKGROUND),
    ProjectRow("idle", Light.IDLE),
]
BASE_BALANCE = BalanceView("$1.00 · 今日 $2.00/$3.00 · 16%", 0.4, "orange")


def test_两个开关都关时与引入仪表盘之前逐像素一致():
    """基准哈希取自改动前的 render_panel（宽度×行数×亮灭×铭牌×底板共 48 组）。
    即使传了负载数据，只要开关关着就不能影响任何像素。"""
    perf = header.build_perf_view(None)
    for key, expected in BASELINE.items():
        width, count, lit, with_bal, cfg_name = key.split("-")
        cfg = Config(text_backplate=True) if cfg_name == "b" else Config()
        balance = BASE_BALANCE if with_bal == "1" else None
        image = panel.render_panel(
            BASE_ROWS[: int(count)], (bool(int(lit)),) * int(count), int(width), cfg, balance,
            perf=perf, show_header=False, show_gauges=False,
        )
        assert hashlib.sha256(image.tobytes()).hexdigest()[:16] == expected, key


def test_总览区计入面板高度():
    for width in (180, 340, 600):
        assert panel.panel_height(3, width, with_header=True) == (
            panel.panel_height(3, width) + panel.header_block_height(width)
        )
        both = panel.panel_height(3, width, True, True)
        assert both == panel.panel_height(3, width) + panel.balance_block_height(
            width
        ) + panel.header_block_height(width)


@pytest.mark.parametrize("width", [180, 340, 600])
@pytest.mark.parametrize("balance", [None, BASE_BALANCE])
def test_渲染尺寸等于_panel_height(width, balance):
    image = panel.render_panel(
        BASE_ROWS, (True,) * 5, width, balance=balance, show_header=True, show_gauges=True
    )
    assert image.size == (width, panel.panel_height(5, width, balance is not None, True))


def test_行没有负载数据时显示空表盘不报错():
    rows = [ProjectRow("a", Light.IDLE, key="e:/a"), ProjectRow("b", Light.BUSY, key="e:/b")]
    perf = header.PerfView(header.empty_cells(), {"e:/a": header.GaugeView(40, "850M")})
    image = panel.render_panel(rows, (True, True), 340, perf=perf, show_gauges=True)
    assert image.size == (340, panel.panel_height(2, 340))


def test_只开行仪表盘时灯整体右移():
    rows = [ProjectRow("a", Light.IDLE, key="k")]
    plain = panel.render_panel(rows, (True,), 340)
    with_gauge = panel.render_panel(rows, (True,), 340, show_gauges=True)
    assert plain.size == with_gauge.size
    assert plain.tobytes() != with_gauge.tobytes()
    light_h = panel._light_size(340)[1]
    # 最左边的圆盘区域有不透明像素，关着时那里是灯图自己的透明角
    assert with_gauge.getpixel((light_h // 2, light_h // 2))[3] > 200


def test_总览区在最上方且只占总览区高度():
    perf = header.build_perf_view(None)
    image = panel.render_panel(
        BASE_ROWS[:1], (True,), 340, perf=perf, show_header=True
    )
    rows_only = panel.render_panel(BASE_ROWS[:1], (True,), 340)
    top = panel.header_block_height(340)
    assert image.crop((0, top, 340, image.height)).tobytes() == rows_only.tobytes()
    assert image.getpixel((170, 3))[3] > 200  # 金属底板


def test_总览区无数据与有数据都能渲染():
    for perf in (header.build_perf_view(None), None):
        image = panel.render_panel(BASE_ROWS, (True,) * 5, 180, perf=perf, show_header=True)
        assert image.height == panel.panel_height(5, 180, with_header=True)


# ---------- 悬停命中区域 ----------

COMBOS = [(False, False), (True, False), (False, True), (True, True)]


@pytest.mark.parametrize("width", [180, 340, 600])
@pytest.mark.parametrize("with_balance, with_header", COMBOS)
@pytest.mark.parametrize("count", [1, 3, 5])
def test_命中区域落在面板内_互不重叠_数量正确(width, with_balance, with_header, count):
    regions = panel.hit_regions(count, width, with_balance, with_header)
    height = panel.panel_height(count, width, with_balance, with_header)
    kinds = [r.kind for r in regions]
    assert kinds.count(panel.KIND_ROW) == count
    assert kinds.count(panel.KIND_BALANCE) == int(with_balance)
    assert kinds.count(panel.KIND_GAUGE) == (5 if with_header else 0)
    for r in regions:
        x0, y0, x1, y1 = r.rect
        assert 0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height
    for i, a in enumerate(regions):
        for b in regions[i + 1:]:
            apart = a.rect[2] <= b.rect[0] or b.rect[2] <= a.rect[0] \
                or a.rect[3] <= b.rect[1] or b.rect[3] <= a.rect[1]
            assert apart, (a, b)


def test_行区域贴着面板底部_与渲染尺寸一致():
    width = 340
    regions = panel.hit_regions(3, width, True, True)
    last = [r for r in regions if r.kind == panel.KIND_ROW][-1]
    assert last.rect[3] == panel.panel_height(3, width, True, True)


def test_无会话占位行也有一个行区域():
    assert len(panel.hit_regions(0, 340)) == 1


def test_区域按坐标命中():
    regions = panel.hit_regions(2, 340, True, True)
    header_h = panel.header_block_height(340)
    assert panel.region_at(regions, 5, 5) is None  # 总览区左侧留白不属于任何一格
    pad_x, cell_w = header.column_span(340, 5)
    hit = panel.region_at(regions, round(pad_x + cell_w * 2.5), 10)
    assert (hit.kind, hit.index) == (panel.KIND_GAUGE, 2)
    hit = panel.region_at(regions, 100, header_h + 2)
    assert hit.kind == panel.KIND_BALANCE
    row_top = header_h + panel.balance_block_height(340) + panel.row_height(340)
    hit = panel.region_at(regions, 100, row_top + 1)
    assert (hit.kind, hit.index) == (panel.KIND_ROW, 1)
    assert panel.region_at(regions, 100, panel.panel_height(2, 340, True, True)) is None


# ---------- 长名字加宽画布 ----------

LONG = ProjectRow("一个特别长的会话标题-用来测试完整显示-" * 3, Light.BUSY)


def test_短名字不加宽():
    assert panel.panel_width(rows_of(Light.IDLE), 340) == 340


def test_长名字按全文宽度加宽且画布同宽():
    from PIL import ImageDraw

    width = panel.panel_width([LONG], 340)
    assert width > 340
    image = panel.render_panel([LONG], (True,), 340)
    assert image.size == (width, panel.panel_height(1, 340))
    font = panel._load_font(max(panel.MIN_FONT_SIZE, round(340 * panel.FONT_SIZE_RATIO)))
    text_len = ImageDraw.Draw(image).textlength(LONG.name, font=font)
    assert width >= panel._text_x(340, False) + text_len


def test_长名字右侧真的画了字而不是省略号留白():
    image = panel.render_panel([LONG], (True,), 340)
    tail = image.crop((image.width - 40, 0, image.width, image.height))
    assert max(tail.split()[3].getdata()) > 200


def test_开行仪表盘或底板时需要更宽():
    from tasklight.config import Config

    plain = panel.panel_width([LONG], 340)
    assert panel.panel_width([LONG], 340, with_gauges=True) > plain
    assert panel.panel_width([LONG], 340, Config(text_backplate=True)) > plain


def test_加宽后铭牌和总览区宽度不变_行区域铺满整宽():
    image = panel.render_panel(
        [LONG], (True,), 340, None, BASE_BALANCE, show_header=True
    )
    outer = panel.panel_width([LONG], 340)
    assert image.width == outer
    regions = panel.hit_regions(1, 340, True, True, outer_width=outer)
    by_kind = {r.kind: r for r in regions}
    assert by_kind[panel.KIND_BALANCE].rect[2] == 340
    assert by_kind[panel.KIND_ROW].rect[2] == outer
