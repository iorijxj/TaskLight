"""设置改动的落盘时机。拖一次滑块会触发约 200 次回调，每次都写盘的话
就是 200 次 mkdir+write+replace（实测约 250ms 同步 I/O）压在 GUI 线程上。"""
import main
from tasklight.config import Config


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


def make_app(monkeypatch):
    app = main.App.__new__(main.App)
    app._root = FakeRoot()
    app._widget = Recorder()
    app._tray = Recorder()
    app._config = Config()
    app._save_job = None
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
