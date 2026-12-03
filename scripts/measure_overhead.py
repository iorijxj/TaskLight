"""测量正在运行的 TaskLight 自身开销：CPU（按整机逻辑核折算）和内存工作集。

用法：python scripts/measure_overhead.py [采样秒数，默认 300]
先手动启动 TaskLight（python main.py / pythonw main.py），再跑本脚本。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import psutil

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SECONDS = 300
MB = 1024 * 1024


def find_tasklight() -> psutil.Process | None:
    """命令行含本项目的 main.py 的 python/pythonw 进程；排除本脚本自己。"""
    target = str(PROJECT_DIR / "main.py").lower()
    for proc in psutil.process_iter(["name", "cmdline", "cwd"]):
        info = proc.info
        if (info["name"] or "").lower() not in ("python.exe", "pythonw.exe"):
            continue
        args = [a for a in (info["cmdline"] or [])[1:] if a.lower().endswith("main.py")]
        for arg in args:
            base = Path(info["cwd"] or ".")
            if str((base / arg).resolve()).lower() == target:
                return proc
    return None


def measure(proc: psutil.Process, seconds: int) -> tuple[list[float], list[float]]:
    cores = psutil.cpu_count(logical=True) or 1
    cpu, mem = [], []
    proc.cpu_percent(None)  # 丢弃首个无意义的 0
    for _ in range(seconds):
        time.sleep(1)
        # 单进程 cpu_percent 以单核为 100%，除以逻辑核数才是占整机的比例
        cpu.append(proc.cpu_percent(None) / cores)
        mem.append(proc.memory_info().rss / MB)
    return cpu, mem


def main() -> int:
    try:
        seconds = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SECONDS
    except ValueError:
        print("用法：python scripts/measure_overhead.py [采样秒数]")
        return 2
    proc = find_tasklight()
    if proc is None:
        print(f"没找到正在运行的 TaskLight（命令行含 {PROJECT_DIR / 'main.py'} 的 python/pythonw 进程）。")
        print("请先手动启动：python main.py")
        return 1
    print(f"采样 pid={proc.pid}，共 {seconds} 秒……")
    try:
        cpu, mem = measure(proc, seconds)
    except psutil.NoSuchProcess:
        print("TaskLight 在采样期间退出了。")
        return 1
    print(f"CPU（整机折算）：平均 {sum(cpu) / len(cpu):.2f}%  峰值 {max(cpu):.2f}%")
    print(f"内存工作集：平均 {sum(mem) / len(mem):.0f} MB  峰值 {max(mem):.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
