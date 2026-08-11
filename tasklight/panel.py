"""多行「迷你红绿灯 + 项目名」合成一张 RGBA 大图，由 widget 一次贴到分层窗口。"""
from __future__ import annotations

from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from . import assets
from .state import Light, ProjectRow

LIGHT_TO_FRAME = {
    Light.WAITING: assets.FRAME_RED_ORANGE,
    Light.BUSY: assets.FRAME_RED,
    Light.BACKGROUND: assets.FRAME_ORANGE,
    Light.IDLE: assets.FRAME_GREEN,
}

# 行内布局全部按窗口宽度等比推导，保证拖拽缩放时整体跟随
LIGHT_WIDTH_RATIO = 0.42
ROW_GAP_RATIO = 0.03
FONT_SIZE_RATIO = 0.075
MIN_FONT_SIZE = 10
TEXT_GAP_RATIO = 0.03
ELLIPSIS = "…"
# 微软雅黑优先：目录名可能是中文，Segoe UI 没有汉字字形
FONT_CANDIDATES = ("msyh.ttc", "segoeui.ttf")
TEXT_FILL = (255, 255, 255, 255)
SHADOW_FILL = (0, 0, 0, 200)


@lru_cache(maxsize=64)
def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


@lru_cache(maxsize=64)
def _scaled(name: str, width: int, height: int) -> Image.Image:
    return assets.build_frames()[name].resize((width, height))


def _light_size(width: int) -> tuple[int, int]:
    light_w = round(width * LIGHT_WIDTH_RATIO)
    return light_w, round(light_w / assets.aspect_ratio())


def row_height(width: int) -> int:
    return _light_size(width)[1] + round(width * ROW_GAP_RATIO)


def panel_height(count: int, width: int) -> int:
    return max(1, count) * row_height(width)


def _truncate(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    if draw.textlength(text, font=font) <= max_width:
        return text
    # 二分查找可保留的最大字符数，避免逐字符 textlength 造成的 O(len) 次测量
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid] + ELLIPSIS, font=font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ELLIPSIS if lo else ""


def render_panel(rows: list[ProjectRow], lit: tuple[bool, ...], width: int) -> Image.Image:
    light_w, light_h = _light_size(width)
    row_h = row_height(width)
    font = _load_font(max(MIN_FONT_SIZE, round(width * FONT_SIZE_RATIO)))
    # 底色 alpha 用 1 而非 0：WS_EX_LAYERED 命中测试按 alpha=0 直接穿透鼠标，
    # 全透明会让灯图右侧空白区域、缩放边缘条完全点不到；alpha=1 视觉上不可察觉。
    image = Image.new("RGBA", (width, panel_height(len(rows), width)), (0, 0, 0, 1))
    draw = ImageDraw.Draw(image)
    text_x = light_w + round(width * TEXT_GAP_RATIO)
    for index, row in enumerate(rows):
        top = index * row_h
        name = LIGHT_TO_FRAME[row.light] if lit[index] else assets.FRAME_DARK
        frame = _scaled(name, light_w, light_h)
        # 用 alpha_composite 而非 paste(frame, box, frame)：后者把 frame 的
        # alpha 同时当 mask 用，等效 dest = src²/255，抗锯齿边缘会变硬变暗；
        # alpha_composite 是标准 RGBA-over-RGBA 合成，且能保留 frame 透明处
        # 底图的 alpha=1（灯图圆角外的透明角落不能被踩回全透明）。
        image.alpha_composite(frame, (0, top))
        if not row.name:
            continue
        text = _truncate(draw, row.name, font, width - text_x)
        text_y = top + light_h // 2
        # 深色描边阴影：项目名直接悬浮在任意壁纸上，必须自带对比度
        draw.text((text_x + 1, text_y + 1), text, font=font, fill=SHADOW_FILL, anchor="lm")
        draw.text((text_x, text_y), text, font=font, fill=TEXT_FILL, anchor="lm")
    return image
