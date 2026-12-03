from PIL import ImageFont

from tasklight import skin


def test_金属底板确定且尺寸正确():
    a = skin.metal_plate(340, 68)
    assert a.size == (340, 68) and a.mode == "RGBA"
    # 清缓存后重画必须逐像素一致：纹理固定随机种子
    skin.metal_plate.cache_clear()
    assert skin.metal_plate(340, 68).tobytes() == a.tobytes()


def test_金属底板圆角外透明且命中缓存():
    plate = skin.metal_plate(300, 60)
    assert plate.getpixel((0, 0))[3] == 0
    assert plate.getpixel((150, 30))[3] == 255
    assert skin.metal_plate(300, 60) is plate


def test_矮板子不画螺丝():
    tall = skin.metal_plate(200, 60)
    flat = skin.metal_plate(200, 20)
    assert flat.size == (200, 20) and tall.size == (200, 60)


def _pixels(bar):
    return [bar.getpixel((x, bar.height // 2)) for x in range(bar.width)]


def _has_color(bar, hex_color):
    target = tuple(int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return any(
        all(abs(p[i] - target[i]) <= 6 for i in range(3)) and p[3] > 200
        for p in _pixels(bar)
    )


def test_进度条零比例全灭满比例全亮():
    off = skin.led_bar(240, 12, 0.0, skin.LED_GREEN)
    full = skin.led_bar(240, 12, 1.0, skin.LED_GREEN)
    assert not _has_color(off, skin.LED_GREEN) and _has_color(off, skin.LED_OFF)
    assert _has_color(full, skin.LED_GREEN) and not _has_color(full, skin.LED_OFF)


def test_进度条取状态色():
    for color in (skin.LED_GREEN, skin.LED_ORANGE, skin.LED_RED):
        assert _has_color(skin.led_bar(240, 12, 0.5, color), color)


def test_有进度至少亮一颗():
    assert _has_color(skin.led_bar(240, 12, 0.001, skin.LED_RED), skin.LED_RED)


def test_led_text_在画布上留下文字像素():
    from PIL import Image

    image = Image.new("RGBA", (120, 40), (0, 0, 0, 255))
    skin.led_text(image, (5, 20), "88", ImageFont.load_default(), skin.LED_GREEN)
    assert any(p[1] > 100 for p in image.getdata())


def test_blend向目标靠拢():
    assert skin.blend("#ffffff", "#000000", 0.5) == "#808080"
