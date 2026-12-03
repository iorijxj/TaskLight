"""余额铭牌的显示状态：把轮询结果 + 配置 + 当前时间折成一个不可变 view，纯函数、不碰 GUI。"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .balance import (
    BalanceError,
    BalanceResult,
    format_money,
    format_tokens,
)
from .config import Config

STALE_SECONDS = 180
WARN_RATIO = 0.8
FULL_RATIO = 1.0

TONE_GREEN = "green"
TONE_ORANGE = "orange"
TONE_RED = "red"

PENDING_TEXT = "正在读取 CC-Switch…"


@dataclass(frozen=True)
class BalanceView:
    text: str
    ratio: float  # 进度条填充比例，0~1
    tone: str
    stale: bool = False


def _tone_for(ratio: float) -> str:
    if ratio >= FULL_RATIO:
        return TONE_RED
    if ratio >= WARN_RATIO:
        return TONE_ORANGE
    return TONE_GREEN


def build_view(result: BalanceResult | None, config: Config, now: float) -> BalanceView:
    if result is None:
        # 还没数据：灰暗的占位，别让它看上去像正常数值
        return BalanceView(PENDING_TEXT, 0.0, TONE_GREEN, stale=True)
    if isinstance(result, BalanceError):
        # 不用 ⚠：铭牌字体微软雅黑没有这个字形，会画成方块
        return BalanceView(f"异常 · {result.message}", 0.0, TONE_ORANGE)
    limit = config.balance_daily_limit_usd
    raw = result.today_cost / limit
    text = (
        f"{format_money(result.balance)} · 今日 "
        f"{format_money(result.today_cost)}/{format_money(limit)} · {round(raw * 100)}%"
    )
    return BalanceView(text, min(1.0, max(0.0, raw)), _tone_for(raw), now - result.at > STALE_SECONDS)


def format_details(result: BalanceResult | None, config: Config) -> str:
    """托盘「今日明细」弹窗的正文，内容与原余额条的 _show_details 一致。"""
    if result is None:
        return "暂无数据"
    if isinstance(result, BalanceError):
        return f"⚠ {result.message}"
    limit = config.balance_daily_limit_usd
    updated = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(result.at))
    lines = [
        f"渠道：{result.provider}（统计 {result.key_count} 把 key）",
        f"余额：{format_money(result.balance)}",
        f"今日花费：{format_money(result.today_cost)}",
        f"每日上限：{format_money(limit)}",
        f"剩余额度：{format_money(max(0.0, limit - result.today_cost))}",
        f"今日请求数：{result.requests}",
        f"今日 tokens：{format_tokens(result.tokens)}",
        f"速率：{result.rpm:g} RPM / {format_tokens(result.tpm)} TPM",
        f"更新时间：{updated}",
    ]
    return "\n".join(lines)
