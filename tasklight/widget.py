"""置顶悬浮窗：横置红绿灯，图片背景，左键拖动，边缘等比缩放。

不提供退出入口 —— 退出只走托盘菜单，免得在灯上误点一下就关掉。
"""
from __future__ import annotations

import time
import tkinter as tk

from . import assets, layered, panel, store
from .config import Config
from .state import Light, ProjectRow

DEFAULT_WIDTH = 340
MIN_WIDTH = 180
MAX_WIDTH = assets.BASE_WIDTH
EDGE = 8
# 闪烁由时间戳驱动，这只是采样粒度：要支持 250ms 的快闪就得比它细得多
BLINK_TICK_MS = 50
MARGIN_RIGHT = 24

EDGE_CURSORS = {
    "e": "sb_h_double_arrow",
    "w": "sb_h_double_arrow",
    "n": "sb_v_double_arrow",
    "s": "sb_v_double_arrow",
    "se": "size_nw_se",
    "nw": "size_nw_se",
    "ne": "size_ne_sw",
    "sw": "size_ne_sw",
}


def lit_phase(light: Light, config: Config, now: float) -> bool:
    """相位由绝对时钟推导而非维护翻转状态：N 行各有各的节奏，逐行记状态
    要处理行增删的迁移；由时钟推导天然无状态，同节奏的行还能闪得同步。"""
    if light is Light.WAITING:
        interval = config.blink_fast_ms / 1000
    elif light is Light.BUSY and config.blink_busy:
        interval = config.blink_normal_ms / 1000
    elif light is Light.BACKGROUND and config.blink_background:
        interval = config.blink_normal_ms / 1000
    elif light is Light.SERVICE and config.blink_service:
        interval = config.blink_service_ms / 1000
    else:
        return True
    return int(now / interval) % 2 == 0


class TrafficLightWidget:
    def __init__(self, root: tk.Tk | tk.Toplevel, config: Config):
        self._root = root
        self._config = config
        self._rows: list[ProjectRow] = [ProjectRow(name="", light=Light.IDLE)]
        self._lit_flags: tuple[bool, ...] = (True,)
        self._width = DEFAULT_WIDTH
        self._drag: dict | None = None
        self._hwnd = 0
        self._build()

    # ---------- 构建 ----------

    def _build(self) -> None:
        self._root.overrideredirect(True)
        self._root.attributes("-topmost", True)
        self._place_initial()
        self._root.update_idletasks()
        self._hwnd = layered.resolve_hwnd(self._root.winfo_id())
        layered.enable(self._hwnd)
        self._bind_events()
        self._paint()

    def _height(self) -> int:
        return panel.panel_height(len(self._rows), self._width)

    def _place_initial(self) -> None:
        screen = (self._root.winfo_screenwidth(), self._root.winfo_screenheight())
        saved = store.load_window(store.DEFAULT_ROOT, screen)
        if saved:
            self._width = max(MIN_WIDTH, min(MAX_WIDTH, saved["width"]))
            self._apply_geometry(saved["x"], saved["y"])
            return
        x = screen[0] - self._width - MARGIN_RIGHT
        y = (screen[1] - self._height()) // 2
        self._apply_geometry(x, y)

    def _remember_geometry(self) -> None:
        store.save_window(
            store.DEFAULT_ROOT, self._root.winfo_x(), self._root.winfo_y(), self._width
        )

    def _apply_geometry(self, x: int, y: int) -> None:
        self._root.geometry(f"{self._width}x{self._height()}+{x}+{y}")

    def _bind_events(self) -> None:
        """刻意不绑右键：悬浮窗只负责看和拖，退出只能走托盘菜单，
        免得在灯上误点一下就把它关了。"""
        root = self._root
        root.bind("<Motion>", self._on_motion)
        root.bind("<Button-1>", self._on_press)
        root.bind("<B1-Motion>", self._on_drag_motion)
        root.bind("<ButtonRelease-1>", self._on_release)

    # ---------- 边缘检测与光标 ----------

    def _edge_at(self, x: int, y: int) -> str:
        vertical = "n" if y < EDGE else "s" if y >= self._height() - EDGE else ""
        horizontal = "w" if x < EDGE else "e" if x >= self._width - EDGE else ""
        return vertical + horizontal

    def _on_motion(self, event) -> None:
        edge = self._edge_at(event.x, event.y)
        self._root.configure(cursor=EDGE_CURSORS.get(edge, "fleur"))

    # ---------- 拖动与缩放 ----------

    def _on_press(self, event) -> None:
        self._drag = {
            "edge": self._edge_at(event.x, event.y),
            "x": event.x_root,
            "y": event.y_root,
            "width": self._width,
            "win_x": self._root.winfo_x(),
            "win_y": self._root.winfo_y(),
            "win_h": self._height(),
        }

    def _on_drag_motion(self, event) -> None:
        if not self._drag:
            return
        dx = event.x_root - self._drag["x"]
        dy = event.y_root - self._drag["y"]
        if self._drag["edge"]:
            self._resize_by(dx, dy)
        else:
            self._apply_geometry(self._drag["win_x"] + dx, self._drag["win_y"] + dy)

    def _resize_by(self, dx: int, dy: int) -> None:
        edge = self._drag["edge"]
        delta = self._width_delta(edge, dx, dy)
        width = max(MIN_WIDTH, min(MAX_WIDTH, self._drag["width"] + delta))
        self._width = width
        x, y = self._anchored_position(edge, width)
        self._apply_geometry(x, y)
        self._paint()

    def _width_delta(self, edge: str, dx: int, dy: int) -> int:
        if "e" in edge:
            return dx
        if "w" in edge:
            return -dx
        return round((dy if "s" in edge else -dy) * self._width / self._height())

    def _anchored_position(self, edge: str, width: int) -> tuple[int, int]:
        """缩放时固定对角，避免窗口一边缩一边跑。"""
        height = panel.panel_height(len(self._rows), width)
        x, y = self._drag["win_x"], self._drag["win_y"]
        if "w" in edge:
            x = self._drag["win_x"] + self._drag["width"] - width
        if "n" in edge:
            y = self._drag["win_y"] + self._drag["win_h"] - height
        return x, y

    def _on_release(self, _event) -> None:
        if self._drag:
            self._remember_geometry()
        self._drag = None

    # ---------- 渲染 ----------

    def render(self, rows: list[ProjectRow]) -> None:
        """行内容没变就什么都不做 —— 闪烁由 tick_blink 驱动，避免每轮白重绘。"""
        if rows == self._rows:
            return
        self._rows = rows
        self._apply_geometry(self._root.winfo_x(), self._root.winfo_y())
        self.tick_blink(force=True)

    def set_config(self, config: Config) -> None:
        self._config = config
        self.tick_blink(force=True)

    def tick_blink(self, now: float | None = None, force: bool = False) -> None:
        now = time.monotonic() if now is None else now
        flags = tuple(lit_phase(r.light, self._config, now) for r in self._rows)
        if not force and flags == self._lit_flags:
            return
        self._lit_flags = flags
        self._paint()

    def _paint(self) -> None:
        if not self._hwnd:
            return
        image = panel.render_panel(self._rows, self._lit_flags, self._width, self._config)
        layered.paint(self._hwnd, image)

    def show(self) -> None:
        self._root.deiconify()
        self._paint()

    def hide(self) -> None:
        self._root.withdraw()
