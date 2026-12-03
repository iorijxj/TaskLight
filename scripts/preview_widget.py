"""手动验证：每 2 秒切换一组多行灯态演示。关闭请用 Ctrl+C 或结束进程。"""
import os
import sys
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tasklight.state import Light, ProjectRow
from tasklight.config import Config
from tasklight.widget import BLINK_TICK_MS, TrafficLightWidget

SEQUENCE = [
    [ProjectRow(name="idle-proj", light=Light.IDLE)],
    [ProjectRow(name="service-proj", light=Light.SERVICE)],
    [ProjectRow(name="bg-proj", light=Light.BACKGROUND)],
    [ProjectRow(name="busy-proj", light=Light.BUSY)],
    [ProjectRow(name="waiting-proj", light=Light.WAITING)],
    [
        ProjectRow(name="waiting-proj", light=Light.WAITING),
        ProjectRow(name="busy-proj", light=Light.BUSY),
        ProjectRow(name="service-proj", light=Light.SERVICE),
        ProjectRow(name="idle-proj", light=Light.IDLE),
    ],
]


BALANCE_NOW = 1_000_000.0
BALANCE_STATES = {
    "normal": (16, 0),
    "warn": (85, 0),
    "over": (120, 0),
    "stale": (16, 600),
}


def balance_views():
    """五种铭牌状态：额度 1000 美元下按百分比造假数据，过期靠把 at 往前拨。"""
    from tasklight.balance import BalanceError, BalanceSnapshot
    from tasklight.balance_view import build_view

    config = Config(balance_daily_limit_usd=1000.0)
    views = {}
    for name, (percent, age) in BALANCE_STATES.items():
        snap = BalanceSnapshot(
            "Demo", 283.32, "USD", percent * 10.0, 12, 3400, 5, 2500,
            BALANCE_NOW - age, 1,
        )
        views[name] = build_view(snap, config, BALANCE_NOW)
    views["error"] = build_view(BalanceError("HTTP 401", BALANCE_NOW), config, BALANCE_NOW)
    return views


def export_balance(widths=(340, 600)) -> list[Path]:
    """把五种铭牌状态叠在完整面板里导出 PNG，底衬灰色壁纸近似真实观感。"""
    from PIL import Image

    from tasklight import panel

    out = Path(os.environ.get("TEMP", ".")) / "tasklight_preview"
    out.mkdir(parents=True, exist_ok=True)
    rows = SEQUENCE[-1]
    paths = []
    for width in widths:
        for name, view in balance_views().items():
            image = panel.render_panel(rows, (True,) * len(rows), width, Config(), view)
            backdrop = Image.new("RGBA", image.size, (110, 118, 130, 255))
            path = out / f"balance_{name}_{width}.png"
            Image.alpha_composite(backdrop, image).save(path)
            paths.append(path)
    return paths


def fake_perf():
    """假负载：磁盘 88% 但没排队（橙而不是红），GPU 90% 红；行负载覆盖有/无数据。"""
    from tasklight.header import build_perf_view
    from tasklight.metrics import Gauge, MetricsSnapshot, ProjectLoad, SystemLoad

    mb = 1024 ** 2
    system = SystemLoad(
        cpu=Gauge(12.0, "12%", "python.exe", False,
                  (("python.exe", "6.3%"), ("node.exe", "3.1%"), ("chrome.exe", "1.2%"))),
        mem=Gauge(62.0, "62%", "chrome.exe", False,
                  (("chrome.exe", "4.2G"), ("node.exe", "1.9G"), ("claude.exe", "820M"))),
        disk=Gauge(88.0, "C:", "MsMpEng.exe", False,
                   (("MsMpEng.exe", "35M/s"), ("node.exe", "4M/s"), ("python.exe", "1M/s"))),
        net=Gauge(34.0, "42.5M/s", "—", False),
        gpu=Gauge(90.0, "90%", "Game_VeryLongName.exe", True,
                  (("Game_VeryLongName.exe", "90%"),)),
    )
    loads = {
        "p-waiting": ProjectLoad(1.0, 420 * mb),
        "p-busy": ProjectLoad(52.0, 3300 * mb),
        "p-service": ProjectLoad(6.0, 1200 * mb),
    }  # p-idle 没有数据 -> 空表盘
    return build_perf_view(MetricsSnapshot(system, loads))


def session_rows() -> list[ProjectRow]:
    """每会话一行：同一项目的两个会话各占一行，名字来自三档优先级。"""
    return [
        ProjectRow("支付重构", Light.WAITING, "p-waiting", "E:\\Work\\shop", "支付流程评审", "支付重构"),
        ProjectRow("修复登录超时", Light.BUSY, "p-busy", "E:\\Work\\shop", "修复登录超时"),
        ProjectRow("bg-proj", Light.BACKGROUND, "p-bg", "E:\\Work\\bg", "", "", 2, 0),
        ProjectRow("service-proj", Light.SERVICE, "p-service", "E:\\Work\\svc", "", "", 0, 1),
        ProjectRow("idle-proj", Light.IDLE, "p-idle", "E:\\Work\\idle"),
    ]


def export_gauges(widths=(340, 600)) -> list[Path]:
    """① 仪表盘 32/64/128px × 0/45/75/100%；② 完整面板（总览+铭牌+五种灯态行）。"""
    from PIL import Image

    from tasklight import gauge, panel

    out = Path(os.environ.get("TEMP", ".")) / "tasklight_preview"
    out.mkdir(parents=True, exist_ok=True)
    sizes, percents, cell = (32, 64, 128), (0, 45, 75, 100), 140
    sheet = Image.new("RGBA", (cell * len(percents), cell * len(sizes)), (110, 118, 130, 255))
    for row, diameter in enumerate(sizes):
        for col, percent in enumerate(percents):
            sheet.alpha_composite(
                gauge.render_gauge(diameter, percent), (col * cell + 6, row * cell + 6)
            )
    paths = [out / "gauges_sizes.png"]
    sheet.save(paths[0])
    rows = session_rows()
    perf, balance = fake_perf(), balance_views()["normal"]
    for width in widths:
        image = panel.render_panel(
            rows, (True,) * len(rows), width, Config(), balance,
            perf=perf, show_header=True, show_gauges=True,
        )
        backdrop = Image.new("RGBA", image.size, (110, 118, 130, 255))
        path = out / f"panel_gauges_{width}.png"
        Image.alpha_composite(backdrop, image).save(path)
        paths.append(path)
    return paths


def draw_tip(content) -> "Image.Image":
    """用 Pillow 近似画一张浮窗：配色、边框、字体与 popup.py 一致（Tk 窗口不便无头截图）。"""
    from PIL import Image, ImageDraw

    from tasklight import popup, skin

    font = skin.load_font(15)
    bold = skin.load_font(15)
    lines = [(content.title, popup.FG)] + [(l, popup.FG) for l in content.lines]
    if content.hint:
        lines.append((content.hint, popup.DIM))
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    text_w = max(round(probe.textlength(t, font=font)) for t, _ in lines)
    line_h, pad = 22, 12
    image = Image.new("RGB", (text_w + pad * 2 + 2, line_h * len(lines) + pad * 2 + 2), popup.BORDER)
    draw = ImageDraw.Draw(image)
    draw.rectangle((1, 1, image.width - 2, image.height - 2), fill=popup.BG)
    for i, (text, color) in enumerate(lines):
        draw.text((pad + 1, pad + 1 + i * line_h), text, font=bold if i == 0 else font, fill=color)
    return image.convert("RGBA")


def export_hover(width=340) -> list[Path]:
    """面板 + 三种悬停浮窗（总览格 / 铭牌 / 行），位置按 hit_regions 与 place_near 算出。"""
    from PIL import Image

    from tasklight import hover, panel

    out = Path(os.environ.get("TEMP", ".")) / "tasklight_preview"
    out.mkdir(parents=True, exist_ok=True)
    rows, perf, balance = session_rows(), fake_perf(), balance_views()["normal"]
    image = panel.render_panel(
        rows, (True,) * len(rows), width, Config(), balance,
        perf=perf, show_header=True, show_gauges=True,
    )
    canvas = Image.new("RGBA", (width + 70 + 3 * 330, max(image.height + 20, 420)), (110, 118, 130, 255))
    canvas.alpha_composite(image, (20, 10))
    regions = {(r.kind, r.index): r for r in panel.hit_regions(len(rows), width, True, True)}
    tips = [
        (panel.KIND_GAUGE, 0, hover.gauge_tip(perf.cells[0])),
        (panel.KIND_BALANCE, 0, hover.balance_tip("渠道：Demo\n余额：$283.32\n今日花费：$160.00")),
        (panel.KIND_ROW, 0, hover.row_tip(rows[0], perf.rows["p-waiting"])),
    ]
    for column, (kind, index, content) in enumerate(tips):
        # 三张浮窗各占一列，免得互相遮挡；真实位置由 place_near 按鼠标算
        y0 = regions[(kind, index)].rect[1]
        canvas.alpha_composite(draw_tip(content), (width + 50 + column * 330, 10 + y0))
    path = out / "hover_tips.png"
    canvas.save(path)
    return [path]


def main():
    if "--export-hover" in sys.argv:
        for path in export_hover():
            print(path)
        return
    if "--export-gauges" in sys.argv:
        for path in export_gauges():
            print(path)
        return
    if "--export-balance" in sys.argv:
        for path in export_balance():
            print(path)
        return
    root = tk.Tk()
    widget = TrafficLightWidget(root, Config())
    index = {"value": 0}

    def cycle():
        widget.render(SEQUENCE[index["value"] % len(SEQUENCE)])
        index["value"] += 1
        root.after(2000, cycle)

    def blink():
        widget.tick_blink()
        root.after(BLINK_TICK_MS, blink)

    cycle()
    blink()
    root.mainloop()


if __name__ == "__main__":
    main()
