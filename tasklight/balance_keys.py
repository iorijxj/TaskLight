"""额外 key 的独立存储，以及从旧余额小工具迁移配置的一次性逻辑。

key 是凭证，单独放 balance_keys.json，不进 config.json：设置窗口不显示也不编辑它，
config.json 也就不会因为导出、截图、提交而带出 key。
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path

from . import config as cfg

KEYS_FILE = "balance_keys.json"
_LIMIT_KEY = "balance_daily_limit_usd"
_REFRESH_KEY = "balance_refresh_seconds"


def _clean(tokens) -> list[str]:
    if not isinstance(tokens, list):
        return []
    return [t for t in tokens if isinstance(t, str) and t]


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_keys(root: Path) -> list[str]:
    data = _read_json(root / KEYS_FILE)
    return _clean(data.get("extraTokens")) if isinstance(data, dict) else []


def save_keys(root: Path, tokens: list[str]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    path = root / KEYS_FILE
    tmp = path.with_name(f"{KEYS_FILE}.{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps({"extraTokens": _clean(tokens)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def migrate_legacy(root: Path, legacy_path: Path, config: cfg.Config) -> cfg.Config:
    """从旧小工具的配置迁一次；旧文件只读，不删不改。返回需要写回的 Config。

    「config.json 里还没有」看原始 json 有没有这个键，而不是看值是否等于默认值：
    用户可能就是把值设成了默认值。
    """
    legacy = _read_json(legacy_path)
    if not isinstance(legacy, dict):
        return config
    if not (root / KEYS_FILE).exists():
        save_keys(root, _clean(legacy.get("extraTokens")))

    saved = _read_json(root / cfg.CONFIG_FILE)
    present = saved if isinstance(saved, dict) else {}
    patch = {}
    if _LIMIT_KEY not in present and "dailyLimitUsd" in legacy:
        patch[_LIMIT_KEY] = legacy["dailyLimitUsd"]
    if _REFRESH_KEY not in present and "refreshSeconds" in legacy:
        patch[_REFRESH_KEY] = legacy["refreshSeconds"]
    if not patch:
        return config
    return cfg.from_dict({**asdict(config), **patch})
