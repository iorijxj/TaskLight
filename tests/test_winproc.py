import pytest

from tasklight import winproc
from tasklight.state import SESSION_BUSY, Slot
from tasklight.winproc import ProcRow, any_claude_alive, partition_by_claude, snapshot


def table(rows):
    return {r.pid: r for r in rows}


def test_检测到claude存活():
    t = table([
        ProcRow(pid=10, ppid=1, name="claude.exe"),
        ProcRow(pid=20, ppid=10, name="cmd.exe"),
    ])
    assert any_claude_alive(t) is True


def test_没有claude时为假():
    t = table([ProcRow(pid=1, ppid=0, name="explorer.exe")])
    assert any_claude_alive(t) is False


def test_空进程表为假():
    assert any_claude_alive({}) is False


def test_真实快照能拿到当前进程():
    import os

    t = snapshot()
    assert os.getpid() in t
    assert t[os.getpid()].name.endswith(".exe")


def slot(sid, pid):
    return Slot(session_id=sid, state=SESSION_BUSY, cwd="E:\p", bg_count=0, updated_at=0.0, claude_pid=pid)


def ids(slots):
    return [s.session_id for s in slots]


def test_pid存活且是claude则保留():
    t = table([ProcRow(10, 1, "claude.exe"), ProcRow(11, 1, "claude.exe")])
    alive, dead = partition_by_claude([slot("a", 10), slot("b", 11)], t)
    assert (ids(alive), ids(dead)) == (["a", "b"], [])


def test_pid不在进程表则判死():
    t = table([ProcRow(10, 1, "claude.exe")])
    alive, dead = partition_by_claude([slot("a", 10), slot("b", 99)], t)
    assert (ids(alive), ids(dead)) == (["a"], ["b"])


def test_pid被复用成别的进程则判死():
    t = table([ProcRow(10, 1, "claude.exe"), ProcRow(11, 1, "chrome.exe")])
    alive, dead = partition_by_claude([slot("a", 10), slot("b", 11)], t)
    assert (ids(alive), ids(dead)) == (["a"], ["b"])


def test_旧槽位没有pid时维持原行为():
    t = table([ProcRow(10, 1, "claude.exe")])
    alive, dead = partition_by_claude([slot("old", 0)], t)
    assert (ids(alive), ids(dead)) == (["old"], [])


def test_一个claude都没有时全部判死():
    t = table([ProcRow(1, 0, "explorer.exe")])
    alive, dead = partition_by_claude([slot("a", 10), slot("old", 0)], t)
    assert (ids(alive), ids(dead)) == ([], ["a", "old"])


def test_npm版的claude_pid指向node时仍判存活():
    """npm 安装的 Claude Code，CLAUDE_PID 是 node.exe 而不是 claude.exe。"""
    t = table([ProcRow(10, 1, "claude.exe"), ProcRow(11, 1, "node.exe")])
    alive, dead = partition_by_claude([slot("a", 10), slot("b", 11)], t)
    assert (ids(alive), ids(dead)) == (["a", "b"], [])


def test_只有node时整机仍不算有claude会话():
    t = table([ProcRow(11, 1, "node.exe")])
    assert any_claude_alive(t) is False


class _FakeShcore:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def SetProcessDpiAwareness(self, level):
        self.calls.append(level)
        return self.result


class _FakeUser32:
    def __init__(self, dpi):
        self.dpi = dpi

    def GetDpiForSystem(self):
        return self.dpi


def test_开启系统级DPI感知():
    shcore = _FakeShcore(0)
    assert winproc.enable_dpi_awareness(shcore) is True
    assert shcore.calls == [winproc.PROCESS_SYSTEM_DPI_AWARE]


def test_DPI感知已被设置过也算成功():
    assert winproc.enable_dpi_awareness(_FakeShcore(winproc.E_ACCESSDENIED)) is True


def test_DPI感知设置失败():
    assert winproc.enable_dpi_awareness(_FakeShcore(-1)) is False


@pytest.mark.parametrize("dpi, scale", [(96, 1.0), (120, 1.25), (144, 1.5), (0, 1.0)])
def test_系统缩放系数(dpi, scale):
    assert winproc.dpi_scale(_FakeUser32(dpi)) == scale


class _FakeMonitorUser32:
    """MonitorFromPoint 记下点；GetMonitorInfoW 回填给定的工作区。"""

    def __init__(self, work, monitor=7):
        self.work, self.monitor, self.points = work, monitor, []

    def MonitorFromPoint(self, point, flags):
        self.points.append((point.x, point.y, flags))
        return self.monitor

    def GetMonitorInfoW(self, monitor, info_ptr):
        info = info_ptr._obj
        info.rcWork.left, info.rcWork.top, info.rcWork.right, info.rcWork.bottom = self.work
        return 1


def test_取鼠标所在显示器的工作区():
    user32 = _FakeMonitorUser32((2560, 0, 5120, 1400))
    assert winproc.monitor_work_area(4084, 500, user32) == (2560, 0, 5120, 1400)
    assert user32.points == [(4084, 500, winproc.MONITOR_DEFAULTTONEAREST)]


def test_取不到显示器返回_None():
    assert winproc.monitor_work_area(0, 0, _FakeMonitorUser32((0, 0, 1, 1), monitor=0)) is None


def test_点在显示器上():
    user32 = _FakeMonitorUser32((0, 0, 1, 1))
    assert winproc.point_on_monitor(4084, 500, user32) is True
    assert user32.points == [(4084, 500, winproc.MONITOR_DEFAULTTONULL)]


def test_点不在任何显示器上():
    assert winproc.point_on_monitor(-9999, 0, _FakeMonitorUser32((0, 0, 1, 1), monitor=0)) is False


def test_整机只有node时npm版会话按pid判存活():
    """npm 安装的 Claude Code 整机没有 claude.exe：以前会每 2 秒把全部槽位清空。"""
    t = table([ProcRow(11, 1, "node.exe")])
    alive, dead = partition_by_claude([slot("a", 11), slot("old", 0)], t)
    assert (ids(alive), ids(dead)) == (["a"], ["old"])
