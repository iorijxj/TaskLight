"""整机总览区：金属底板上一排 5 个小圆盘，下面各两行小字（标签、占用最高的进程）。

也负责把 metrics 的原始快照折成「已量化的不可变 view」：widget 靠 view 相等比较
决定要不要重绘，所以量化（1%、内存 0.1G/10M）必须在这里做，而不是在渲染时。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from . import gauge, skin
from .metrics import NO_TOP, Gauge, MetricsSnapshot, ProjectLoad

GB = 1024 ** 3
MB = 1024 ** 2

# 版式全部按窗口宽度等比
PAD_X_RATIO = 0.095      # 左右留白，避开四角螺丝（板子高，螺丝离边更远）
PAD_TOP_RATIO = 0.035
PAD_BOTTOM_RATIO = 0.03
DISC_RATIO = 0.14
DISC_TEXT_GAP_RATIO = 0.014
FONT_RATIO = 0.036
MIN_FONT = 9
LINE_RATIO = 1.3         # 行高 / 字号
LABEL_COLOR = "#d2d5db"
TOP_COLOR = "#8f929a"
SYSTEM_LABELS = ("CPU", "内存", "磁盘", "网络", "GPU")


@dataclass(frozen=True)
class GaugeView:
    pct: int | None      # None = 没数据，画空表盘
    text: str
    alarm: bool | None = None


@dataclass(frozen=True)
class HeaderCell:
    label: str
    top: str
    gauge: GaugeView
    # 只给悬停详情用。compare=False：榜单带小数、每次采样都在变，若参与相等比较，
    # widget 会因此每 2 秒白重绘一次整张面板
    tops: tuple[tuple[str, str], ...] = field(default=(), compare=False)


EMPTY_GAUGE = GaugeView(None, gauge.EMPTY_TEXT)


@dataclass(frozen=True)
class PerfView:
    cells: tuple[HeaderCell, ...]
    rows: dict[str, GaugeView] = field(default_factory=dict)


def mem_text(mem_bytes: int) -> str:
    """<1GB 以 10M 为步长，否则以 0.1G 为步长：数值抖动不会触发重绘。"""
    if mem_bytes < GB:
        return f"{round(mem_bytes / MB / 10) * 10}M"
    return f"{mem_bytes / GB:.1f}G"


def row_view(load: ProjectLoad | None) -> GaugeView:
    # mem_bytes 为 0 = 进程树里一个活进程都没找到（pid 已死或不在表里），
    # 活进程的工作集不可能为 0，所以以此区分「没数据」和「真的 0%」
    if load is None or load.mem_bytes <= 0:
        return EMPTY_GAUGE
    return GaugeView(round(load.cpu_pct), mem_text(load.mem_bytes))


def _cell(label: str, g: Gauge, text: str | None = None) -> HeaderCell:
    pct = round(g.pct)
    return HeaderCell(label, g.top, GaugeView(pct, text or f"{pct}%", g.alarm), g.tops)


def empty_cells() -> tuple[HeaderCell, ...]:
    return tuple(HeaderCell(label, "", EMPTY_GAUGE) for label in SYSTEM_LABELS)


def _system_cells(snapshot: MetricsSnapshot) -> tuple[HeaderCell, ...]:
    s = snapshot.system
    has_disk = s.disk.text != gauge.EMPTY_TEXT
    disk_label = f"磁盘 {s.disk.text}" if has_disk else "磁盘"
    disk = _cell(disk_label, s.disk) if has_disk else HeaderCell(
        disk_label, NO_TOP, EMPTY_GAUGE
    )
    return (
        _cell("CPU", s.cpu),
        _cell("内存", s.mem),
        disk,
        _cell("网络", s.net, s.net.text.removesuffix("/s")),
        _cell("GPU", s.gpu),
    )


def build_perf_view(snapshot: MetricsSnapshot | None) -> PerfView:
    """snapshot 为 None（采样线程冷启动还没出结果）时总览区画空表盘。"""
    if snapshot is None:
        return PerfView(empty_cells())
    rows = {key: row_view(load) for key, load in snapshot.projects.items()}
    return PerfView(_system_cells(snapshot), rows)


# ---------- 绘制 ----------

def _font_size(width: int) -> int:
    return max(MIN_FONT, round(width * FONT_RATIO))


def disc_diameter(width: int) -> int:
    return round(width * DISC_RATIO)


def header_height(width: int) -> int:
    line = round(_font_size(width) * LINE_RATIO)
    return (
        round(width * PAD_TOP_RATIO)
        + disc_diameter(width)
        + round(width * DISC_TEXT_GAP_RATIO)
        + line * 2
        + round(width * PAD_BOTTOM_RATIO)
    )


def column_span(width: int, count: int) -> tuple[int, float]:
    """(左边距, 单列宽)。绘制和悬停命中共用，两边的列边界才不会错位。"""
    pad_x = round(width * PAD_X_RATIO)
    return pad_x, (width - pad_x * 2) / count


def render_header(width: int, cells: tuple[HeaderCell, ...]) -> Image.Image:
    height = header_height(width)
    image = skin.metal_plate(width, height).copy()
    draw = ImageDraw.Draw(image)
    font = skin.load_font(_font_size(width))
    pad_x, cell_w = column_span(width, len(cells))
    diameter = disc_diameter(width)
    line = round(_font_size(width) * LINE_RATIO)
    top = round(width * PAD_TOP_RATIO)
    text_y = top + diameter + round(width * DISC_TEXT_GAP_RATIO)
    for index, cell in enumerate(cells):
        cx = round(pad_x + cell_w * (index + 0.5))
        view = cell.gauge
        disc = gauge.render_gauge(diameter, view.pct, view.text, view.alarm)
        image.alpha_composite(disc, (cx - diameter // 2, top))
        max_w = round(cell_w * 0.92)  # 相邻两列的文字之间留缝，长名截断后不会连成一片
        for offset, (text, color) in enumerate(
            ((cell.label, LABEL_COLOR), (cell.top, TOP_COLOR))
        ):
            shown = skin.truncate(draw, text, font, max_w)
            draw.text((cx, text_y + line * offset), shown, font=font, fill=color, anchor="ma")
    return image
