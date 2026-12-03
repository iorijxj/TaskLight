"""总览区与行仪表盘的 view 构造：量化、空数据、口径文字。"""
from tasklight import header
from tasklight.metrics import Gauge, MetricsSnapshot, ProjectLoad, SystemLoad

GB = 1024 ** 3
MB = 1024 ** 2


def system(disk=None):
    return SystemLoad(
        cpu=Gauge(12.4, "12%", "python.exe", False),
        mem=Gauge(61.5, "62%", "chrome.exe", False),
        disk=disk or Gauge(88.0, "C:", "writer.exe", False),
        net=Gauge(3.0, "12.5M/s", "—", False),
        gpu=Gauge(0.0, "0%", "—", False),
    )


def test_内存文字按_10M_和_0_1G_量化():
    assert header.mem_text(850 * MB) == "850M"
    assert header.mem_text(854 * MB) == "850M"
    assert header.mem_text(int(1.24 * GB)) == "1.2G"
    assert header.mem_text(1 * GB) == "1.0G"


def test_没有数据的行显示空表盘():
    assert header.row_view(None) == header.EMPTY_GAUGE
    assert header.row_view(ProjectLoad(0.0, 0)) == header.EMPTY_GAUGE


def test_行视图量化百分比():
    view = header.row_view(ProjectLoad(4.4, 850 * MB))
    assert (view.pct, view.text) == (4, "850M")


def test_快照还没出结果时五格全是空表盘():
    view = header.build_perf_view(None)
    assert [c.label for c in view.cells] == ["CPU", "内存", "磁盘", "网络", "GPU"]
    assert all(c.gauge == header.EMPTY_GAUGE for c in view.cells)


def test_各格口径文字():
    snap = MetricsSnapshot(system(), {"e:/a": ProjectLoad(2.0, 300 * MB)})
    cells = {c.label: c for c in header.build_perf_view(snap).cells}
    assert cells["CPU"].gauge.text == "12%" and cells["CPU"].top == "python.exe"
    assert cells["磁盘 C:"].gauge.pct == 88 and cells["磁盘 C:"].gauge.text == "88%"
    assert cells["网络"].gauge.text == "12.5M" and cells["网络"].top == "—"
    assert header.build_perf_view(snap).rows["e:/a"].text == "300M"


def test_磁盘告警标志原样带到视图():
    snap = MetricsSnapshot(system(Gauge(88.0, "C:", "w.exe", True)))
    disk = header.build_perf_view(snap).cells[2]
    assert disk.gauge.alarm is True


def test_没有磁盘数据时磁盘格为空():
    snap = MetricsSnapshot(system(Gauge(0.0, "—", "—", False)))
    disk = header.build_perf_view(snap).cells[2]
    assert disk.label == "磁盘" and disk.gauge == header.EMPTY_GAUGE


def test_量化后相同的两次快照视图相等():
    a = MetricsSnapshot(system(), {"k": ProjectLoad(4.1, 851 * MB)})
    b = MetricsSnapshot(system(), {"k": ProjectLoad(3.9, 849 * MB)})
    assert header.build_perf_view(a) == header.build_perf_view(b)
