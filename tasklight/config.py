"""闪烁与文字样式配置。存 ~/.claude/tasklight/config.json，读不到就用默认值。"""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path

CONFIG_FILE = "config.json"
MIN_INTERVAL_MS = 100
MAX_INTERVAL_MS = 3000
MIN_BALANCE_LIMIT_USD = 0.01
MIN_BALANCE_REFRESH_SECONDS = 5
# 上限：手改配置写个天文数字会让轮询线程几乎永远睡死，设置窗口 Spinbox 也共用它
MAX_BALANCE_REFRESH_SECONDS = 3600

_HEX_COLOR = re.compile(r"^#[0-9a-f]{6}$")


@dataclass(frozen=True)
class Config:
    blink_normal_ms: int = 600
    blink_fast_ms: int = 250
    # 常驻服务是「不用管我」的状态，默认闪得比常规慢，免得抢走真后台任务的注意力
    blink_service_ms: int = 1200
    blink_busy: bool = True
    blink_background: bool = True
    blink_service: bool = True
    text_color: str = "#ffffff"
    text_stroke_color: str = "#000000"
    text_backplate: bool = False
    show_balance: bool = True
    balance_daily_limit_usd: float = 300.0
    balance_refresh_seconds: int = 30
    show_system_header: bool = True
    show_row_gauges: bool = True


def _clamp_interval(value: int, fallback: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(MIN_INTERVAL_MS, min(MAX_INTERVAL_MS, number))


def _valid_color(value, fallback: str) -> str:
    """只收 #rrggbb：这个值会直接喂给 PIL 和 tk 色盘，宽容格式两头都要适配，不值。"""
    if not isinstance(value, str):
        return fallback
    normalized = value.strip().lower()
    return normalized if _HEX_COLOR.match(normalized) else fallback


def _valid_limit(value, fallback: float) -> float:
    """每日上限要当除数用：非数字、<0.01、nan/inf 一律退回默认。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    number = float(value)
    if not math.isfinite(number) or number < MIN_BALANCE_LIMIT_USD:
        return fallback
    return number


def _valid_refresh(value, fallback: int) -> int:
    """余额刷新间隔：夹到 [5, 3600]（低了刷爆网关，高了线程睡死），非数字退回默认。"""
    if isinstance(value, bool):
        return fallback
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return fallback
    return min(MAX_BALANCE_REFRESH_SECONDS, max(MIN_BALANCE_REFRESH_SECONDS, number))


def from_dict(data: dict) -> Config:
    """逐字段校验，坏值退回默认 —— 配置文件是用户可手改的，不能信。"""
    defaults = Config()
    if not isinstance(data, dict):
        return defaults
    return Config(
        blink_normal_ms=_clamp_interval(
            data.get("blink_normal_ms"), defaults.blink_normal_ms
        ),
        blink_fast_ms=_clamp_interval(data.get("blink_fast_ms"), defaults.blink_fast_ms),
        blink_service_ms=_clamp_interval(
            data.get("blink_service_ms"), defaults.blink_service_ms
        ),
        blink_busy=bool(data.get("blink_busy", defaults.blink_busy)),
        blink_background=bool(data.get("blink_background", defaults.blink_background)),
        blink_service=bool(data.get("blink_service", defaults.blink_service)),
        text_color=_valid_color(data.get("text_color"), defaults.text_color),
        text_stroke_color=_valid_color(
            data.get("text_stroke_color"), defaults.text_stroke_color
        ),
        text_backplate=bool(data.get("text_backplate", defaults.text_backplate)),
        show_balance=bool(data.get("show_balance", defaults.show_balance)),
        balance_daily_limit_usd=_valid_limit(
            data.get("balance_daily_limit_usd"), defaults.balance_daily_limit_usd
        ),
        balance_refresh_seconds=_valid_refresh(
            data.get("balance_refresh_seconds"), defaults.balance_refresh_seconds
        ),
        show_system_header=bool(
            data.get("show_system_header", defaults.show_system_header)
        ),
        show_row_gauges=bool(data.get("show_row_gauges", defaults.show_row_gauges)),
    )


def load(root: Path) -> Config:
    try:
        raw = json.loads((root / CONFIG_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Config()
    return from_dict(raw)


def save(root: Path, config: Config) -> None:
    root.mkdir(parents=True, exist_ok=True)
    path = root / CONFIG_FILE
    tmp = path.with_name(f"{CONFIG_FILE}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(asdict(config), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def field_names() -> tuple[str, ...]:
    return tuple(f.name for f in fields(Config))
