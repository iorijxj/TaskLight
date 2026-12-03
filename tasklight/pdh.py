"""PDH 性能计数器封装（磁盘活动时间/排队长度、GPU 引擎占用）。

纯 ctypes；任何失败都降级为空结果，不抛异常。
"""
from __future__ import annotations

import ctypes
import re
from ctypes import wintypes
from dataclasses import dataclass

PDH_FMT_DOUBLE = 0x00000200
PDH_MORE_DATA = 0x800007D2
ERROR_SUCCESS = 0

DISK_IDLE = r"\PhysicalDisk(*)\% Idle Time"
DISK_QUEUE = r"\PhysicalDisk(*)\Avg. Disk Queue Length"
GPU_UTIL = r"\GPU Engine(*)\Utilization Percentage"

_GPU_RE = re.compile(
    r"pid_(\d+)_luid_(0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)_phys_(\d+)_eng_(\d+)_engtype_(\w+)"
)
# 物理盘实例名形如 "2 C:"、"1 D: E:"：前面是磁盘序号，后面是盘符
_DISK_RE = re.compile(r"^\d+\s*(.*)$")


@dataclass(frozen=True)
class DiskSample:
    label: str
    active_pct: float
    queue_len: float


@dataclass(frozen=True)
class GpuSample:
    util_pct: float
    top_pid: int | None


# ---------- 纯函数：实例名解析与聚合 ----------

def parse_disk_label(instance: str) -> str:
    m = _DISK_RE.match(instance.strip())
    label = m.group(1).strip() if m else instance.strip()
    return label or instance.strip()


def build_disk_samples(
    idle: dict[str, float], queue: dict[str, float]
) -> list[DiskSample]:
    out = []
    for name, idle_pct in idle.items():
        if name == "_Total":
            continue
        active = min(100.0, max(0.0, 100.0 - idle_pct))
        out.append(DiskSample(parse_disk_label(name), active, queue.get(name, 0.0)))
    return out


def parse_gpu_instance(name: str) -> tuple[int, tuple[str, int, int]] | None:
    """返回 (pid, 引擎键 (luid, phys, eng))；不匹配返回 None。"""
    m = _GPU_RE.search(name)
    if not m:
        return None
    return int(m.group(1)), (m.group(2), int(m.group(3)), int(m.group(4)))


def aggregate_gpu(values: dict[str, float]) -> GpuSample:
    """同一引擎上各 pid 加总后取最忙的引擎（与任务管理器一致）；
    top_pid 取所有引擎合计占用最大的 pid。"""
    per_engine: dict[tuple[str, int, int], float] = {}
    per_pid: dict[int, float] = {}
    for name, v in values.items():
        parsed = parse_gpu_instance(name)
        if parsed is None:
            continue
        pid, engine = parsed
        per_engine[engine] = per_engine.get(engine, 0.0) + v
        per_pid[pid] = per_pid.get(pid, 0.0) + v
    if not per_engine:
        return GpuSample(0.0, None)
    util = min(100.0, max(per_engine.values()))
    top_pid = max(per_pid, key=per_pid.get)
    return GpuSample(util, top_pid if per_pid[top_pid] > 0 else None)


# ---------- ctypes 层 ----------

class _FmtValue(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _FmtItem(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_void_p), ("FmtValue", _FmtValue)]


class PdhQuery:
    """持有一个 PDH query 和若干计数器句柄。"""

    def __init__(self, dll, query, counters: dict[str, ctypes.c_void_p]):
        self._dll = dll
        self._query = query
        self._counters = counters

    def collect(self) -> bool:
        return self._dll.PdhCollectQueryData(self._query) == ERROR_SUCCESS

    def read_array(self, key: str) -> dict[str, float]:
        counter = self._counters.get(key)
        if counter is None:
            return {}
        try:
            return _read_counter_array(self._dll, counter)
        except Exception:
            return {}

    def close(self) -> None:
        try:
            self._dll.PdhCloseQuery(self._query)
        except Exception:
            pass


def _read_counter_array(dll, counter) -> dict[str, float]:
    size = wintypes.DWORD(0)
    count = wintypes.DWORD(0)
    rc = dll.PdhGetFormattedCounterArrayW(
        counter, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None
    )
    if (rc & 0xFFFFFFFF) != PDH_MORE_DATA or size.value == 0:
        return {}
    buf = ctypes.create_string_buffer(size.value)
    rc = dll.PdhGetFormattedCounterArrayW(
        counter, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf
    )
    if rc != ERROR_SUCCESS:
        return {}
    items = ctypes.cast(buf, ctypes.POINTER(_FmtItem))
    out: dict[str, float] = {}
    for i in range(count.value):
        item = items[i]
        if item.FmtValue.CStatus not in (0, 0x00000001):  # VALID_DATA / NEW_DATA
            continue
        out[ctypes.wstring_at(item.szName)] = item.FmtValue.doubleValue
    return out


def _load_dll():
    dll = ctypes.WinDLL("pdh.dll")
    for fn in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData",
               "PdhGetFormattedCounterArrayW", "PdhCloseQuery"):
        getattr(dll, fn).restype = ctypes.c_long
    dll.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.c_void_p]
    dll.PdhAddEnglishCounterW.argtypes = [
        ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_size_t, ctypes.c_void_p]
    dll.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
    dll.PdhGetFormattedCounterArrayW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    dll.PdhCloseQuery.argtypes = [ctypes.c_void_p]
    return dll


def open_default() -> PdhQuery | None:
    """打开含磁盘与 GPU 计数器的 query 并预采一次（速率类计数器需两次 Collect）。"""
    try:
        dll = _load_dll()
        query = ctypes.c_void_p()
        if dll.PdhOpenQueryW(None, 0, ctypes.byref(query)) != ERROR_SUCCESS:
            return None
        counters: dict[str, ctypes.c_void_p] = {}
        for path in (DISK_IDLE, DISK_QUEUE, GPU_UTIL):
            h = ctypes.c_void_p()
            if dll.PdhAddEnglishCounterW(query, path, 0, ctypes.byref(h)) == ERROR_SUCCESS:
                counters[path] = h
        q = PdhQuery(dll, query, counters)
        q.collect()
        return q
    except Exception:
        return None


def read_disks(q: PdhQuery | None) -> list[DiskSample]:
    if q is None:
        return []
    try:
        if not q.collect():
            return []
        return build_disk_samples(q.read_array(DISK_IDLE), q.read_array(DISK_QUEUE))
    except Exception:
        return []


def read_gpu(q: PdhQuery | None) -> GpuSample:
    if q is None:
        return GpuSample(0.0, None)
    try:
        # 不在这里 Collect：磁盘与 GPU 共用一个 query，由 read_disks 负责采集；
        # 连续两次 Collect 间隔极短，会让速率类计数器失真。
        return aggregate_gpu(q.read_array(GPU_UTIL))
    except Exception:
        return GpuSample(0.0, None)
