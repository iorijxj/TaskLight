"""性能采样与聚合。纯函数层 + 后台采样线程。

采样线程绝不碰 tkinter：只产出不可变的 MetricsSnapshot，主线程读 `latest`
（引用替换是原子的）。psutil.process_iter 冷启动约 6 秒，所以必须在线程里做。
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from .pdh import DiskSample, GpuSample

log = logging.getLogger(__name__)

SAMPLE_INTERVAL = 2.0
ALARM_PCT = 80.0
DISK_ALARM_QUEUE = 1.0
DEFAULT_LINK_MBPS = 1000.0
UNKNOWN_LINK_MBPS = 4294
NO_TOP = "—"
TOP_N = 3
_IGNORED_NAMES = {"system idle process"}


@dataclass(frozen=True)
class ProcSample:
    pid: int
    ppid: int
    name: str
    cpu_time: float  # user+system 累计秒
    rss: int
    io_bytes: int    # read+write 累计字节


@dataclass(frozen=True)
class ProcRate:
    cpu_pct: float   # 按整机折算
    io_rate: float   # 字节/秒


@dataclass(frozen=True)
class ProjectLoad:
    cpu_pct: float
    mem_bytes: int


@dataclass(frozen=True)
class Gauge:
    pct: float
    text: str
    top: str
    alarm: bool
    tops: tuple[tuple[str, str], ...] = ()  # 悬停详情用：前 N 名 (进程名, 数值文本)


@dataclass(frozen=True)
class SystemLoad:
    cpu: Gauge
    mem: Gauge
    disk: Gauge
    net: Gauge
    gpu: Gauge


@dataclass(frozen=True)
class MetricsSnapshot:
    system: SystemLoad
    projects: dict[str, ProjectLoad] = field(default_factory=dict)


# ---------- 进程速率 ----------

def proc_rates(
    prev: dict[int, ProcSample], cur: dict[int, ProcSample], dt: float, cores: int
) -> dict[int, ProcRate]:
    """两次快照求各进程 CPU% 与 IO 速率。只在 cur 出现、或累计值变小
    （pid 被复用）的进程按 0 处理，保证不出负数。"""
    if dt <= 0 or cores <= 0:
        return {pid: ProcRate(0.0, 0.0) for pid in cur}
    rates = {}
    for pid, now in cur.items():
        old = prev.get(pid)
        if old is None or now.cpu_time < old.cpu_time or now.name != old.name:
            rates[pid] = ProcRate(0.0, 0.0)
            continue
        cpu = (now.cpu_time - old.cpu_time) / (dt * cores) * 100
        io = max(0, now.io_bytes - old.io_bytes) / dt
        rates[pid] = ProcRate(max(0.0, cpu), io)
    return rates


# ---------- 项目负载 ----------

def _subtree(root: int, children: dict[int, list[int]]) -> set[int]:
    # visited 防 ppid 成环（已退出进程的 pid 被复用后可能指回自己的后代）
    seen = {root}
    stack = [root]
    while stack:
        for child in children.get(stack.pop(), ()):
            if child not in seen:
                seen.add(child)
                stack.append(child)
    return seen


def project_loads(
    targets: dict[str, list[int]],
    table: dict[int, ProcSample],
    rates: dict[int, ProcRate],
) -> dict[str, ProjectLoad]:
    children: dict[int, list[int]] = {}
    for p in table.values():
        if p.ppid != p.pid:
            children.setdefault(p.ppid, []).append(p.pid)
    out = {}
    for key, roots in targets.items():
        pids: set[int] = set()
        for root in roots:
            if root and root in table:
                pids |= _subtree(root, children)
        out[key] = ProjectLoad(
            cpu_pct=sum(rates[p].cpu_pct for p in pids if p in rates),
            mem_bytes=sum(table[p].rss for p in pids),
        )
    return out


# ---------- 整机负载 ----------

def _top_name(table: dict[int, ProcSample], score: Callable[[int], float]) -> str:
    best_name, best = NO_TOP, 0.0
    for pid, p in table.items():
        if pid == 0 or p.name.lower() in _IGNORED_NAMES:
            continue
        s = score(pid)
        if s > best:
            best_name, best = p.name, s
    return best_name


def _tops(
    table: dict[int, ProcSample],
    score: Callable[[int], float],
    fmt: Callable[[float], str],
) -> tuple[tuple[str, str], ...]:
    """按 score 取前 TOP_N 个进程。逐进程而非按名字合并，这样第一名始终和
    Gauge.top 是同一个进程；score<=0 的不上榜，免得 0% 的进程凑数。"""
    scored = [
        (score(pid), p.name) for pid, p in table.items()
        if pid != 0 and p.name.lower() not in _IGNORED_NAMES
    ]
    ranked = sorted((item for item in scored if item[0] > 0), key=lambda it: -it[0])
    return tuple((name, fmt(value)) for value, name in ranked[:TOP_N])


def _fmt_bytes(n: float) -> str:
    gb, mb = 1024 ** 3, 1024 ** 2
    return f"{n / gb:.1f}G" if n >= gb else f"{n / mb:.0f}M"


def _simple_gauge(pct: float, top: str, tops: tuple[tuple[str, str], ...] = ()) -> Gauge:
    return Gauge(pct, f"{pct:.0f}%", top, pct >= ALARM_PCT, tops)


def disk_gauge(
    disks: list[DiskSample], top: str, tops: tuple[tuple[str, str], ...] = ()
) -> Gauge:
    if not disks:
        return Gauge(0.0, "—", NO_TOP, False)
    worst = max(disks, key=lambda d: d.active_pct)
    # NVMe 的活动时间会严重偏高，所以告警还要求排队长度 >=1（见计划「设计决定」）
    alarm = worst.active_pct >= ALARM_PCT and worst.queue_len >= DISK_ALARM_QUEUE
    return Gauge(worst.active_pct, worst.label, top, alarm, tops)


def net_gauge(bytes_per_sec: float, link_mbps: float) -> Gauge:
    link_bps = max(link_mbps, 1.0) * 1_000_000
    pct = min(100.0, bytes_per_sec * 8 / link_bps * 100)
    return Gauge(pct, f"{bytes_per_sec / 1_000_000:.1f}M/s", NO_TOP, pct >= ALARM_PCT)


def system_load(
    *,
    table: dict[int, ProcSample],
    rates: dict[int, ProcRate],
    cpu_pct: float,
    mem_pct: float,
    disks: list[DiskSample],
    net_bytes_per_sec: float,
    link_mbps: float,
    gpu: GpuSample,
) -> SystemLoad:
    cpu_top = _top_name(table, lambda p: rates[p].cpu_pct if p in rates else 0.0)
    mem_top = _top_name(table, lambda p: table[p].rss)
    # io_counters 在 Windows 上也计入网络/管道等非磁盘 IO，所以这只是近似
    disk_top = _top_name(table, lambda p: rates[p].io_rate if p in rates else 0.0)
    gpu_name = table[gpu.top_pid].name if gpu.top_pid in table else NO_TOP
    # PDH 只告诉我们 GPU 占用最高的那一个进程，所以 GPU 的榜单至多一项
    gpu_tops = ((gpu_name, f"{gpu.util_pct:.0f}%"),) if gpu_name != NO_TOP else ()
    rate = lambda attr: (lambda p: getattr(rates[p], attr) if p in rates else 0.0)  # noqa: E731
    return SystemLoad(
        cpu=_simple_gauge(cpu_pct, cpu_top, _tops(table, rate("cpu_pct"), lambda v: f"{v:.1f}%")),
        mem=_simple_gauge(mem_pct, mem_top, _tops(table, lambda p: table[p].rss, _fmt_bytes)),
        disk=disk_gauge(
            disks, disk_top, _tops(table, rate("io_rate"), lambda v: f"{_fmt_bytes(v)}/s")
        ),
        net=net_gauge(net_bytes_per_sec, link_mbps),
        gpu=_simple_gauge(gpu.util_pct, gpu_name, gpu_tops),
    )


# ---------- 数据源与采样线程 ----------

@dataclass(frozen=True)
class Sources:
    proc_table: Callable[[], dict[int, ProcSample]]
    cpu_percent: Callable[[], float]
    mem_percent: Callable[[], float]
    net_bytes: Callable[[], int]          # 上下行累计字节
    link_mbps: Callable[[], float]
    disks: Callable[[], list[DiskSample]]
    gpu: Callable[[], GpuSample]
    cores: int
    clock: Callable[[], float] = time.monotonic
    close: Callable[[], None] = lambda: None  # 采样线程退出时释放 PDH 等句柄


def pick_link_mbps(stats: dict) -> float:
    """已启用、非 loopback、非虚拟网卡且速率>0 的最大值；没有就用 1000。

    4294 是 Windows 的「速率未知」（2^32-1 bps），VPN 虚拟网卡（实测「Meta」）会报它，
    名字里又看不出是虚拟网卡，只能按这个值排除。
    """
    speeds = [
        s.speed for name, s in stats.items()
        if s.isup and 0 < s.speed != UNKNOWN_LINK_MBPS
        and "loopback" not in name.lower() and "vethernet" not in name.lower()
    ]
    return float(max(speeds)) if speeds else DEFAULT_LINK_MBPS


def default_sources() -> Sources:
    import psutil

    from . import pdh

    # PdhOpenQuery + 首次 Collect 在整机 CPU 99% 时实测要 32 秒。放进独立线程：
    # 没打开前磁盘/GPU 先给空结果，CPU/内存/网络和各行仪表盘不用陪着等。
    holder: dict[str, pdh.PdhQuery | None] = {}
    lock = threading.Lock()

    def open_pdh() -> None:
        query = pdh.open_default()
        with lock:
            if holder.get("closed"):
                query and query.close()  # 打开得太慢，采样线程已经停了
            else:
                holder["q"] = query

    def close() -> None:
        with lock:
            holder["closed"] = True
            query = holder.pop("q", None)
        if query is not None:
            query.close()

    threading.Thread(target=open_pdh, name="pdh-open", daemon=True).start()

    def proc_table() -> dict[int, ProcSample]:
        attrs = ["pid", "ppid", "name", "cpu_times", "memory_info", "io_counters"]
        out = {}
        for proc in psutil.process_iter(attrs):
            i = proc.info
            ct, mi, io = i.get("cpu_times"), i.get("memory_info"), i.get("io_counters")
            out[i["pid"]] = ProcSample(
                pid=i["pid"],
                ppid=i.get("ppid") or 0,
                name=i.get("name") or "",
                cpu_time=(ct.user + ct.system) if ct else 0.0,
                rss=mi.rss if mi else 0,
                io_bytes=(io.read_bytes + io.write_bytes) if io else 0,
            )
        return out

    def net_bytes() -> int:
        n = psutil.net_io_counters()
        return n.bytes_sent + n.bytes_recv

    def disks() -> list[DiskSample]:
        return pdh.read_disks(holder.get("q"))

    return Sources(
        proc_table=proc_table,
        cpu_percent=lambda: psutil.cpu_percent(None),
        mem_percent=lambda: psutil.virtual_memory().percent,
        net_bytes=net_bytes,
        link_mbps=lambda: pick_link_mbps(psutil.net_if_stats()),
        disks=disks,
        gpu=lambda: pdh.read_gpu(holder.get("q")),
        cores=psutil.cpu_count(logical=True) or 1,
        close=close,
    )


class MetricsSampler(threading.Thread):
    def __init__(
        self,
        sources: Sources | Callable[[], Sources],
        interval: float = SAMPLE_INTERVAL,
    ):
        super().__init__(name="metrics-sampler", daemon=True)
        # 允许传工厂：default_sources() 里会开 PDH，放到线程里再调用，构造不阻塞
        self._sources_arg = sources
        self._interval = interval
        self._stop_event = threading.Event()
        self._targets: dict[str, list[int]] = {}
        self.latest: MetricsSnapshot | None = None

    def set_targets(self, targets: dict[str, list[int]]) -> None:
        # 整体替换引用，不就地修改：线程侧读到的永远是完整的一份
        self._targets = {k: list(v) for k, v in targets.items()}

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        src = self._sources_arg() if callable(self._sources_arg) else self._sources_arg
        prev: dict[int, ProcSample] = {}
        prev_t = src.clock()
        prev_net = None
        while not self._stop_event.is_set():
            try:
                snap, prev, prev_net, prev_t = self._sample(src, prev, prev_net, prev_t)
                self.latest = snap
            except Exception:
                log.exception("采样失败，下一轮重试")
            self._stop_event.wait(self._interval)
        src.close()

    def _sample(self, src: Sources, prev, prev_net, prev_t):
        table = src.proc_table()
        # 时间戳取在 process_iter 之后：冷启动要 6 秒，取在前面会让首个间隔虚大
        now = src.clock()
        dt = now - prev_t
        rates = proc_rates(prev, table, dt, src.cores)
        net = src.net_bytes()
        net_rate = max(0, net - prev_net) / dt if prev_net is not None and dt > 0 else 0.0
        system = system_load(
            table=table,
            rates=rates,
            cpu_pct=src.cpu_percent(),
            mem_pct=src.mem_percent(),
            disks=src.disks(),
            net_bytes_per_sec=net_rate,
            link_mbps=src.link_mbps(),
            gpu=src.gpu(),
        )
        projects = project_loads(self._targets, table, rates)
        return MetricsSnapshot(system, projects), table, net, now
