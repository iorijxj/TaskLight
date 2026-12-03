"""CC-Switch 余额 / 今日用量的数据层（移植自 balance-widget）。

只读 CC-Switch 本地库拿当前渠道的网关和凭证，轮询其 /v1/usage。
凭证只在内存里用：不落盘、不打日志、不进任何报错文案。
采样线程不碰 tkinter，只产出不可变快照，由主线程读 `latest`（引用替换是原子的）。
"""
from __future__ import annotations

import http.client
import json
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

HTTP_TIMEOUT = 20
MIN_REFRESH_SECONDS = 5
# 防御：配置层已夹到 3600，这里再夹一次，防止别处传来超大值让 wait 溢出
MAX_REFRESH_SECONDS = 3600
_SUMMED_FIELDS = ("today_cost", "requests", "tokens", "rpm", "tpm")


@dataclass(frozen=True)
class BalanceSnapshot:
    provider: str
    balance: float | None
    unit: str
    today_cost: float
    requests: int
    tokens: int
    rpm: float
    tpm: float
    at: float
    key_count: int = 1


@dataclass(frozen=True)
class BalanceError:
    message: str
    at: float


BalanceResult = BalanceSnapshot | BalanceError


def read_current_provider(db_path: Path) -> tuple[str, str, str]:
    """返回 (渠道名, 网关地址, token)。每次都重新打开，CC-Switch 里切渠道后自动跟着变。"""
    uri = f"file:{Path(db_path).as_posix()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        row = db.execute(
            "SELECT name, settings_config FROM providers "
            "WHERE app_type = 'claude' AND is_current = 1 LIMIT 1"
        ).fetchone()
    if row is None:
        raise LookupError("CC-Switch 中没有选中的 Claude provider")

    name, raw_config = row
    config = json.loads(raw_config) if raw_config else {}
    env = (config.get("env") if isinstance(config, dict) else None) or {}
    base_url = env.get("ANTHROPIC_BASE_URL")
    token = env.get("ANTHROPIC_AUTH_TOKEN")
    if not isinstance(base_url, str) or not isinstance(token, str) or not base_url or not token:
        raise LookupError(f"渠道「{name}」未配置网关地址或凭证")
    # 系统边界：库是别的程序写的，拒掉 file:// 之类的怪地址，不发请求
    if not base_url.startswith(("http://", "https://")):
        raise LookupError(f"渠道「{name}」的渠道网关地址不合法")
    return name, base_url.rstrip("/"), token


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib 跟随重定向时会把 Authorization 原样带到新地址（跨域、降级 http 都照带），
    一次跳转就能把 token 送给第三方。这里不跟随，3xx 直接以 HTTPError 抛出。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_usage(base_url: str, token: str) -> dict:
    request = urllib.request.Request(
        f"{base_url}/v1/usage", headers={"Authorization": f"Bearer {token}"}
    )
    # 网关常是内网或自建地址，走系统代理反而连不上
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=HTTP_TIMEOUT) as response:
        return json.loads(response.read())


def _number(value, default=0):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def parse_snapshot(payload: dict, provider: str, at: float | None = None) -> BalanceSnapshot:
    """把接口响应收敛成面板需要的几个字段。"""
    if not isinstance(payload, dict):
        raise ValueError("用量接口返回格式不正确")
    # 网关是第三方的：字段类型不对时按缺失处理，不能让 AttributeError 打死轮询线程
    usage = _mapping(payload.get("usage"))
    today = _mapping(usage.get("today"))
    balance = payload.get("remaining")
    if balance is None:
        balance = payload.get("balance")
    return BalanceSnapshot(
        provider=provider,
        balance=_number(balance, None),
        unit=payload.get("unit") or "USD",
        today_cost=_number(today.get("cost"), 0.0),
        requests=_number(today.get("requests")),
        tokens=_number(today.get("total_tokens")),
        rpm=_number(usage.get("rpm")),
        tpm=_number(usage.get("tpm")),
        at=time.time() if at is None else at,
    )


def merge_snapshots(
    primary: BalanceSnapshot, extras: list[BalanceSnapshot]
) -> BalanceSnapshot:
    """同账号多把 key：余额是账号级只取一份，今日用量与速率按 key 累加。"""
    summed = {
        name: getattr(primary, name) + sum(getattr(e, name) for e in extras)
        for name in _SUMMED_FIELDS
    }
    return replace(primary, **summed, key_count=1 + len(extras))


def format_money(value: float | None) -> str:
    if value is None:
        return "--"
    return f"${value:,.2f}"


def format_tokens(value: float) -> str:
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if value >= limit:
            return f"{value / limit:.1f}{suffix}"
    return str(int(value))


def _scrub(message: str, tokens: list[str]) -> str:
    """兜底：万一哪个异常信息带出了凭证，也不让它进文案。"""
    for token in tokens:
        if token:
            message = message.replace(token, "***")
    return message


class BalancePoller(threading.Thread):
    """后台轮询线程；最新结果放在 `latest`，主线程直接读。"""

    def __init__(
        self,
        db_path: Path,
        get_interval: Callable[[], float],
        get_extra_tokens: Callable[[], list[str]],
        fetch: Callable[[str, str], dict] = fetch_usage,
        clock: Callable[[], float] = time.time,
    ) -> None:
        super().__init__(daemon=True, name="balance-poller")
        self._db_path = db_path
        self._fetch = fetch
        self._get_interval = get_interval
        self._get_extra_tokens = get_extra_tokens
        self._clock = clock
        self._wake = threading.Event()
        self._stopped = threading.Event()
        self.latest: BalanceResult | None = None

    def refresh_now(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stopped.set()
        self._wake.set()

    def run(self) -> None:
        while not self._stopped.is_set():
            self.latest = self.poll_once()
            interval = max(MIN_REFRESH_SECONDS, self._get_interval())
            self._wake.wait(timeout=min(interval, MAX_REFRESH_SECONDS))
            self._wake.clear()

    def poll_once(self) -> BalanceResult:
        tokens: list[str] = []
        try:
            name, base_url, token = read_current_provider(self._db_path)
            tokens = [token]
            primary = parse_snapshot(self._fetch(base_url, token), name, self._clock())
            extra_tokens = list(dict.fromkeys(
                t for t in self._get_extra_tokens() if t and t != token
            ))
            tokens += extra_tokens
            extras = [
                parse_snapshot(self._fetch(base_url, t), name, self._clock())
                for t in extra_tokens
            ]
            return merge_snapshots(primary, extras)
        except urllib.error.HTTPError as exc:
            return BalanceError(f"HTTP {exc.code}", self._clock())
        except urllib.error.URLError as exc:
            return BalanceError(_scrub(f"网络不可达 {exc.reason}", tokens), self._clock())
        except http.client.HTTPException as exc:
            # IncompleteRead / BadStatusLine 不是 OSError，漏接会直接结束轮询线程
            return BalanceError(f"响应不完整 {type(exc).__name__}", self._clock())
        except (LookupError, sqlite3.Error, OSError, ValueError) as exc:
            return BalanceError(_scrub(str(exc), tokens), self._clock())
        except Exception as exc:  # noqa: BLE001 —— 网关和库都是外部的，线程不能死
            message = f"{type(exc).__name__}: {exc}"
            return BalanceError(_scrub(message, tokens), self._clock())
