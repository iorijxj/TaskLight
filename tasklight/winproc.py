"""Win32 进程查询。纯 ctypes，无第三方依赖，全部失败都降级为空值。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

from .state import Slot

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = -1


@dataclass(frozen=True)
class ProcRow:
    pid: int
    ppid: int
    name: str


class _PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_char * 260),
    ]


def snapshot() -> dict[int, ProcRow]:
    try:
        kernel32 = ctypes.windll.kernel32
    except AttributeError:
        return {}
    handle = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if handle == INVALID_HANDLE_VALUE:
        return {}
    try:
        return _walk_snapshot(kernel32, handle)
    finally:
        kernel32.CloseHandle(handle)


def _walk_snapshot(kernel32, handle) -> dict[int, ProcRow]:
    entry = _PROCESSENTRY32()
    entry.dwSize = ctypes.sizeof(_PROCESSENTRY32)
    table: dict[int, ProcRow] = {}
    ok = kernel32.Process32First(handle, ctypes.byref(entry))
    while ok:
        pid = int(entry.th32ProcessID)
        table[pid] = ProcRow(
            pid=pid,
            ppid=int(entry.th32ParentProcessID),
            name=entry.szExeFile.decode("mbcs", "ignore").lower(),
        )
        ok = kernel32.Process32Next(handle, ctypes.byref(entry))
    return table


CLAUDE_EXE = "claude.exe"
# npm 安装的 Claude Code，CLAUDE_PID 指向 node.exe；只在按 pid 判存活时放行
CLAUDE_PID_NAMES = frozenset({CLAUDE_EXE, "node.exe"})
ERROR_ALREADY_EXISTS = 183
_instance_handle = None


def any_claude_alive(table: dict[int, ProcRow]) -> bool:
    return any(row.name == CLAUDE_EXE for row in table.values())


def partition_by_claude(
    slots: list[Slot], table: dict[int, ProcRow]
) -> tuple[list[Slot], list[Slot]]:
    """按槽位记录的 claude_pid 分成 (存活, 已死)。

    pid 不在进程表、或进程名已不是 claude.exe / node.exe（pid 被别的进程复用）都算已死。
    claude_pid == 0 是旧版本写的槽位，只能退回老办法：整机还有 claude.exe 就保留。
    「整机没有 claude.exe」只用来判旧槽位：npm 安装的会话进程是 node.exe，
    拿它判全部槽位会每 2 秒把 npm 用户的会话清空。
    """
    claude_running = any_claude_alive(table)
    alive, dead = [], []
    for slot in slots:
        row = table.get(slot.claude_pid)
        if slot.claude_pid == 0:
            is_alive = claude_running
        else:
            is_alive = row is not None and row.name in CLAUDE_PID_NAMES
        (alive if is_alive else dead).append(slot)
    return alive, dead


def claim_single_instance(name: str) -> bool:
    """用命名 Mutex 占位，已有实例在跑时返回 False。

    句柄存在模块级变量里不能丢 —— 一旦被 GC 回收，Mutex 就释放了，
    单实例保护随之失效。进程退出时由系统自动释放。
    """
    global _instance_handle
    try:
        kernel32 = ctypes.windll.kernel32
    except AttributeError:
        return True
    handle = kernel32.CreateMutexW(None, True, name)
    if not handle:
        return True
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _instance_handle = handle
    return True


PROCESS_SYSTEM_DPI_AWARE = 1
E_ACCESSDENIED = -2147024891  # 0x80070005：本进程的 DPI 感知已经设过
BASE_DPI = 96


def _windll(name: str):
    try:
        return getattr(ctypes.windll, name)
    except (AttributeError, OSError):
        return None


def enable_dpi_awareness(shcore=None) -> bool:
    """必须在创建 Tk 之前调用。不声明感知时，125% 缩放的屏幕会把整块面板
    按位图拉伸 1.25 倍，文字发虚。只做系统级：用户几块屏缩放相同。"""
    shcore = shcore or _windll("shcore")
    if shcore is None:
        return False
    result = shcore.SetProcessDpiAwareness(PROCESS_SYSTEM_DPI_AWARE)
    return result in (0, E_ACCESSDENIED)


def dpi_scale(user32=None) -> float:
    """系统 DPI 相对 96 的倍数；取不到按 1.0。"""
    user32 = user32 or _windll("user32")
    try:
        dpi = user32.GetDpiForSystem() if user32 is not None else 0
    except AttributeError:
        dpi = 0
    return dpi / BASE_DPI if dpi > 0 else 1.0


MONITOR_DEFAULTTONEAREST = 2


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _monitor_user32():
    """HMONITOR 是指针宽度的句柄：ctypes 默认按 c_int 收返回值，64 位下会截断，
    再传给 GetMonitorInfoW 就失败。"""
    user32 = _windll("user32")
    if user32 is not None:
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MonitorInfo)]
    return user32


def monitor_work_area(x: int, y: int, user32=None) -> tuple[int, int, int, int] | None:
    """点 (x, y) 所在显示器的工作区（去掉任务栏）。Tk 的 winfo_screenwidth 只给
    主屏尺寸，拿它夹取会把副屏上的弹窗拉回主屏。取不到返回 None。"""
    user32 = user32 or _monitor_user32()
    if user32 is None:
        return None
    monitor = user32.MonitorFromPoint(wintypes.POINT(x, y), MONITOR_DEFAULTTONEAREST)
    if not monitor:
        return None
    info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    work = info.rcWork
    return work.left, work.top, work.right, work.bottom


MONITOR_DEFAULTTONULL = 0


def point_on_monitor(x: int, y: int, user32=None) -> bool | None:
    """点是否落在任意一块显示器上；拿不到 user32 时返回 None 交给调用方兜底。"""
    user32 = user32 or _monitor_user32()
    if user32 is None:
        return None
    return bool(user32.MonitorFromPoint(wintypes.POINT(x, y), MONITOR_DEFAULTTONULL))
