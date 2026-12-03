from tasklight.state import Light
from tasklight.tray import TrayIcon


class FakeIcon:
    """替身：只记录赋值，模拟 pystray 未就绪时 visible=False 的行为。"""

    def __init__(self):
        self.visible = False
        self.icon = None
        self.title = None


def make_tray():
    tray = TrayIcon(on_toggle=lambda: None, on_settings=lambda: None, on_exit=lambda: None)
    tray._icon = FakeIcon()
    return tray


def test_托盘未就绪时不更新也不记录状态():
    tray = make_tray()
    tray.update(Light.BUSY, "忙碌")
    assert tray._icon.icon is None
    assert tray._light is None


def test_就绪后会补上之前跳过的更新():
    """启动竞态：第一次 tick 落在 visible=False 期间，若那时就记下状态，
    托盘会永远定格在初始图标。"""
    tray = make_tray()
    tray.update(Light.BUSY, "忙碌")
    tray._icon.visible = True
    tray.update(Light.BUSY, "忙碌")
    assert tray._icon.icon is not None
    assert tray._light is Light.BUSY


def test_灯色不变时不重建图标():
    tray = make_tray()
    tray._icon.visible = True
    tray.update(Light.BUSY, "忙碌 · 1 会话")
    first = tray._icon.icon
    tray.update(Light.BUSY, "忙碌 · 2 会话")
    assert tray._icon.icon is first
    assert tray._icon.title == "忙碌 · 2 会话"


def test_灯色变化时重建图标():
    tray = make_tray()
    tray._icon.visible = True
    tray.update(Light.BUSY, "忙碌")
    first = tray._icon.icon
    tray.update(Light.IDLE, "待机")
    assert tray._icon.icon is not first
    assert tray._light is Light.IDLE


def pixel(image, x, y):
    return image.convert("RGBA").getpixel((x, y))


def test_等待确认与忙碌的图标不同色():
    """悬浮窗用红+橙区分「要你授权」和「在忙」，托盘也得分得开 ——
    藏起悬浮窗只看托盘时，最需要你操作的那个状态不能没有标识。"""
    from tasklight.tray import _make_icon

    assert _make_icon(Light.WAITING).tobytes() != _make_icon(Light.BUSY).tobytes()


def test_等待确认是橙环包红心():
    from tasklight.tray import DOT_INSET, ICON_COLORS, ICON_SIZE, _make_icon

    icon = _make_icon(Light.WAITING)
    center = ICON_SIZE // 2
    edge = DOT_INSET + 2  # 圆环上，尚未进入红心
    assert pixel(icon, center, center)[:3] == _rgb(ICON_COLORS[Light.BUSY])
    assert pixel(icon, center, edge)[:3] == _rgb(ICON_COLORS[Light.BACKGROUND])


def test_常驻服务是橙环包绿心():
    """跟悬浮窗的橙+绿同亮对齐：绿心表示不用你动手，橙环表示确实还有东西挂着。"""
    from tasklight.tray import DOT_INSET, ICON_COLORS, ICON_SIZE, _make_icon

    icon = _make_icon(Light.SERVICE)
    center = ICON_SIZE // 2
    assert pixel(icon, center, center)[:3] == _rgb(ICON_COLORS[Light.IDLE])
    assert pixel(icon, center, DOT_INSET + 2)[:3] == _rgb(ICON_COLORS[Light.BACKGROUND])


def test_常驻服务与后台运行的图标不同():
    from tasklight.tray import _make_icon

    assert _make_icon(Light.SERVICE).tobytes() != _make_icon(Light.BACKGROUND).tobytes()


def test_其余灯色仍是单色圆():
    from tasklight.tray import DOT_INSET, ICON_COLORS, ICON_SIZE, _make_icon

    for light in (Light.BUSY, Light.BACKGROUND, Light.IDLE):
        icon = _make_icon(light)
        expected = _rgb(ICON_COLORS[light])
        assert pixel(icon, ICON_SIZE // 2, ICON_SIZE // 2)[:3] == expected
        assert pixel(icon, ICON_SIZE // 2, DOT_INSET + 2)[:3] == expected


def _rgb(hex_color):
    return tuple(int(hex_color[i : i + 2], 16) for i in (1, 3, 5))


def test_菜单含余额项且回调被触发():
    calls = []
    tray = TrayIcon(
        on_toggle=lambda: None,
        on_settings=lambda: None,
        on_exit=lambda: None,
        on_refresh_balance=lambda: calls.append("refresh"),
        on_balance_details=lambda: calls.append("details"),
    )
    items = {item.text: item for item in tray._icon.menu.items if item.text}
    items["立即刷新余额"](tray._icon)
    items["今日明细…"](tray._icon)
    assert calls == ["refresh", "details"]
