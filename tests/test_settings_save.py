"""设置改动的落盘时机。拖一次滑块会触发约 200 次回调，每次都写盘的话
就是 200 次 mkdir+write+replace（实测约 250ms 同步 I/O）压在 GUI 线程上。"""
import main
from tasklight.config import Config
from tasklight.state import Slot


class FakeRoot:
    def __init__(self):
        self.jobs: dict[int, tuple[int, callable]] = {}
        self.cancelled: list[int] = []
        self.destroyed = False
        self._seq = 0

    def after(self, delay_ms, callback):
        self._seq += 1
        self.jobs[self._seq] = (delay_ms, callback)
        return self._seq

    def after_cancel(self, job):
        self.cancelled.append(job)
        self.jobs.pop(job, None)

    def destroy(self):
        self.destroyed = True

    def fire(self):
        """时间到，跑完所有待执行的回调。"""
        for job, (_delay, callback) in list(self.jobs.items()):
            self.jobs.pop(job, None)
            callback()


class Recorder:
    def __init__(self):
        self.saved = []

    def set_config(self, config):
        pass

    def stop(self):
        pass

    def close(self):
        pass


class FakePoller:
    """绝不让测试起真线程去读 ~/.cc-switch。"""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.started = self.stopped = self.refreshed = False
        self.latest = None

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def refresh_now(self):
        self.refreshed = True


class FakeSampler:
    """绝不让测试起真线程去扫进程表 / 读 PDH。"""

    def __init__(self, sources):
        self.started = self.stopped = False
        self.latest = None
        self.targets = None

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def set_targets(self, targets):
        self.targets = targets


def make_app(monkeypatch):
    monkeypatch.setattr(main, "BalancePoller", FakePoller)
    monkeypatch.setattr(main, "MetricsSampler", FakeSampler)
    app = main.App.__new__(main.App)
    app._poller = None
    app._sampler = None
    app._root = FakeRoot()
    app._widget = Recorder()
    app._tray = Recorder()
    app._config = Config()
    app._save_job = None
    app._saved_refresh = app._config.balance_refresh_seconds
    saved = []
    monkeypatch.setattr(main.config_module, "save", lambda _root, cfg: saved.append(cfg))
    return app, saved


def test_拖动过程中不落盘(monkeypatch):
    app, saved = make_app(monkeypatch)
    for ms in range(100, 300):
        app._apply_config(Config(blink_normal_ms=ms))
    assert saved == []


def test_停下后只写一次且是最后的值(monkeypatch):
    app, saved = make_app(monkeypatch)
    for ms in range(100, 300):
        app._apply_config(Config(blink_normal_ms=ms))
    app._root.fire()
    assert len(saved) == 1
    assert saved[0].blink_normal_ms == 299


def test_每次改动重排而不是堆积定时器(monkeypatch):
    app, saved = make_app(monkeypatch)
    for ms in (200, 300, 400):
        app._apply_config(Config(blink_normal_ms=ms))
    assert len(app._root.jobs) == 1
    assert len(app._root.cancelled) == 2


def test_改动立刻反映到界面(monkeypatch):
    """落盘可以等，预览不能等。"""
    app, _ = make_app(monkeypatch)
    applied = []
    app._widget.set_config = applied.append
    app._apply_config(Config(blink_normal_ms=250))
    assert applied[-1].blink_normal_ms == 250


def test_退出时补写未落盘的改动(monkeypatch):
    app, saved = make_app(monkeypatch)
    app._apply_config(Config(blink_normal_ms=250))
    app.quit()
    assert [c.blink_normal_ms for c in saved] == [250]
    assert app._root.destroyed


def test_没有待写改动时退出不多写(monkeypatch):
    app, saved = make_app(monkeypatch)
    app._apply_config(Config(blink_normal_ms=250))
    app._root.fire()
    app.quit()
    assert len(saved) == 1


# ---------- 余额 ----------


def test_关闭再打开铭牌会停掉并新建轮询线程(monkeypatch):
    app, _ = make_app(monkeypatch)
    app._sync_poller()
    first = app._poller
    assert first.started
    app._apply_config(Config(show_balance=False))
    assert first.stopped and app._poller is None
    app._apply_config(Config(show_balance=True))
    assert app._poller is not first and app._poller.started


def test_刷新间隔改动落盘后立即刷新一次(monkeypatch):
    app, _ = make_app(monkeypatch)
    app._sync_poller()
    for sec in range(10, 40):
        app._apply_config(Config(balance_refresh_seconds=sec))
    assert not app._poller.refreshed  # 拖动中不连发请求
    app._root.fire()
    assert app._poller.refreshed


def test_刷新间隔没变时落盘不触发刷新(monkeypatch):
    app, _ = make_app(monkeypatch)
    app._sync_poller()
    app._apply_config(Config(blink_normal_ms=500))
    app._root.fire()
    assert not app._poller.refreshed


def test_轮询间隔读当前配置(monkeypatch):
    app, _ = make_app(monkeypatch)
    app._sync_poller()
    app._apply_config(Config(balance_refresh_seconds=77))
    assert app._poller.kwargs["get_interval"]() == 77


def test_立即刷新回到主线程再触发(monkeypatch):
    app, _ = make_app(monkeypatch)
    app._sync_poller()
    app._refresh_balance()
    assert not app._poller.refreshed
    app._root.fire()
    assert app._poller.refreshed


def test_明细弹窗经_after_回主线程(monkeypatch):
    app, _ = make_app(monkeypatch)
    shown = []
    monkeypatch.setattr(main.messagebox, "showinfo", lambda title, text: shown.append(text))
    app._show_balance_details()
    assert shown == []
    app._root.fire()
    assert shown == ["暂无数据"]


def test_退出时停轮询(monkeypatch):
    app, _ = make_app(monkeypatch)
    app._sync_poller()
    poller = app._poller
    app.quit()
    assert poller.stopped


def test_启动迁移只在有变化时落盘(tmp_path):
    import json

    legacy = tmp_path / "legacy.json"
    legacy.write_text(
        json.dumps({"dailyLimitUsd": 1000.0, "refreshSeconds": 45, "extraTokens": ["k"]}),
        encoding="utf-8",
    )
    root = tmp_path / "root"
    config = main.load_config_migrated(root, legacy)
    assert config.balance_daily_limit_usd == 1000.0 and config.balance_refresh_seconds == 45
    saved = json.loads((root / "config.json").read_text(encoding="utf-8"))
    assert saved["balance_daily_limit_usd"] == 1000.0
    assert "extraTokens" not in saved
    mtime = (root / "config.json").stat().st_mtime_ns
    main.load_config_migrated(root, legacy)
    assert (root / "config.json").stat().st_mtime_ns == mtime


def test_两个仪表盘开关都关才停采样线程_再开新建(monkeypatch):
    app, _ = make_app(monkeypatch)
    app._apply_config(Config())
    first = app._sampler
    assert first.started
    app._apply_config(Config(show_system_header=False))  # 还有一个开着
    assert app._sampler is first and not first.stopped
    app._apply_config(Config(show_system_header=False, show_row_gauges=False))
    assert first.stopped and app._sampler is None
    app._apply_config(Config(show_row_gauges=False))
    assert app._sampler is not first and app._sampler.started


def test_tick_把槽位的_claude_pid_交给采样线程且跳过_0(monkeypatch):
    app, _ = make_app(monkeypatch)
    app._apply_config(Config())
    slots = [
        Slot("a", "busy", "E:/Proj", 0, 0.0, claude_pid=7),
        Slot("b", "idle", "E:/Other", 0, 0.0),
    ]
    view = app._perf_view(slots)
    assert app._sampler.targets == {"a": [7]}
    assert view is not None and all(c.gauge.pct is None for c in view.cells)


def test_关掉仪表盘后不产生性能视图(monkeypatch):
    app, _ = make_app(monkeypatch)
    assert app._perf_view([]) is None


def test_退出时停采样线程(monkeypatch):
    app, _ = make_app(monkeypatch)
    app._apply_config(Config())
    sampler = app._sampler
    app._tray.stop = lambda: None
    app.quit()
    assert sampler.stopped


def test_刷新抛异常也会排下一轮_tick(monkeypatch):
    """names.json 被占用之类的写盘失败不能让 400ms 刷新循环永久停掉 —— 那样灯色
    会冻结，而闪烁还在跑，肉眼看不出来。"""
    app, _ = make_app(monkeypatch)

    def boom():
        raise PermissionError("names.json 被占用")

    app._refresh = boom
    try:
        app._tick()
    except PermissionError:
        pass
    assert [d for d, _cb in app._root.jobs.values()] == [main.TICK_MS]
