"""双击某一行弹出的改名小框：回车确定、Esc 或失焦取消，清空 = 恢复自动名。"""
from __future__ import annotations

import tkinter as tk
from typing import Callable

from . import popup

ENTRY_BG = "#1b1c20"
ENTRY_WIDTH = 28
# 弹出后要等焦点真的落到输入框上才能开始监听失焦：窗口刚映射时焦点还在别处，
# 立刻绑 <FocusOut> 会让框一出来就被自己取消
FOCUS_ARM_MS = 150


class RenameDialog:
    def __init__(self, root: tk.Misc, on_submit: Callable[[str, str], None]):
        self._root = root
        self._on_submit = on_submit
        self._window: tk.Toplevel | None = None
        self._entry: tk.Entry | None = None
        self._key = ""
        self._arm_job: str | None = None

    @property
    def is_open(self) -> bool:
        return self._window is not None

    def open(self, key: str, display_name: str, current: str, x_root: int, y_root: int) -> None:
        self.close()
        self._key = key
        window, body = popup.create_popup(self._root)
        self._window = window
        self._text(body, f"显示名 · {display_name}", popup.FG)
        entry = tk.Entry(
            body, width=ENTRY_WIDTH, bg=ENTRY_BG, fg=popup.FG, insertbackground=popup.FG,
            relief="flat", highlightthickness=1, highlightbackground=popup.BORDER,
            highlightcolor=popup.DIM, font=(popup.FONT_FAMILY, popup.FONT_SIZE),
        )
        entry.pack(fill="x", pady=(popup.PAD // 2, popup.PAD // 2))
        entry.insert(0, current)
        entry.select_range(0, "end")
        self._entry = entry
        self._text(body, "清空 = 恢复自动名 · 回车确定 · Esc 取消", popup.DIM)
        entry.bind("<Return>", lambda _e: self.submit())
        window.bind("<Escape>", lambda _e: self.close())
        entry.bind("<Escape>", lambda _e: self.close())
        self._place(window, x_root, y_root)
        entry.focus_force()
        self._arm_job = self._root.after(FOCUS_ARM_MS, self._arm_focus_out)

    def submit(self) -> None:
        if self._entry is None:
            return
        key, text = self._key, self._entry.get()
        self.close()
        self._on_submit(key, text)

    def close(self) -> None:
        if self._arm_job is not None:
            self._root.after_cancel(self._arm_job)
            self._arm_job = None
        if self._window is not None:
            self._window.destroy()
        self._window = None
        self._entry = None

    def _arm_focus_out(self) -> None:
        self._arm_job = None
        if self._entry is not None:
            self._entry.bind("<FocusOut>", lambda _e: self.close())

    def _text(self, parent: tk.Misc, text: str, color: str) -> None:
        tk.Label(
            parent, text=text, fg=color, bg=popup.BG, anchor="w",
            font=(popup.FONT_FAMILY, popup.FONT_SIZE),
        ).pack(fill="x")

    def _place(self, window: tk.Toplevel, x_root: int, y_root: int) -> None:
        window.update_idletasks()
        w, h = window.winfo_reqwidth(), window.winfo_reqheight()
        x, y = popup.place_near(x_root, y_root, w, h, popup.bounds_at(self._root, x_root, y_root))
        window.geometry(f"+{x}+{y}")
        window.deiconify()
        window.lift()
