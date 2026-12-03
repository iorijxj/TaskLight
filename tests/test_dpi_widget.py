"""开启 DPI 感知后 Tk 用物理像素；window.json 仍按逻辑像素存，
这样升级前后窗口的视觉大小和位置不变。"""
import tkinter as tk

import pytest

from tasklight import store
from tasklight.config import Config
from tasklight.widget import DEFAULT_WIDTH, EDGE, MAX_WIDTH, TrafficLightWidget


def make(tk_root, monkeypatch, saved, scale):
    seen = {}

    def fake_load(_root, on_screen):
        seen["on_screen"] = on_screen
        return saved

    monkeypatch.setattr(store, "load_window", fake_load)
    holder = tk.Toplevel(tk_root)
    widget = TrafficLightWidget(holder, Config(), scale=scale)
    widget._hwnd = 0
    return widget, holder, seen


def test_读回的逻辑宽度按缩放换成物理宽度(tk_root, monkeypatch):
    widget, holder, seen = make(tk_root, monkeypatch, {"x": 100, "y": 40, "width": 340}, 1.25)
    try:
        assert widget._width == 425
    finally:
        holder.destroy()


def test_存档坐标换成物理像素再判断在不在显示器上(tk_root, monkeypatch):
    asked = []
    monkeypatch.setattr(
        "tasklight.winproc.point_on_monitor", lambda x, y: asked.append((x, y)) or True
    )
    widget, holder, seen = make(tk_root, monkeypatch, None, 1.25)
    try:
        assert seen["on_screen"](3267, 486) is True
        assert asked == [(4084, 608)]
    finally:
        holder.destroy()


def test_没有存档时默认宽度也按缩放放大(tk_root, monkeypatch):
    widget, holder, _ = make(tk_root, monkeypatch, None, 1.5)
    try:
        assert widget._width == round(DEFAULT_WIDTH * 1.5)
    finally:
        holder.destroy()


def test_宽度上限按逻辑像素算(tk_root, monkeypatch):
    widget, holder, _ = make(tk_root, monkeypatch, {"x": 0, "y": 0, "width": 99999}, 1.25)
    try:
        assert widget._width == round(MAX_WIDTH * 1.25)
    finally:
        holder.destroy()


def test_存档时换回逻辑像素(tk_root, monkeypatch):
    widget, holder, _ = make(tk_root, monkeypatch, {"x": 100, "y": 40, "width": 340}, 1.25)
    saved = []
    monkeypatch.setattr(store, "save_window", lambda _r, x, y, w: saved.append((x, y, w)))
    monkeypatch.setattr(holder, "winfo_x", lambda: 125)
    monkeypatch.setattr(holder, "winfo_y", lambda: 50)
    try:
        widget._remember_geometry()
        assert saved == [(100, 40, 340)]
    finally:
        holder.destroy()


@pytest.mark.parametrize("scale", [1.0, 1.25])
def test_边缘把手宽度按缩放放大(tk_root, monkeypatch, scale):
    widget, holder, _ = make(tk_root, monkeypatch, None, scale)
    try:
        mid_y = widget._height() // 2
        edge = round(EDGE * scale)
        assert widget._edge_at(edge - 1, mid_y) == "w"
        assert widget._edge_at(edge, mid_y) == ""
    finally:
        holder.destroy()
