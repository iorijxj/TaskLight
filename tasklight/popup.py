"""悬停浮窗与改名框共用的外观与定位。

Toplevel 只能在主线程创建和操作；这里不开线程，调用方也不要在线程里调。
"""
from __future__ import annotations

import tkinter as tk

from . import winproc

BG = "#25272c"
BORDER = "#383b41"
FG = "#e9e9ee"
DIM = "#8b8b96"
FONT_FAMILY = "Microsoft YaHei UI"
FONT_SIZE = 9
PAD = 8
OFFSET = 16  # 浮窗离鼠标的距离：必须留空，否则浮窗盖住鼠标会触发 <Leave> 而闪烁


def create_popup(parent: tk.Misc) -> tuple[tk.Toplevel, tk.Frame]:
    """无边框置顶 Toplevel + 1px 边框 + 内容 Frame；创建后先隐藏，等摆好再显示。"""
    top = tk.Toplevel(parent, bg=BORDER)
    top.withdraw()
    top.overrideredirect(True)
    top.attributes("-topmost", True)
    body = tk.Frame(top, bg=BG, padx=PAD, pady=PAD)
    body.pack(padx=1, pady=1)
    return top, body


def bounds_at(widget: tk.Misc, x_root: int, y_root: int) -> tuple[int, int, int, int]:
    """鼠标所在显示器的工作区；取不到时退回主屏。"""
    area = winproc.monitor_work_area(x_root, y_root)
    return area or (0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight())


def place_near(
    x_root: int, y_root: int, width: int, height: int, bounds: tuple[int, int, int, int]
) -> tuple[int, int]:
    """出现在鼠标右下方；放不下就翻到另一侧，最后再夹回 bounds（鼠标所在显示器）内。"""
    left, top, right, bottom = bounds
    x = x_root + OFFSET
    if x + width > right:
        x = x_root - OFFSET - width
    y = y_root + OFFSET
    if y + height > bottom:
        y = y_root - OFFSET - height
    return max(left, min(x, right - width)), max(top, min(y, bottom - height))
