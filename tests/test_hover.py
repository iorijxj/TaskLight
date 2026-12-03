from tasklight import header, popup
from tasklight.header import GaugeView, HeaderCell
from tasklight.hover import balance_tip, gauge_tip, row_tip
from tasklight.metrics import Gauge, MetricsSnapshot, SystemLoad
from tasklight.state import Light, ProjectRow


def test_总览格含数值_最高进程_前三名():
    cell = HeaderCell(
        "CPU", "node.exe", GaugeView(23, "23%"),
        (("node.exe", "12.3%"), ("chrome.exe", "5.0%"), ("python.exe", "1.1%")),
    )
    tip = gauge_tip(cell)
    assert tip.title == "CPU  23%"
    assert tip.lines == (
        "占用最高：node.exe", "前 3 名",
        "  node.exe  12.3%", "  chrome.exe  5.0%", "  python.exe  1.1%",
    )


def test_总览格榜单不足三名时按实际数量():
    cell = HeaderCell("GPU", "g.exe", GaugeView(90, "90%"), (("g.exe", "90%"),))
    assert "前 1 名" in gauge_tip(cell).lines


def test_网络格无榜单只显示最高项():
    cell = HeaderCell("网络", "—", GaugeView(3, "12.5M"), ())
    assert gauge_tip(cell).lines == ("占用最高：—",)


def test_总览格没数据():
    cell = HeaderCell("CPU", "", header.EMPTY_GAUGE)
    assert gauge_tip(cell).lines == ("暂无数据",)


ROW = ProjectRow(
    "我的名", Light.BACKGROUND, key="abcdef12-3456", cwd="E:\\Github\\X",
    title="自动标题", custom="我的名", bg_count=2, svc_count=1,
)


def test_行详情字段齐全():
    tip = row_tip(ROW, GaugeView(12, "1.2G"))
    assert tip.title == "我的名"
    assert tip.lines == (
        "会话标题：自动标题",
        "项目：E:\\Github\\X",
        "状态：后台运行",
        "后台任务 2 · 常驻服务 1",
        "CPU 12% · 内存 1.2G",
        "会话：abcdef12",
    )
    assert tip.hint == "双击可改名"


def test_标题与显示名相同时不重复显示():
    row = ProjectRow("同名", Light.IDLE, key="k", cwd="E:\\x", title="同名")
    assert not any(line.startswith("会话标题") for line in row_tip(row, None).lines)


def test_行没有进程数据():
    assert "进程：暂无数据" in row_tip(ROW, None).lines
    assert "进程：暂无数据" in row_tip(ROW, header.EMPTY_GAUGE).lines


def test_行无_cwd_显示未知():
    row = ProjectRow("x", Light.IDLE, key="k")
    assert "项目：(未知)" in row_tip(row, None).lines


def test_余额浮窗按行拆分明细():
    assert balance_tip("a\nb").lines == ("a", "b")


def test_榜单不参与_HeaderCell_相等比较():
    """榜单带小数，若参与比较，widget 会每次采样都白重绘整张面板。"""
    a = HeaderCell("CPU", "x", GaugeView(1, "1%"), (("x", "1.1%"),))
    b = HeaderCell("CPU", "x", GaugeView(1, "1%"), (("x", "1.4%"),))
    assert a == b


def test_榜单从快照带进总览格():
    g = lambda tops: Gauge(10.0, "10%", "p.exe", False, tops)  # noqa: E731
    system = SystemLoad(g((("p.exe", "9.9%"),)), g(()), g(()), g(()), g(()))
    view = header.build_perf_view(MetricsSnapshot(system))
    assert view.cells[0].tops == (("p.exe", "9.9%"),)


# ---------- 浮窗定位 ----------

FHD = (0, 0, 1920, 1080)
# 用户的副屏：主屏在 x 0–2560，TaskLight 放在右边这块
SECOND = (2560, 0, 5120, 1440)


def test_默认出现在鼠标右下方():
    assert popup.place_near(100, 100, 50, 30, FHD) == (116, 116)


def test_右侧放不下翻到左侧():
    x, y = popup.place_near(1900, 100, 200, 30, FHD)
    assert x == 1900 - popup.OFFSET - 200 and y == 116


def test_下方放不下翻到上方():
    x, y = popup.place_near(100, 1070, 50, 60, FHD)
    assert y == 1070 - popup.OFFSET - 60


def test_两个方向都放不下仍夹在屏幕内():
    x, y = popup.place_near(5, 5, 400, 400, (0, 0, 300, 300))
    assert (x, y) == (0, 0)


def test_副屏上留在鼠标所在的显示器():
    """以前按主屏宽度夹取，副屏上的改名框会被拉回主屏右边缘。"""
    assert popup.place_near(4084, 500, 200, 100, SECOND) == (4100, 516)


def test_副屏右缘放不下翻到左侧仍在副屏():
    x, _y = popup.place_near(5100, 500, 200, 100, SECOND)
    assert x == 5100 - popup.OFFSET - 200


def test_副屏左缘夹在副屏内而不是夹到零():
    x, _y = popup.place_near(2565, 500, 400, 100, (2560, 0, 2900, 1440))
    assert x == 2560
