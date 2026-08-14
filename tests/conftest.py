import tkinter as tk

import pytest

from tasklight.config import Config
from tasklight.widget import TrafficLightWidget


@pytest.fixture(scope="session")
def tk_root():
    """整个测试会话共用一个 Tk：反复 Tk()+destroy() 会让 Tcl 解释器失效
    （报 invalid command name "tcl_findLibrary"）。scope 必须是 session ——
    用 module 的话两个测试模块各建一个 Tk，实测约三成的运行会挂在第二个上。"""
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def widget(tk_root, monkeypatch):
    # 别让测试读到真实的窗口位置配置
    monkeypatch.setattr("tasklight.store.load_window", lambda *_a, **_k: None)
    holder = tk.Toplevel(tk_root)
    w = TrafficLightWidget(holder, Config())
    w._hwnd = 0  # 让 _paint 直接返回，不碰 Win32
    yield w
    holder.destroy()
