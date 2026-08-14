"""TaskLight 主程序。手动启动，托盘右键退出。"""
from __future__ import annotations

import sys
import time
import tkinter as tk

from tasklight import config as config_module
from tasklight import store
from tasklight.settings_window import SettingsWindow
from tasklight.state import group_rows, resolve, summarize
from tasklight.transcript import TranscriptWatcher, clear_resumed_waiting
from tasklight.tray import TrayIcon
from tasklight.widget import BLINK_TICK_MS, TrafficLightWidget
from tasklight.winproc import any_claude_alive, claim_single_instance, snapshot

TICK_MS = 400
SCAN_INTERVAL = 2.0
# 清孤儿标记是垃圾回收，不是状态判定 —— 没必要跟着 400ms 的刷新节奏跑
PRUNE_INTERVAL = 60.0
CONFIG_SAVE_DEBOUNCE_MS = 400
# Local\ 而非 Global\：单实例是「每个登录会话一个」的语义。用 Global\ 会让
# 多用户同时登录时第二个用户启动不了，也让任何低权限进程能抢占这个名字。
INSTANCE_MUTEX = "Local\\TaskLight.SingleInstance"


class App:
    def __init__(self):
        self._root = tk.Tk()
        self._root.withdraw()
        self._config = config_module.load(store.DEFAULT_ROOT)
        self._window = tk.Toplevel(self._root)
        self._widget = TrafficLightWidget(self._window, self._config)
        self._settings = SettingsWindow(self._root, self._config, self._apply_config)
        self._tray = TrayIcon(
            on_toggle=self._toggle_widget,
            on_settings=self._open_settings,
            on_exit=self._request_quit,
        )
        self._visible = True
        self._scan_at = 0.0
        self._prune_at = 0.0
        self._save_job = None
        self._transcripts = TranscriptWatcher()
        self._window.protocol("WM_DELETE_WINDOW", self.quit)

    def run(self) -> None:
        self._tray.start()
        self._tick()
        self._blink()
        self._root.mainloop()

    def _tick(self) -> None:
        now = time.time()
        slots = self._drop_if_claude_gone(store.read_slots(store.DEFAULT_ROOT, now), now)
        slots = clear_resumed_waiting(slots, self._transcripts)
        self._prune_marks(slots, now)
        rows = group_rows(slots)
        self._widget.render(rows)
        self._tray.update(resolve(slots), summarize(rows))
        self._root.after(TICK_MS, self._tick)

    def _prune_marks(self, slots, now: float) -> None:
        if now - self._prune_at < PRUNE_INTERVAL:
            return
        self._prune_at = now
        store.prune_orphans(store.DEFAULT_ROOT, {s.session_id for s in slots}, now)

    def _drop_if_claude_gone(self, slots, now: float):
        """崩溃兜底：一个 claude.exe 都不在了就清空槽位。

        必须无条件做 —— 若只在「全空闲」时才查，会话在 busy 状态下被强杀
        就会永远停在红灯，而这正是该兜底要防的情况。扫进程约 11ms，按
        SCAN_INTERVAL 节流。
        """
        if not slots or now - self._scan_at < SCAN_INTERVAL:
            return slots
        self._scan_at = now
        if any_claude_alive(snapshot()):
            return slots
        store.clear_all(store.DEFAULT_ROOT)
        return []

    def _blink(self) -> None:
        self._widget.tick_blink()
        self._root.after(BLINK_TICK_MS, self._blink)

    # ---------- 托盘回调：都转回主线程再碰 tkinter ----------

    def _toggle_widget(self) -> None:
        self._root.after(0, self._apply_toggle)

    def _apply_toggle(self) -> None:
        self._visible = not self._visible
        self._widget.show() if self._visible else self._widget.hide()

    def _open_settings(self) -> None:
        self._root.after(0, lambda: self._settings.open(self._config))

    def _request_quit(self) -> None:
        self._root.after(0, self.quit)

    def _apply_config(self, config) -> None:
        """预览立刻生效，落盘等你停手 —— 拖一次滑块要触发约 200 次回调，
        每次都写盘就是 200 次 mkdir+write+replace 压在 GUI 线程上。"""
        self._config = config
        self._widget.set_config(config)
        if self._save_job is not None:
            self._root.after_cancel(self._save_job)
        self._save_job = self._root.after(CONFIG_SAVE_DEBOUNCE_MS, self._flush_config)

    def _flush_config(self) -> None:
        self._save_job = None
        config_module.save(store.DEFAULT_ROOT, self._config)

    def quit(self) -> None:
        if self._save_job is not None:
            self._root.after_cancel(self._save_job)
            self._flush_config()   # 改完设置直接退出的，别把改动丢了
        self._tray.stop()
        self._root.destroy()


def main() -> int:
    if not claim_single_instance(INSTANCE_MUTEX):
        # 走 pythonw 启动时没有控制台，print 看不见，必须弹窗告知
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            0, "TaskLight 已在运行。\n托盘图标右键可退出现有实例。", "TaskLight", 0x40
        )
        return 1
    App().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
