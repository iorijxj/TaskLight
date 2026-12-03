"""多行「迷你红绿灯 + 项目名」合成一张 RGBA 大图，由 widget 一次贴到分层窗口。"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw

from . import assets, gauge, header, skin
from .balance_view import BalanceView
from .config import Config
from .header import GaugeView, PerfView
from .state import Light, ProjectRow

LIGHT_TO_FRAME = {
    Light.WAITING: assets.FRAME_RED_ORANGE,
    Light.BUSY: assets.FRAME_RED,
    Light.BACKGROUND: assets.FRAME_ORANGE,
    Light.SERVICE: assets.FRAME_ORANGE_GREEN,
    Light.IDLE: assets.FRAME_GREEN,
}

# 行内布局全部按窗口宽度等比推导，保证拖拽缩放时整体跟随
LIGHT_WIDTH_RATIO = 0.42
ROW_GAP_RATIO = 0.03
FONT_SIZE_RATIO = 0.075
MIN_FONT_SIZE = 10
TEXT_GAP_RATIO = 0.03
ELLIPSIS = skin.ELLIPSIS
GAUGE_GAP_RATIO = 0.02  # 行仪表盘与灯之间的间距
STROKE_WIDTH_RATIO = 0.08  # 描边宽度随字号缩放
BACKPLATE_FILL = (20, 20, 22, 190)
BACKPLATE_PAD_RATIO = 0.35  # 底板内边距随字号缩放
BACKPLATE_RADIUS_RATIO = 0.4

# 余额铭牌：整条按窗口宽度等比，贴在项目行上方
BALANCE_HEIGHT_RATIO = 0.2
BALANCE_PAD_RATIO = 0.28  # 左右留白相对铭牌高度，避开四角螺丝
BALANCE_FONT_RATIO = 0.25
BALANCE_MIN_FONT = 9
BALANCE_BAR_RATIO = 0.17
TONE_COLORS = {
    "green": skin.LED_GREEN,
    "orange": skin.LED_ORANGE,
    "red": skin.LED_RED,
}
# 过期 / 占位时往面板底色压暗的程度
STALE_DIM = 0.6


_load_font = skin.load_font


@lru_cache(maxsize=64)
def _scaled(name: str, width: int, height: int) -> Image.Image:
    return assets.build_frames()[name].resize((width, height))


def _light_size(width: int) -> tuple[int, int]:
    light_w = round(width * LIGHT_WIDTH_RATIO)
    return light_w, round(light_w / assets.aspect_ratio())


def row_height(width: int) -> int:
    return _light_size(width)[1] + round(width * ROW_GAP_RATIO)


def balance_plate_height(width: int) -> int:
    return round(width * BALANCE_HEIGHT_RATIO)


def balance_block_height(width: int) -> int:
    return balance_plate_height(width) + round(width * ROW_GAP_RATIO)


def header_block_height(width: int) -> int:
    return header.header_height(width) + round(width * ROW_GAP_RATIO)


def panel_height(
    count: int, width: int, with_balance: bool = False, with_header: bool = False
) -> int:
    total = max(1, count) * row_height(width)
    if with_balance:
        total += balance_block_height(width)
    if with_header:
        total += header_block_height(width)
    return total


def _row_font(width: int):
    font_size = max(MIN_FONT_SIZE, round(width * FONT_SIZE_RATIO))
    return font_size, _load_font(font_size), max(1, round(font_size * STROKE_WIDTH_RATIO))


def _text_x(width: int, with_gauges: bool) -> int:
    """开了行仪表盘：最左是直径等于灯高的圆盘，灯和文字整体右移。"""
    light_w, light_h = _light_size(width)
    light_x = light_h + round(width * GAUGE_GAP_RATIO) if with_gauges else 0
    return light_x + light_w + round(width * TEXT_GAP_RATIO)


def panel_width(
    rows: list[ProjectRow],
    width: int,
    config: Config | None = None,
    with_gauges: bool = False,
) -> int:
    """名字完整显示所需的画布宽度。灯、字号仍按 width 缩放，只把画布向右
    加宽到放得下最长的名字；名字都放得下时恰好等于 width。"""
    names = [row.name for row in rows if row.name]
    if not names:
        return width
    font_size, font, stroke_w = _row_font(width)
    longest = max(font.getlength(name) for name in names)
    pad = round(font_size * BACKPLATE_PAD_RATIO) if (config or Config()).text_backplate else 0
    return max(width, _text_x(width, with_gauges) + math.ceil(longest) + stroke_w + pad)


_truncate = skin.truncate

KIND_GAUGE = "gauge"
KIND_BALANCE = "balance"
KIND_ROW = "row"


@dataclass(frozen=True)
class HitRegion:
    kind: str
    index: int  # 总览区第 i 格 / 第 i 行；铭牌恒为 0
    rect: tuple[int, int, int, int]  # x0, y0, x1, y1，右下开区间

    def contains(self, x: int, y: int) -> bool:
        x0, y0, x1, y1 = self.rect
        return x0 <= x < x1 and y0 <= y < y1


def hit_regions(
    count: int,
    width: int,
    with_balance: bool = False,
    with_header: bool = False,
    header_cells: int = len(header.SYSTEM_LABELS),
    *,
    outer_width: int | None = None,
) -> tuple[HitRegion, ...]:
    """各悬停区域的矩形，竖向布局与 render_panel 完全同源：高度全部取自
    header_block_height / balance_block_height / row_height，列边界取自
    header.column_span。排版常量改了这里自动跟着走，不会偏。
    outer_width 是长名字加宽后的画布宽度，只有项目行铺满它。"""
    regions: list[HitRegion] = []
    top = 0
    if with_header:
        pad_x, cell_w = header.column_span(width, header_cells)
        header_h = header.header_height(width)
        for i in range(header_cells):
            x0 = round(pad_x + cell_w * i)
            x1 = round(pad_x + cell_w * (i + 1))
            regions.append(HitRegion(KIND_GAUGE, i, (x0, 0, x1, header_h)))
        top += header_block_height(width)
    if with_balance:
        plate = balance_plate_height(width)
        regions.append(HitRegion(KIND_BALANCE, 0, (0, top, width, top + plate)))
        top += balance_block_height(width)
    row_h = row_height(width)
    row_w = outer_width or width
    for i in range(max(1, count)):
        regions.append(HitRegion(KIND_ROW, i, (0, top + i * row_h, row_w, top + (i + 1) * row_h)))
    return tuple(regions)


def region_at(regions: tuple[HitRegion, ...], x: int, y: int) -> HitRegion | None:
    return next((r for r in regions if r.contains(x, y)), None)


def render_panel(
    rows: list[ProjectRow],
    lit: tuple[bool, ...],
    width: int,
    config: Config | None = None,
    balance: BalanceView | None = None,
    *,
    perf: PerfView | None = None,
    show_header: bool = False,
    show_gauges: bool = False,
) -> Image.Image:
    """从上到下：整机总览区 → 余额铭牌 → 项目行。各块都关时输出与加这些块之前
    逐像素一致。show_* 与 perf 分开：开着但 perf 还没数据时画空表盘，而不是不画。
    名字放不下时画布按 panel_width 加宽，总览区和铭牌仍按 width 画在左侧。"""
    perf = perf or PerfView(header.empty_cells())
    row_views = perf.rows if show_gauges else None
    rows_image = _render_rows(rows, lit, width, config or Config(), row_views)
    header_h = header_block_height(width) if show_header else 0
    top = header_h + (balance_block_height(width) if balance is not None else 0)
    if not top:
        return rows_image
    image = Image.new("RGBA", (rows_image.width, top + rows_image.height), (0, 0, 0, 1))
    image.paste(rows_image, (0, top))  # 无 mask 的 paste 原样拷贝含 alpha
    if show_header:
        image.alpha_composite(header.render_header(width, perf.cells), (0, 0))
    if balance is not None:
        _draw_balance(image, balance, width, header_h)
    return image


def _render_rows(
    rows: list[ProjectRow],
    lit: tuple[bool, ...],
    width: int,
    config: Config,
    gauges: dict[str, GaugeView] | None = None,
) -> Image.Image:
    light_w, light_h = _light_size(width)
    row_h = row_height(width)
    font_size, font, stroke_w = _row_font(width)
    with_gauges = gauges is not None
    outer = panel_width(rows, width, config, with_gauges)
    # 底色 alpha 用 1 而非 0：WS_EX_LAYERED 命中测试按 alpha=0 直接穿透鼠标，
    # 全透明会让灯图右侧空白区域、缩放边缘条完全点不到；alpha=1 视觉上不可察觉。
    image = Image.new("RGBA", (outer, panel_height(len(rows), width)), (0, 0, 0, 1))
    draw = ImageDraw.Draw(image)
    light_x = light_h + round(width * GAUGE_GAP_RATIO) if with_gauges else 0
    text_x = _text_x(width, with_gauges)
    for index, row in enumerate(rows):
        top = index * row_h
        name = LIGHT_TO_FRAME[row.light] if lit[index] else assets.FRAME_DARK
        frame = _scaled(name, light_w, light_h)
        # 用 alpha_composite 而非 paste(frame, box, frame)：后者把 frame 的
        # alpha 同时当 mask 用，等效 dest = src²/255，抗锯齿边缘会变硬变暗；
        # alpha_composite 是标准 RGBA-over-RGBA 合成，且能保留 frame 透明处
        # 底图的 alpha=1（灯图圆角外的透明角落不能被踩回全透明）。
        image.alpha_composite(frame, (light_x, top))
        if gauges is not None:
            view = gauges.get(row.key, header.EMPTY_GAUGE)
            disc = gauge.render_gauge(light_h, view.pct, view.text, view.alarm)
            image.alpha_composite(disc, (0, top))
        if not row.name:
            continue
        text = row.name  # 画布已按 panel_width 加宽，不再截断
        text_y = top + light_h // 2
        if config.text_backplate:
            _draw_backplate(draw, text, font, font_size, text_x, text_y)
        # 反色描边而非投影：项目名直接悬浮在任意壁纸上，必须自带对比度，
        # 1px 投影在与文字同色的背景上（如白墙纸配白字）不够
        draw.text(
            (text_x, text_y),
            text,
            font=font,
            fill=config.text_color,
            anchor="lm",
            stroke_width=stroke_w,
            stroke_fill=config.text_stroke_color,
        )
    return image


def _draw_backplate(
    draw: ImageDraw.ImageDraw,
    text: str,
    font,
    font_size: int,
    text_x: int,
    text_y: int,
) -> None:
    pad = round(font_size * BACKPLATE_PAD_RATIO)
    left, top_, right, bottom = draw.textbbox((text_x, text_y), text, font=font, anchor="lm")
    draw.rounded_rectangle(
        (left - pad, top_ - pad, right + pad, bottom + pad),
        radius=round(font_size * BACKPLATE_RADIUS_RATIO),
        fill=BACKPLATE_FILL,
    )


def _fit_font(draw: ImageDraw.ImageDraw, text: str, size: int, max_width: int):
    """文字超宽时逐号缩小字号，缩到下限仍超宽才交给调用方截断。"""
    while size > BALANCE_MIN_FONT:
        font = _load_font(size)
        if draw.textlength(text, font=font) <= max_width:
            return font
        size -= 1
    return _load_font(BALANCE_MIN_FONT)


def _draw_balance(
    image: Image.Image, view: BalanceView, width: int, top: int = 0
) -> None:
    height = balance_plate_height(width)
    image.alpha_composite(skin.metal_plate(width, height), (0, top))
    pad = round(height * BALANCE_PAD_RATIO)
    inner = width - pad * 2
    color = TONE_COLORS[view.tone]
    if view.stale:
        color = skin.blend(color, skin.METAL_DARK, STALE_DIM)
    draw = ImageDraw.Draw(image)
    font = _fit_font(draw, view.text, round(height * BALANCE_FONT_RATIO), inner)
    text = _truncate(draw, view.text, font, inner)
    skin.led_text(image, (pad, top + round(height * 0.36)), text, font, color,
                  glow_radius=max(1.0, font.size * 0.12) if hasattr(font, "size") else 1.5)
    bar_h = max(4, round(height * BALANCE_BAR_RATIO))
    bar = skin.led_bar(inner, bar_h, round(view.ratio, 3), color)
    image.alpha_composite(bar, (pad, top + round(height * 0.64)))
