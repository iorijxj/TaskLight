"""置顶悬浮窗：横置红绿灯，图片背景，左键拖动，边缘等比缩放。

不提供退出入口 —— 退出只走托盘菜单，免得在灯上误点一下就关掉。
"""
from __future__ import annotations

import time
import tkinter as tk
from typing import Callable

from . import assets, hover, layered, panel, store, winproc
from .balance_view import BalanceView
from .config import Config
from .header import EMPTY_GAUGE, PerfView
from .rename_dialog import RenameDialog
from .state import Light, ProjectRow
from .tooltip import HoverTip, Target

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
    def __init__(
        self,
        root: tk.Tk | tk.Toplevel,
        config: Config,
        on_rename: Callable[[str, str], None] | None = None,
        balance_details: Callable[[], str] | None = None,
        scale: float = 1.0,
    ):
        self._root = root
        # 进程开了 DPI 感知后 Tk 用物理像素；_width 与几何都按物理像素，
        # 只有 window.json 和宽度上下限按逻辑像素，升级前后视觉大小不变
        self._scale = scale
        self._edge = round(EDGE * scale)
        self._on_rename = on_rename
        self._balance_details = balance_details
        self._config = config
        self._rows: list[ProjectRow] = [ProjectRow(name="", light=Light.IDLE)]
        self._lit_flags: tuple[bool, ...] = (True,)
        self._balance: BalanceView | None = None
        self._perf: PerfView | None = None
        self._width = round(DEFAULT_WIDTH * scale)
        # _width 是用户拖出来的缩放基准；名字放不下时窗口实际宽度 _outer_width
        # 更大，多出来的部分向左扩展（右边缘不动）
        self._outer_width = self._width
        self._drag: dict | None = None
        self._hwnd = 0
        self._tip = HoverTip(root, self._tip_content)
        self._rename = RenameDialog(root, self._submit_rename)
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

    def _active_balance(self) -> BalanceView | None:
        """设置里关掉铭牌时立刻不画，不等 main 下一轮把 view 换成 None。"""
        return self._balance if self._config.show_balance else None

    def _panel_height(self, width: int) -> int:
        # 总览区计入总高度：边缘缩放判定、拖动都以它为准，所以总览区也能拖
        return panel.panel_height(
            len(self._rows),
            width,
            self._active_balance() is not None,
            self._config.show_system_header,
        )

    def _height(self) -> int:
        return self._panel_height(self._width)

    def _outer(self, width: int) -> int:
        return panel.panel_width(
            self._rows, width, self._config, self._config.show_row_gauges
        )

    def _clamp_width(self, width: int) -> int:
        s = self._scale
        return max(round(MIN_WIDTH * s), min(round(MAX_WIDTH * s), width))

    def _place_initial(self) -> None:
        s = self._scale
        screen = (self._root.winfo_screenwidth(), self._root.winfo_screenheight())
        saved = store.load_window(store.DEFAULT_ROOT, self._on_screen)
        if saved:
            self._width = self._clamp_width(round(saved["width"] * s))
            self._apply_geometry(round(saved["x"] * s), round(saved["y"] * s))
            return
        x = screen[0] - self._width - round(MARGIN_RIGHT * s)
        y = (screen[1] - self._height()) // 2
        self._apply_geometry(x, y)

    def _on_screen(self, x: int, y: int) -> bool:
        """x, y 是存档里的逻辑像素。按所有显示器判断，不能只看主屏：
        放在副屏上的窗口每次重启都会被当成越界而重置。"""
        px, py = round(x * self._scale), round(y * self._scale)
        found = winproc.point_on_monitor(px, py)
        if found is not None:
            return found
        return 0 <= px < self._root.winfo_screenwidth() and 0 <= py < self._root.winfo_screenheight()

    def _remember_geometry(self) -> None:
        """存未加宽时的 x：重启时先按基准宽度摆放，名字到了再向左加宽，
        存加宽后的 x 会让窗口每次重启都往左漂一截。"""
        s = self._scale
        base_x = self._root.winfo_x() + self._outer_width - self._width
        store.save_window(
            store.DEFAULT_ROOT,
            round(base_x / s),
            round(self._root.winfo_y() / s),
            round(self._width / s),
        )

    def _apply_geometry(self, x: int, y: int) -> None:
        self._outer_width = self._outer(self._width)
        self._root.geometry(f"{self._outer_width}x{self._height()}+{x}+{y}")

    def _bind_events(self) -> None:
        """刻意不绑右键：悬浮窗只负责看和拖，退出只能走托盘菜单，
        免得在灯上误点一下就把它关了。"""
        root = self._root
        root.bind("<Motion>", self._on_motion)
        root.bind("<Button-1>", self._on_press)
        root.bind("<B1-Motion>", self._on_drag_motion)
        root.bind("<ButtonRelease-1>", self._on_release)
        root.bind("<Double-Button-1>", self._on_double_click)
        root.bind("<Leave>", lambda _e: self._tip.hide())

    # ---------- 边缘检测与光标 ----------

    def _edge_at(self, x: int, y: int) -> str:
        edge = self._edge
        vertical = "n" if y < edge else "s" if y >= self._height() - edge else ""
        horizontal = "w" if x < edge else "e" if x >= self._outer_width - edge else ""
        return vertical + horizontal

    def _on_motion(self, event) -> None:
        edge = self._edge_at(event.x, event.y)
        self._root.configure(cursor=EDGE_CURSORS.get(edge, "fleur"))
        # 边缘条是缩放把手，不是内容：在那里悬停出浮窗只会挡住要拖的地方；
        # 改名框开着时也不弹 —— 浮窗同在鼠标右下方且置顶，会盖住输入框
        blocked = edge or self._rename.is_open
        target = None if blocked else self._target_at(event.x, event.y)
        self._tip.on_move(target, event.x_root, event.y_root)

    # ---------- 命中、悬停内容、改名 ----------

    def _region_at(self, x: int, y: int) -> panel.HitRegion | None:
        regions = panel.hit_regions(
            len(self._rows),
            self._width,
            self._active_balance() is not None,
            self._config.show_system_header,
            outer_width=self._outer_width,
        )
        return panel.region_at(regions, x, y)

    def _target_at(self, x: int, y: int) -> Target:
        region = self._region_at(x, y)
        if region is None:
            return None
        # 无会话时的占位行没有 key，没有可展示的详情也没有可改名的对象
        if region.kind == panel.KIND_ROW and not self._rows[region.index].key:
            return None
        return (region.kind, region.index)

    def _tip_content(self, target: Target) -> hover.TipContent | None:
        if target is None:
            return None
        kind, index = target
        perf = self._perf
        if kind == panel.KIND_GAUGE:
            cells = perf.cells if perf is not None else ()
            return hover.gauge_tip(cells[index]) if index < len(cells) else None
        if kind == panel.KIND_BALANCE:
            text = self._balance_details() if self._balance_details else ""
            return hover.balance_tip(text) if text else None
        if index >= len(self._rows):
            return None  # 行刚被删掉，浮窗还在等着刷新
        row = self._rows[index]
        views = perf.rows if perf is not None and self._config.show_row_gauges else {}
        return hover.row_tip(row, views.get(row.key, EMPTY_GAUGE) if views else None)

    def _on_double_click(self, event) -> None:
        self._tip.hide()
        self._drag = None  # 双击不是拖动：别让它走位移或落盘几何
        if self._edge_at(event.x, event.y):
            return  # 边缘条是缩放把手
        region = self._region_at(event.x, event.y)
        if self._on_rename is None or region is None or region.kind != panel.KIND_ROW:
            return
        row = self._rows[region.index]
        if row.key:
            self._rename.open(row.key, row.name, row.custom, event.x_root, event.y_root)

    def _submit_rename(self, key: str, text: str) -> None:
        if self._on_rename is not None:
            self._on_rename(key, text)

    def close(self) -> None:
        """销毁浮窗与改名框：先取消待执行的 after，再销毁窗口。"""
        self._tip.close()
        self._rename.close()

    # ---------- 拖动与缩放 ----------

    def _on_press(self, event) -> None:
        self._tip.hide()
        self._drag = {
            "moved": False,
            "edge": self._edge_at(event.x, event.y),
            "x": event.x_root,
            "y": event.y_root,
            "width": self._width,
            "outer": self._outer_width,
            "win_x": self._root.winfo_x(),
            "win_y": self._root.winfo_y(),
            "win_h": self._height(),
        }

    def _on_drag_motion(self, event) -> None:
        if not self._drag:
            return
        dx = event.x_root - self._drag["x"]
        dy = event.y_root - self._drag["y"]
        self._tip.hide()
        self._drag = {**self._drag, "moved": self._drag["moved"] or bool(dx or dy)}
        if self._drag["edge"]:
            self._resize_by(dx, dy)
        else:
            self._apply_geometry(self._drag["win_x"] + dx, self._drag["win_y"] + dy)

    def _resize_by(self, dx: int, dy: int) -> None:
        edge = self._drag["edge"]
        delta = self._width_delta(edge, dx, dy)
        width = self._clamp_width(self._drag["width"] + delta)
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
        height = self._panel_height(width)
        x, y = self._drag["win_x"], self._drag["win_y"]
        if "w" in edge:
            x = self._drag["win_x"] + self._drag["outer"] - self._outer(width)
        if "n" in edge:
            y = self._drag["win_y"] + self._drag["win_h"] - height
        return x, y

    def _on_release(self, _event) -> None:
        # 只有真的拖过才落盘：单击 / 双击改名不该每次都写一遍窗口位置
        if self._drag and self._drag["moved"]:
            self._remember_geometry()
        self._drag = None

    # ---------- 渲染 ----------

    def render(
        self,
        rows: list[ProjectRow],
        balance: BalanceView | None = None,
        perf: PerfView | None = None,
    ) -> None:
        """行、铭牌、性能数据都没变就什么都不做 —— 闪烁由 tick_blink 驱动，避免每轮白重绘。
        铭牌的过期翻转体现在 view.stale 上，perf 在构造时已按 1% 量化，所以同样
        靠相等比较就能触发重绘。"""
        if perf is not None and perf == self._perf:
            # 相等但内容不一定一样（榜单不参与比较）：换成最新的给悬停浮窗读
            self._perf = perf
        if rows == self._rows and balance == self._balance and perf == self._perf:
            self._tip.refresh()
            return
        self._rows = rows
        self._balance = balance
        self._perf = perf
        self._relayout()
        self._tip.refresh()

    def _relayout(self) -> None:
        # 名字变长 / 变短时右边缘不动，窗口只向左伸缩
        x = self._root.winfo_x() + self._outer_width - self._outer(self._width)
        self._apply_geometry(x, self._root.winfo_y())
        self.tick_blink(force=True)

    def set_config(self, config: Config) -> None:
        shown = (self._active_balance() is not None, self._config.show_system_header)
        self._config = config
        resized = shown != (self._active_balance() is not None, config.show_system_header)
        # 铭牌、总览区开关会改总高度；行仪表盘、底板开关会改长名字所需的宽度
        if resized or self._outer(self._width) != self._outer_width:
            self._relayout()
            return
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
        image = panel.render_panel(
            self._rows,
            self._lit_flags,
            self._width,
            self._config,
            self._active_balance(),
            perf=self._perf,
            show_header=self._config.show_system_header,
            show_gauges=self._config.show_row_gauges,
        )
        layered.paint(self._hwnd, image)

    def show(self) -> None:
        self._root.deiconify()
        self._paint()

    def hide(self) -> None:
        self._tip.hide()
        self._rename.close()
        self._root.withdraw()
