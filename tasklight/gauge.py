"""程序化圆形仪表盘：拉丝金属表圈 + 黑色表面 + 270° LED 点阵弧 + 中心发光数字。

和 skin 共用配色与字体；任意直径都能画，返回值带 lru_cache，调用方只能读。
"""
from __future__ import annotations

import math
import random
import re
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import skin

WARN_PCT = 50
ALARM_PCT = 80
EMPTY_TEXT = "—"

_SS = 4                  # 抗锯齿：按 4 倍画再缩小
_SEED = 20261204
_ARC_START = 135.0       # PIL 角度从 3 点钟顺时针；135° = 左下，走 270° 到右下
_ARC_SWEEP = 270.0
_MIN_DOTS, _MAX_DOTS = 8, 36
_PX_PER_DOT = 3.6        # 直径每 3.6px 一颗点，小尺寸自动减点，免得糊成一片
_FACE_R = 0.80           # 以下都是占表圈半径 R 的比例
_DOT_RING_R = 0.66
_TEXT_MAX_W = 1.0
_GLOW_ALPHA = 0.75
_DIGIT_FONT = "bahnschrift.ttf"
_DIGIT_RATIO = 0.30      # 数字字号占直径
_UNIT_RATIO = 0.57       # 单位字号占数字字号（≈ 直径 17%）
_UNIT_COLOR = "#9aa0a8"
_VALUE_UNIT = re.compile(r"^(\d+(?:\.\d+)?)(\D*)$")
_BEZEL_LIGHT, _BEZEL_DARK = "#7b7e86", "#24262b"
_FACE = "#0b0c0e"
_HIGHLIGHT = "#d4d7de"


def gauge_color(pct: float | None, alarm: bool | None = None) -> str:
    """alarm 显式给出时红色只听它的（磁盘：活动时间高但没排队不算红）；
    没给就按 pct 阈值。pct 为 None 是没数据，用熄灭灰。"""
    if pct is None:
        return skin.LED_OFF
    if alarm is None:
        alarm = pct >= ALARM_PCT
    if alarm:
        return skin.LED_RED
    return skin.LED_ORANGE if pct >= WARN_PCT else skin.LED_GREEN


def dot_count(diameter: int) -> int:
    return max(_MIN_DOTS, min(_MAX_DOTS, round(diameter / _PX_PER_DOT)))


def lit_dots(count: int, pct: int | None) -> int:
    if not pct:
        return 0
    # 有占用就至少亮一颗，否则 1% 和 0% 看不出区别
    return max(1, round(min(100, pct) / 100 * count))


def _diagonal_gradient(size: int) -> Image.Image:
    vertical = Image.linear_gradient("L").resize((size, size))
    horizontal = vertical.transpose(Image.ROTATE_90)
    return Image.blend(vertical, horizontal, 0.5)


def _circle_mask(size: int, radius: float) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    c = size / 2
    ImageDraw.Draw(mask).ellipse((c - radius, c - radius, c + radius, c + radius), fill=255)
    return mask


def _bezel(size: int) -> Image.Image:
    """对角渐变 + 横向拉丝噪声，再描一道高光弧（左上）和暗边。"""
    base = ImageOps.colorize(
        _diagonal_gradient(size), black=_BEZEL_LIGHT, white=_BEZEL_DARK
    ).convert("RGBA")
    rng = random.Random(_SEED)
    streak_w = max(2, size // 40)
    raw = Image.frombytes("L", (streak_w, size), rng.randbytes(streak_w * size))
    streaks = raw.resize((size, size), Image.BILINEAR)
    noise = streaks.point(lambda v: 128 + round((v - 128) * 0.12))
    base = ImageChops.add(
        base.convert("RGB"), Image.merge("RGB", (noise,) * 3), 1.0, -128
    ).convert("RGBA")
    c, r = size / 2, size / 2
    draw = ImageDraw.Draw(base)
    width = max(2, round(size * 0.022))
    inset = width / 2 + size * 0.012
    box = (c - r + inset, c - r + inset, c + r - inset, c + r - inset)
    highlight = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(highlight).arc(box, 195, 285, fill=_HIGHLIGHT, width=width)
    base.alpha_composite(highlight.filter(ImageFilter.GaussianBlur(width * 0.4)))
    draw.ellipse((0, 0, size - 1, size - 1), outline="#0e0f11", width=max(1, round(size * 0.012)))
    return base


def _face(size: int) -> Image.Image:
    """黑色表面，外缘一圈细亮边做内倒角。"""
    face = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    c, r = size / 2, size / 2 * _FACE_R
    draw = ImageDraw.Draw(face)
    ring = max(1, round(size * 0.012))
    draw.ellipse((c - r - ring, c - r - ring, c + r + ring, c + r + ring), fill="#101114")
    draw.ellipse((c - r, c - r, c + r, c + r), fill=_FACE)
    return face


def _dots(size: int, count: int, lit: int, color: str) -> tuple[Image.Image, float]:
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    c = size / 2
    ring = size / 2 * _DOT_RING_R
    pitch = ring * math.radians(_ARC_SWEEP) / (count - 1)
    dot_r = min(pitch * 0.32, size / 2 * 0.1)
    for index in range(count):
        angle = math.radians(_ARC_START + _ARC_SWEEP * index / (count - 1))
        x, y = c + ring * math.cos(angle), c + ring * math.sin(angle)
        fill = color if index < lit else skin.LED_OFF
        draw.ellipse((x - dot_r, y - dot_r, x + dot_r, y + dot_r), fill=fill)
    return layer, dot_r


def split_value(text: str) -> tuple[str, str]:
    """`690M` → (`690`, `M`)：单位单独用小号灰字画，数字才能放大。"""
    match = _VALUE_UNIT.match(text)
    return (match.group(1), match.group(2)) if match else (text, "")


@lru_cache(maxsize=32)
def _digit_font(size: int, weight: str) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Bahnschrift 是 Windows 自带的窄体数字字体，同样宽度能放更大的字；
    它是可变字体，没有对应字重或加载失败就退回面板通用字体。"""
    try:
        font = ImageFont.truetype(_DIGIT_FONT, size)
    except OSError:
        return skin.load_font(size)
    try:
        font.set_variation_by_name(weight)
    except (OSError, ValueError):
        pass
    return font


def _center_text(image: Image.Image, text: str, color: str) -> None:
    """数字与点阵环同色、轻光晕（用户选定的 D 风格）；单位小号灰色。
    原先字号只有直径约 15%，再加上糊边的光晕，小表盘上读不出来。"""
    diameter = image.width
    value, unit = split_value(text)
    max_w = diameter / 2 * _TEXT_MAX_W * 1.25
    size = max(7, round(diameter * _DIGIT_RATIO))
    draw = ImageDraw.Draw(image)
    while True:
        big = _digit_font(size, "SemiBold")
        small = _digit_font(max(6, round(size * _UNIT_RATIO)), "Regular")
        value_w = draw.textlength(value, font=big)
        unit_w = draw.textlength(unit, font=small) + (1 if unit else 0)
        if size <= 6 or value_w + unit_w <= max_w:
            break
        size -= 1
    left = diameter / 2 - (value_w + unit_w) / 2
    mid = diameter / 2
    skin.led_text(image, (round(left), round(mid)), value, big, color,
                  glow_radius=max(0.6, size * 0.06), anchor="lm")
    if unit:
        draw.text((left + value_w + 1, mid + size * 0.12), unit, font=small,
                  fill=_UNIT_COLOR, anchor="lm")


@lru_cache(maxsize=256)
def _render(diameter: int, pct: int | None, text: str, color: str) -> Image.Image:
    size = diameter * _SS
    big = _bezel(size)
    big.alpha_composite(_face(size))
    count = dot_count(diameter)
    dots, dot_r = _dots(size, count, lit_dots(count, pct), color)
    if pct:
        glow = dots.filter(ImageFilter.GaussianBlur(dot_r * 0.9))
        glow.putalpha(glow.getchannel("A").point(lambda v: round(v * _GLOW_ALPHA)))
        big.alpha_composite(glow)
    big.alpha_composite(dots)
    image = big.resize((diameter, diameter), Image.LANCZOS)
    image.putalpha(ImageChops.multiply(
        image.getchannel("A"),
        _circle_mask(size, size / 2).resize((diameter, diameter), Image.LANCZOS),
    ))
    _center_text(image, text, color)
    return image


def render_gauge(
    diameter: int,
    pct: float | None,
    text: str | None = None,
    alarm: bool | None = None,
    color: str | None = None,
) -> Image.Image:
    """pct 按 1% 量化后进缓存键；None 表示没数据，画空表盘并显示 —。
    返回的是缓存里的同一张图，调用方不得就地修改。"""
    quantized = None if pct is None else max(0, min(100, round(pct)))
    shown = text if text is not None else (EMPTY_TEXT if quantized is None else f"{quantized}%")
    return _render(max(8, diameter), quantized, shown, color or gauge_color(quantized, alarm))
