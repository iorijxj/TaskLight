"""闪烁与文字样式配置。存 ~/.claude/tasklight/config.json，读不到就用默认值。"""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path

CONFIG_FILE = "config.json"
MIN_INTERVAL_MS = 100
MAX_INTERVAL_MS = 3000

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
