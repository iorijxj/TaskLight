"""手动验证：每 2 秒切换一组多行灯态演示。关闭请用 Ctrl+C 或结束进程。"""
import sys
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tasklight.state import Light, ProjectRow
from tasklight.config import Config
from tasklight.widget import BLINK_TICK_MS, TrafficLightWidget

SEQUENCE = [
    [ProjectRow(name="idle-proj", light=Light.IDLE)],
    [ProjectRow(name="service-proj", light=Light.SERVICE)],
    [ProjectRow(name="bg-proj", light=Light.BACKGROUND)],
    [ProjectRow(name="busy-proj", light=Light.BUSY)],
    [ProjectRow(name="waiting-proj", light=Light.WAITING)],
    [
        ProjectRow(name="waiting-proj", light=Light.WAITING),
        ProjectRow(name="busy-proj", light=Light.BUSY),
        ProjectRow(name="service-proj", light=Light.SERVICE),
        ProjectRow(name="idle-proj", light=Light.IDLE),
    ],
]


def main():
    root = tk.Tk()
    widget = TrafficLightWidget(root, Config())
    index = {"value": 0}

    def cycle():
        widget.render(SEQUENCE[index["value"] % len(SEQUENCE)])
        index["value"] += 1
        root.after(2000, cycle)

    def blink():
        widget.tick_blink()
        root.after(BLINK_TICK_MS, blink)

    cycle()
    blink()
    root.mainloop()


if __name__ == "__main__":
    main()
