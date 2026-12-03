"""悬停浮窗：鼠标在同一目标上停约 0.4 秒后出现，移开 / 按下 / 拖动时立即消失。"""
from __future__ import annotations

import tkinter as tk
from typing import Callable

from . import popup
from .hover import TipContent

HOVER_DELAY_MS = 400

# (种类, 序号)，如 ("row", 2)；None 表示鼠标不在任何可悬停区域
Target = tuple[str, int] | None


class HoverTip:
    """content_for(target) 每次现取内容：数值刷新后调 refresh() 就能原地更新。"""

    def __init__(self, root: tk.Misc, content_for: Callable[[Target], TipContent | None]):
        self._root = root
        self._content_for = content_for
        self._window: tk.Toplevel | None = None
        self._body: tk.Frame | None = None
        self._labels: list[tk.Label] = []
        self._shown: TipContent | None = None
        self._target: Target = None
        self._job: str | None = None
        self._pos = (0, 0)

    @property
    def visible(self) -> bool:
        return self._shown is not None

    @property
    def pending(self) -> bool:
        return self._job is not None

    def on_move(self, target: Target, x_root: int, y_root: int) -> None:
        self._pos = (x_root, y_root)
        if target == self._target:
            return
        self.hide()
        self._target = target
        if target is not None:
            self._job = self._root.after(HOVER_DELAY_MS, self._show)

    def hide(self) -> None:
        """隐藏并取消尚未触发的 after：否则销毁后它还会在已经不存在的窗口上回调。"""
        if self._job is not None:
            self._root.after_cancel(self._job)
            self._job = None
        self._target = None
        self._shown = None
        if self._window is not None:
            self._window.withdraw()

    def close(self) -> None:
        self.hide()
        if self._window is not None:
            self._window.destroy()
            self._window = None
            self._labels = []

    def refresh(self) -> None:
        if not self.visible:
            return
        content = self._content_for(self._target)
        if content is None:
            self.hide()
        elif content != self._shown:
            self._render(content)

    def _show(self) -> None:
        self._job = None
        content = self._content_for(self._target)
        if content is None:
            # 内容暂时取不到（如余额还没拉到）：忘掉目标，同一处再动一下就会重试
            self._target = None
            return
        self._render(content)

    def _render(self, content: TipContent) -> None:
        if self._window is None:
            self._window, self._body = popup.create_popup(self._root)
        for label in self._labels:
            label.destroy()
        self._labels = [self._label(content.title, popup.FG, bold=True)]
        self._labels += [self._label(line, popup.FG) for line in content.lines]
        if content.hint:
            self._labels.append(self._label(content.hint, popup.DIM))
        self._shown = content
        self._window.update_idletasks()
        w, h = self._window.winfo_reqwidth(), self._window.winfo_reqheight()
        x, y = popup.place_near(*self._pos, w, h, popup.bounds_at(self._root, *self._pos))
        self._window.geometry(f"+{x}+{y}")
        self._window.deiconify()
        self._window.lift()

    def _label(self, text: str, color: str, bold: bool = False) -> tk.Label:
        font = (popup.FONT_FAMILY, popup.FONT_SIZE, "bold" if bold else "normal")
        label = tk.Label(
            self._body, text=text, fg=color, bg=popup.BG, font=font, anchor="w", justify="left"
        )
        label.pack(fill="x")
        return label
