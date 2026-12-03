"""TaskLight 主程序。手动启动，托盘右键退出。"""
from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from tasklight import balance_keys, store
from tasklight import config as config_module
from tasklight.balance import BalancePoller
from tasklight.balance_view import build_view, format_details
from tasklight.header import build_perf_view
from tasklight.metrics import MetricsSampler, default_sources
from tasklight.names import NameStore
from tasklight.settings_window import SettingsWindow
from tasklight.state import group_rows, project_pids, resolve, summarize
from tasklight.transcript import (
    TranscriptWatcher,
    clear_interrupted_busy,
    clear_resumed_waiting,
)
from tasklight.tray import TrayIcon
from tasklight.widget import BLINK_TICK_MS, TrafficLightWidget
from tasklight.winproc import (
    claim_single_instance,
    dpi_scale,
    enable_dpi_awareness,
    partition_by_claude,
    snapshot,
)

TICK_MS = 400
SCAN_INTERVAL = 2.0
# 清遗留目录和陈旧槽位是垃圾回收，不是状态判定 —— 没必要跟着 400ms 的刷新节奏跑
PRUNE_INTERVAL = 60.0
CONFIG_SAVE_DEBOUNCE_MS = 400
# Local\ 而非 Global\：单实例是「每个登录会话一个」的语义。用 Global\ 会让
# 多用户同时登录时第二个用户启动不了，也让任何低权限进程能抢占这个名字。
INSTANCE_MUTEX = "Local\\TaskLight.SingleInstance"

CC_SWITCH_DB = Path.home() / ".cc-switch" / "cc-switch.db"
LEGACY_BALANCE_CONFIG = Path.home() / ".cc-switch-widget" / "config.json"


def load_config_migrated(root: Path, legacy_path: Path):
    """读配置并做一次旧余额条迁移；迁移改了配置就落盘，之后不会再触发。"""
    config = config_module.load(root)
    migrated = balance_keys.migrate_legacy(root, legacy_path, config)
    if migrated != config:
        config_module.save(root, migrated)
    return migrated


class App:
    def __init__(self, scale: float = 1.0):
        self._root = tk.Tk()
        self._root.withdraw()
        self._config = load_config_migrated(store.DEFAULT_ROOT, LEGACY_BALANCE_CONFIG)
        self._window = tk.Toplevel(self._root)
        self._names = NameStore(store.DEFAULT_ROOT)
        self._poller: BalancePoller | None = None
        self._widget = TrafficLightWidget(
            self._window,
            self._config,
            on_rename=self._rename_session,
            balance_details=self._balance_details_text,
            scale=scale,
        )
        self._settings = SettingsWindow(self._root, self._config, self._apply_config)
        self._tray = TrayIcon(
            on_toggle=self._toggle_widget,
            on_settings=self._open_settings,
            on_exit=self._request_quit,
            on_refresh_balance=self._refresh_balance,
            on_balance_details=self._show_balance_details,
        )
        self._visible = True
        self._scan_at = 0.0
        self._prune_at = 0.0
        self._save_job = None
        self._saved_refresh = self._config.balance_refresh_seconds
        self._transcripts = TranscriptWatcher()
        self._sampler: MetricsSampler | None = None
        self._sync_poller()
        self._sync_sampler()
        self._window.protocol("WM_DELETE_WINDOW", self.quit)

    def run(self) -> None:
        self._tray.start()
        # 首轮也走 after：刷新出错时窗口照样起来，异常由 Tk 打到 stderr
        self._root.after(0, self._tick)
        self._blink()
        self._root.mainloop()

    def _tick(self) -> None:
        # 先排下一轮再刷新：_refresh 抛异常（如 names.json 被占用）也不能让循环停掉
        self._root.after(TICK_MS, self._tick)
        self._refresh()

    def _refresh(self) -> None:
        now = time.time()
        slots = self._drop_if_claude_gone(store.read_slots(store.DEFAULT_ROOT, now), now)
        slots = clear_resumed_waiting(slots, self._transcripts)
        slots = clear_interrupted_busy(slots, self._transcripts)
        self._prune_stale(now, slots)
        rows = group_rows(slots, self._titles(slots), self._names.all())
        self._widget.render(rows, self._balance_view(now), self._perf_view(slots))
        self._tray.update(resolve(slots), summarize(rows))

    def _titles(self, slots) -> dict[str, str]:
        found = {s.session_id: self._transcripts.title(s.session_id) for s in slots}
        return {sid: title for sid, title in found.items() if title}

    def _balance_view(self, now: float):
        if self._poller is None:
            return None
        return build_view(self._poller.latest, self._config, now)

    def _perf_view(self, slots):
        if self._sampler is None:
            return None
        self._sampler.set_targets(project_pids(slots))
        return build_perf_view(self._sampler.latest)

    def _sync_sampler(self) -> None:
        """两个开关都关就停线程（省掉每 2 秒扫进程表），再开时新建。
        传 default_sources 工厂而不是调用结果：PDH / psutil 冷启动要几秒，得在线程里做。"""
        wanted = self._config.show_system_header or self._config.show_row_gauges
        if wanted and self._sampler is None:
            self._sampler = MetricsSampler(default_sources)
            self._sampler.start()
        elif not wanted and self._sampler is not None:
            self._sampler.stop()
            self._sampler = None

    def _sync_poller(self) -> None:
        """线程不能重启：关掉铭牌就 stop，再打开时新建一个。"""
        if self._config.show_balance and self._poller is None:
            self._poller = BalancePoller(
                db_path=CC_SWITCH_DB,
                get_interval=lambda: self._config.balance_refresh_seconds,
                get_extra_tokens=lambda: balance_keys.load_keys(store.DEFAULT_ROOT),
            )
            self._poller.start()
        elif not self._config.show_balance and self._poller is not None:
            self._poller.stop()
            self._poller = None

    def _refresh_balance(self) -> None:
        self._root.after(0, self._apply_refresh_balance)

    def _apply_refresh_balance(self) -> None:
        if self._poller is not None:
            self._poller.refresh_now()

    def _show_balance_details(self) -> None:
        self._root.after(0, self._display_balance_details)

    def _balance_details_text(self) -> str:
        latest = self._poller.latest if self._poller is not None else None
        return format_details(latest, self._config)

    def _display_balance_details(self) -> None:
        messagebox.showinfo("今日明细", self._balance_details_text())

    def _rename_session(self, session_id: str, name: str) -> None:
        """改名框的回调：落盘后立刻重绘，不等下一个 400ms tick。"""
        try:
            self._names.set(session_id, name, time.time())
        except OSError as exc:
            messagebox.showerror("改名失败", f"names.json 写入失败，名字未保存：\n{exc}")
            return
        self._refresh()

    def _prune_stale(self, now: float, slots) -> None:
        if now - self._prune_at < PRUNE_INTERVAL:
            return
        self._prune_at = now
        store.remove_legacy_marks(store.DEFAULT_ROOT)
        store.remove_stale_slots(store.DEFAULT_ROOT, now)
        self._names.touch([s.session_id for s in slots], now)
        self._names.prune(now)

    def _drop_if_claude_gone(self, slots, now: float):
        """崩溃兜底：按槽位记录的 claude_pid 清掉进程已不在的会话；没记 pid 的
        旧槽位在整机一个 claude.exe 都没有时清掉。

        必须无条件做 —— 若只在「全空闲」时才查，会话在 busy 状态下被强杀
        就会永远停在红灯，而这正是该兜底要防的情况。扫进程约 11ms，按
        SCAN_INTERVAL 节流；被清掉的槽位文件已删，下一轮读不到，不会复活。
        """
        if not slots or now - self._scan_at < SCAN_INTERVAL:
            return slots
        self._scan_at = now
        table = snapshot()
        alive, dead = partition_by_claude(slots, table)
        for slot in dead:
            store.drop_session(store.DEFAULT_ROOT, slot.session_id)
        return alive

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
        self._sync_poller()
        self._sync_sampler()
        if self._save_job is not None:
            self._root.after_cancel(self._save_job)
        self._save_job = self._root.after(CONFIG_SAVE_DEBOUNCE_MS, self._flush_config)

    def _flush_config(self) -> None:
        self._save_job = None
        config_module.save(store.DEFAULT_ROOT, self._config)
        # 间隔改小后轮询线程还在按旧间隔睡，叫醒它重新计时；放在去抖之后，
        # 拖 Spinbox 时才不会每一格都发一次请求
        refresh = self._config.balance_refresh_seconds
        if refresh != self._saved_refresh and self._poller is not None:
            self._poller.refresh_now()
        self._saved_refresh = refresh

    def quit(self) -> None:
        if self._save_job is not None:
            self._root.after_cancel(self._save_job)
            self._flush_config()   # 改完设置直接退出的，别把改动丢了
        if self._poller is not None:
            self._poller.stop()
        if self._sampler is not None:
            self._sampler.stop()
        self._widget.close()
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
    # 必须在创建 Tk 之前：否则 125% 缩放下整块面板被系统按位图拉伸，文字发虚
    scale = dpi_scale() if enable_dpi_awareness() else 1.0
    App(scale).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
