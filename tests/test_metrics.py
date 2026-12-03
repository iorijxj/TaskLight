import time
from types import SimpleNamespace

from tasklight import metrics
from tasklight.metrics import (
    MetricsSampler, ProcRate, ProcSample, Sources, pick_link_mbps,
    proc_rates, project_loads, system_load,
)
from tasklight.pdh import DiskSample, GpuSample


def P(pid, ppid, name="x.exe", cpu=0.0, rss=0, io=0):
    return ProcSample(pid, ppid, name, cpu, rss, io)


def table(*procs):
    return {p.pid: p for p in procs}


def test_proc_rates_scales_by_cores():
    prev = table(P(1, 0, cpu=10.0, io=0))
    cur = table(P(1, 0, cpu=12.0, io=2000))
    r = proc_rates(prev, cur, dt=2.0, cores=4)[1]
    assert r.cpu_pct == 2.0 / (2.0 * 4) * 100
    assert r.io_rate == 1000


def test_proc_rates_new_vanished_and_reused_pid_never_negative():
    prev = table(P(1, 0, cpu=10.0), P(2, 0, cpu=50.0, name="a.exe"))
    cur = table(P(2, 0, cpu=1.0, name="b.exe"), P(3, 0, cpu=5.0))
    r = proc_rates(prev, cur, 2.0, 4)
    assert set(r) == {2, 3}
    assert r[2] == ProcRate(0.0, 0.0)
    assert r[3] == ProcRate(0.0, 0.0)


def test_proc_rates_cpu_time_decrease_with_same_name_is_zero():
    r = proc_rates(table(P(1, 0, cpu=9.0)), table(P(1, 0, cpu=3.0)), 2.0, 2)
    assert r[1].cpu_pct == 0.0


def test_project_loads_sums_three_level_tree():
    t = table(P(10, 1, rss=100), P(11, 10, rss=10), P(12, 11, rss=1), P(99, 1, rss=999))
    rates = {10: ProcRate(1, 0), 11: ProcRate(2, 0), 12: ProcRate(3, 0), 99: ProcRate(50, 0)}
    out = project_loads({"a": [10]}, t, rates)
    assert out["a"].cpu_pct == 6
    assert out["a"].mem_bytes == 111


def test_project_loads_two_projects_do_not_mix():
    t = table(P(10, 1, rss=1), P(11, 10, rss=2), P(20, 1, rss=100), P(21, 20, rss=200))
    rates = {pid: ProcRate(1, 0) for pid in t}
    out = project_loads({"a": [10], "b": [20]}, t, rates)
    assert out["a"].mem_bytes == 3
    assert out["b"].mem_bytes == 300


def test_project_loads_skips_zero_and_missing_pids():
    t = table(P(10, 1, rss=5))
    out = project_loads({"a": [0, 555], "b": [10, 555]}, t, {10: ProcRate(1, 0)})
    assert out["a"].mem_bytes == 0
    assert out["b"].mem_bytes == 5


def test_project_loads_survives_ppid_cycle():
    t = table(P(10, 12, rss=1), P(11, 10, rss=2), P(12, 11, rss=4), P(13, 13, rss=8))
    rates = {pid: ProcRate(1, 0) for pid in t}
    out = project_loads({"a": [10], "b": [13]}, t, rates)
    assert out["a"].mem_bytes == 7
    assert out["b"].mem_bytes == 8


def _sys(**over):
    t = table(
        P(0, 0, name="System Idle Process", cpu=0, rss=0),
        P(1, 0, name="busy.exe", rss=10), P(2, 0, name="fat.exe", rss=999),
        P(3, 0, name="writer.exe", rss=1), P(4, 0, name="gpu.exe", rss=1),
    )
    rates = {0: ProcRate(900, 0), 1: ProcRate(30, 5), 2: ProcRate(1, 0),
             3: ProcRate(0, 5000), 4: ProcRate(0, 0)}
    args = dict(
        table=t, rates=rates, cpu_pct=40, mem_pct=85,
        disks=[DiskSample("C:", 88, 0.03), DiskSample("D:", 10, 0)],
        net_bytes_per_sec=12_500_000, link_mbps=1000, gpu=GpuSample(20, 4),
    )
    args.update(over)
    return system_load(**args)


def test_system_load_top_names_and_alarms():
    s = _sys()
    assert s.cpu.top == "busy.exe" and not s.cpu.alarm
    assert s.mem.top == "fat.exe" and s.mem.alarm
    assert s.disk.top == "writer.exe" and s.disk.text == "C:"
    assert s.gpu.top == "gpu.exe"
    assert s.net.top == "—"


def test_disk_alarm_needs_queue_length():
    assert not _sys().disk.alarm  # 88% 但队列 0.03，NVMe 误报
    s = _sys(disks=[DiskSample("C:", 88, 1.5)])
    assert s.disk.alarm


def test_net_gauge_percent_and_text():
    s = _sys(net_bytes_per_sec=12_500_000)  # 100 Mbps / 1000 Mbps
    assert round(s.net.pct) == 10
    assert s.net.text == "12.5M/s"


def test_empty_sources_degrade_gracefully():
    s = _sys(disks=[], gpu=GpuSample(0, None))
    assert s.disk.pct == 0 and not s.disk.alarm
    assert s.gpu.top == "—"


def test_pick_link_mbps_filters_virtual_and_down():
    st = lambda up, sp: SimpleNamespace(isup=up, speed=sp)
    stats = {
        "Loopback Pseudo-Interface 1": st(True, 1073),
        "vEthernet (WSL)": st(True, 4294),
        "Wi-Fi": st(False, 866),
        "Ethernet": st(True, 1000),
        "Zero": st(True, 0),
    }
    assert pick_link_mbps(stats) == 1000
    assert pick_link_mbps({}) == 1000


def _fake_sources(proc_table=None):
    t = table(P(10, 1, rss=100, cpu=1.0))
    return Sources(
        proc_table=proc_table or (lambda: t),
        cpu_percent=lambda: 10.0, mem_percent=lambda: 20.0,
        net_bytes=lambda: 0, link_mbps=lambda: 1000.0,
        disks=lambda: [], gpu=lambda: GpuSample(0, None), cores=4,
    )


def test_sampler_construction_does_not_block():
    def slow():
        time.sleep(1)
        return {}
    start = time.perf_counter()
    s = MetricsSampler(_fake_sources(slow), interval=0.05)
    assert time.perf_counter() - start < 0.05
    assert s.latest is None


def test_sampler_produces_snapshot_and_stops_quickly():
    s = MetricsSampler(_fake_sources(), interval=0.05)
    s.set_targets({"proj": [10]})
    s.start()
    deadline = time.time() + 2
    while s.latest is None and time.time() < deadline:
        time.sleep(0.01)
    assert s.latest is not None
    assert s.latest.projects["proj"].mem_bytes == 100
    t0 = time.time()
    s.stop()
    s.join(2)
    assert not s.is_alive()
    assert time.time() - t0 < 2


def test_sampler_survives_source_exception():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return {}
    s = MetricsSampler(_fake_sources(flaky), interval=0.02)
    s.start()
    deadline = time.time() + 2
    while s.latest is None and time.time() < deadline:
        time.sleep(0.01)
    s.stop()
    s.join(2)
    assert s.latest is not None


def test_pick_link_mbps_ignores_unknown_speed_sentinel():
    # 实测：VPN 虚拟网卡「Meta」报 4294（2^32-1 bps 折成 Mbps，Windows 的「速率未知」），
    # 不排除会让网络格的满刻度变成 4.3G，真实千兆网卡跑满也只显示 23%
    stats = {
        "以太网": SimpleNamespace(isup=True, speed=1000),
        "Meta": SimpleNamespace(isup=True, speed=4294),
    }
    assert pick_link_mbps(stats) == 1000


def test_default_sources_does_not_block_on_slow_pdh(monkeypatch):
    # 实测：整机 CPU 99% 时 PdhOpenQuery + 首次 Collect 要 32 秒，不能拖住 CPU/内存/行仪表盘
    import threading

    from tasklight import metrics, pdh

    release = threading.Event()
    monkeypatch.setattr(pdh, "open_default", lambda: release.wait(5) and None)
    started = time.perf_counter()
    src = metrics.default_sources()
    assert time.perf_counter() - started < 0.5
    assert src.disks() == []
    assert src.gpu().util_pct == 0
    release.set()


def test_cpu_前三名按占用降序_零占用不上榜():
    s = _sys()
    # System Idle Process（pid 0）不参与；busy 30% 之外只有 fat 1%，其余为 0
    assert s.cpu.tops == (("busy.exe", "30.0%"), ("fat.exe", "1.0%"))
    assert s.cpu.tops[0][0] == s.cpu.top


def test_内存榜单数值带单位():
    gb, mb = 1024 ** 3, 1024 ** 2
    t = table(P(1, 0, name="a.exe", rss=3 * gb), P(2, 0, name="b.exe", rss=300 * mb),
              P(3, 0, name="c.exe", rss=200 * mb), P(4, 0, name="d.exe", rss=100 * mb))
    s = _sys(table=t, rates={})
    assert s.mem.tops == (("a.exe", "3.0G"), ("b.exe", "300M"), ("c.exe", "200M"))


def test_磁盘榜单带速率单位():
    s = _sys()
    assert s.disk.tops[0][0] == "writer.exe" and s.disk.tops[0][1].endswith("/s")


def test_gpu_至多一项_网络为空():
    s = _sys()
    assert s.gpu.tops == (("gpu.exe", "20%"),)
    assert s.net.tops == ()
    assert _sys(gpu=GpuSample(0, None)).gpu.tops == ()


def test_sampler_停止时关闭数据源():
    """反复开关性能面板时，每次都会新开一个 PDH query；不关就一直泄漏句柄。"""
    closed = []
    src = _fake_sources()
    src = Sources(**{**src.__dict__, "close": lambda: closed.append(True)})
    s = MetricsSampler(src, interval=0.02)
    s.start()
    s.stop()
    s.join(2)
    assert closed == [True]
