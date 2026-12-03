"""程序化绘制「拉丝金属 + LED 点阵」的皮肤基础件，和 IMAGE/L_*.png 的灯图同一风格。

余额铭牌和之后的性能仪表盘共用这里：所有尺寸都由调用方传入，便于随窗口宽度等比缩放；
返回 Image 的函数带 lru_cache，调用方只能读、不能就地修改。
"""
from __future__ import annotations

import random
from functools import lru_cache

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps

# 取样自 IMAGE/L_*.png 亮灯中心 / 熄灭点 / 面板
LED_GREEN = "#73f903"
LED_RED = "#fc0903"
LED_ORANGE = "#feda00"
LED_OFF = "#545556"
METAL_DARK = "#25272c"
METAL_MID = "#303338"
METAL_LIGHT = "#383b41"

_SEED = 20261203  # 纹理要确定：同尺寸每次画出来必须逐像素一致
_SS = 4  # 圆角、点阵都按 4 倍画再缩小，换取抗锯齿
_GROOVE = "#0b0c0e"
_SCREW_MIN_HEIGHT = 36  # 太矮的板子放螺丝会挤到文字，直接不画
_BAR_PITCH_RATIO = 1.55  # 点间距 / 点直径
_GLOW_ALPHA = 0.7
# 微软雅黑优先：目录名可能是中文，Segoe UI 没有汉字字形
FONT_CANDIDATES = ("msyh.ttc", "segoeui.ttf")


@lru_cache(maxsize=64)
def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()

ELLIPSIS = "…"


def truncate(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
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


def blend(color: str, other: str, ratio: float) -> str:
    """color 向 other 靠 ratio（0~1），用来把文字、点阵压暗。"""
    a, b = ImageColor.getrgb(color), ImageColor.getrgb(other)
    mixed = tuple(round(x + (y - x) * ratio) for x, y in zip(a, b))
    return "#%02x%02x%02x" % mixed


def _brushed_surface(width: int, height: int) -> Image.Image:
    """竖向渐变底色 + 横向拉伸的细噪声 = 拉丝。"""
    gradient = Image.linear_gradient("L").resize((width, height))
    base = ImageOps.colorize(
        gradient, black=METAL_LIGHT, mid=METAL_MID, white=METAL_DARK, midpoint=128
    )
    rng = random.Random(_SEED)
    streak_w = max(2, width // 24)  # 横向只取少量随机列再拉伸，噪声就变成横条
    raw = Image.frombytes("L", (streak_w, height), rng.randbytes(streak_w * height))
    streaks = raw.resize((width, height), Image.BILINEAR)
    fine = Image.frombytes("L", (width, height), rng.randbytes(width * height))
    # 以 128 为中心压低振幅，再逐像素加到底色上
    noise = Image.blend(streaks, fine, 0.25).point(lambda v: 128 + round((v - 128) * 0.1))
    return ImageChops.add(base, Image.merge("RGB", (noise,) * 3), 1.0, -128)


def _rounded_mask(width: int, height: int, radius: int, inset: int = 0) -> Image.Image:
    big = Image.new("L", (width * _SS, height * _SS), 0)
    box = (inset * _SS, inset * _SS, (width - inset) * _SS - 1, (height - inset) * _SS - 1)
    ImageDraw.Draw(big).rounded_rectangle(box, radius=radius * _SS, fill=255)
    return big.resize((width, height), Image.LANCZOS)


def _draw_screw(plate: Image.Image, cx: float, cy: float, radius: float) -> None:
    size = max(4, round(radius * 2 + 2))
    big = Image.new("RGBA", (size * _SS, size * _SS), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big)
    c = size * _SS / 2
    r = radius * _SS
    draw.ellipse((c - r, c - r, c + r, c + r), fill="#17181b")
    r2 = r * 0.82
    draw.ellipse((c - r2, c - r2, c + r2, c + r2), fill="#5a5d63")
    r3 = r * 0.62
    draw.ellipse((c - r3, c - r3, c + r3, c + r3), fill="#7a7d84")
    slot = max(1, round(r * 0.18))
    draw.line((c - r3 * 0.8, c, c + r3 * 0.8, c), fill="#1b1c1f", width=slot)
    draw.line((c, c - r3 * 0.8, c, c + r3 * 0.8), fill="#1b1c1f", width=slot)
    screw = big.resize((size, size), Image.LANCZOS)
    plate.alpha_composite(screw, (round(cx - size / 2), round(cy - size / 2)))


@lru_cache(maxsize=16)
def metal_plate(width: int, height: int) -> Image.Image:
    """圆角拉丝金属底板：边缘一圈高光、四角螺丝（高度够才画）。"""
    radius = max(3, round(height * 0.18))
    plate = _brushed_surface(width, height).convert("RGBA")
    # 外缘暗边 + 内缘亮边，模拟倒角
    edge = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    outer = _rounded_mask(width, height, radius)
    inner = _rounded_mask(width, height, max(1, radius - 1), inset=1)
    rim = ImageChops.subtract(outer, inner)
    edge.paste(Image.new("RGBA", (width, height), "#9a9da4"), mask=rim.point(lambda v: v * 0.8))
    plate.alpha_composite(edge)
    if height >= _SCREW_MIN_HEIGHT:
        screw_r = height * 0.065
        offset = height * 0.17
        for cx in (offset, width - offset):
            for cy in (offset, height - offset):
                _draw_screw(plate, cx, cy, screw_r)
    plate.putalpha(ImageChops.multiply(plate.getchannel("A"), outer))
    return plate


def led_text(
    image: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    color: str,
    glow_radius: float = 2.0,
    anchor: str = "lm",
) -> None:
    """在 image 上画 LED 风格文字：同色模糊层垫底做光晕，再叠清晰文字。"""
    if not text:
        return
    measure = ImageDraw.Draw(image)
    left, top, right, bottom = measure.textbbox(xy, text, font=font, anchor=anchor)
    pad = max(2, round(glow_radius * 3))
    origin = (left - pad, top - pad)
    layer = Image.new("RGBA", (right - left + pad * 2, bottom - top + pad * 2), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(
        (xy[0] - origin[0], xy[1] - origin[1]), text, font=font, fill=color, anchor=anchor
    )
    glow = layer.filter(ImageFilter.GaussianBlur(glow_radius))
    glow.putalpha(glow.getchannel("A").point(lambda v: round(v * _GLOW_ALPHA)))
    image.alpha_composite(glow, origin)
    image.alpha_composite(layer, origin)


def _dot_layout(width: int, height: int) -> tuple[int, float, float]:
    """返回 (点数, 点直径, 点间距)；点直径跟条高走，点数由宽度决定。"""
    diameter = height * 0.5
    pitch = diameter * _BAR_PITCH_RATIO
    return max(1, int(width // pitch)), diameter, pitch


def _lit_count(count: int, ratio: float) -> int:
    ratio = min(1.0, max(0.0, ratio))
    lit = round(ratio * count)
    # 有进度就至少亮一颗，否则 1% 和 0% 看上去没区别
    return max(1, lit) if ratio > 0 else 0


@lru_cache(maxsize=64)
def led_bar(width: int, height: int, ratio: float, color: str) -> Image.Image:
    """LED 点阵进度条：凹槽底 + 一排圆点，亮的用 color 并带光晕，其余用熄灭灰。"""
    count, diameter, pitch = _dot_layout(width, height)
    lit = _lit_count(count, ratio)
    bar = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    groove = _rounded_mask(width, height, max(2, round(height * 0.3)))
    bar.paste(Image.new("RGBA", (width, height), _GROOVE), mask=groove)
    dots = Image.new("RGBA", (width * _SS, height * _SS), (0, 0, 0, 0))
    draw = ImageDraw.Draw(dots)
    x0 = (width - (count - 1) * pitch) / 2  # 点阵在槽里居中
    cy = height / 2
    for index in range(count):
        cx = x0 + index * pitch
        r = diameter / 2
        box = [v * _SS for v in (cx - r, cy - r, cx + r, cy + r)]
        draw.ellipse(box, fill=color if index < lit else LED_OFF)
    dots = dots.resize((width, height), Image.LANCZOS)
    if lit:
        glow = dots.filter(ImageFilter.GaussianBlur(height * 0.18))
        bar.alpha_composite(glow)
    bar.alpha_composite(dots)
    return bar
