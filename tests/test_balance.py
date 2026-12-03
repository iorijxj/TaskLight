import json
import sqlite3
import time
import urllib.error

import pytest

from tasklight import balance as bal

TOKEN = "sk-secret-主-token-123"
EXTRA = "sk-secret-extra-456"
BASE = "https://gw.example.com"


def make_db(tmp_path, rows):
    path = tmp_path / "cc-switch.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE providers (name TEXT, settings_config TEXT, app_type TEXT, is_current INTEGER)"
    )
    for name, config, app_type, current in rows:
        db.execute("INSERT INTO providers VALUES (?,?,?,?)", (name, json.dumps(config), app_type, current))
    db.commit()
    db.close()
    return path


def env(url=BASE, token=TOKEN):
    env_vars = {}
    if url is not None:
        env_vars["ANTHROPIC_BASE_URL"] = url
    if token is not None:
        env_vars["ANTHROPIC_AUTH_TOKEN"] = token
    return {"env": env_vars}


def current_db(tmp_path, **kwargs):
    return make_db(tmp_path, [
        ("别的", env(token="other"), "claude", 0),
        ("渠道A", env(**kwargs), "claude", 1),
        ("codex", env(token="codex"), "codex", 1),
    ])


def payload(cost=1.5, requests=3, tokens=100, rpm=2, tpm=50, remaining=10.0):
    return {
        "remaining": remaining,
        "unit": "USD",
        "usage": {"today": {"cost": cost, "requests": requests, "total_tokens": tokens}, "rpm": rpm, "tpm": tpm},
    }


def make_poller(db, fetch, extras=(), clock=lambda: 1000.0):
    return bal.BalancePoller(db, lambda: 30, lambda: list(extras), fetch=fetch, clock=clock)


def test_读出当前渠道(tmp_path):
    name, base, token = bal.read_current_provider(current_db(tmp_path, url=BASE + "/"))
    assert (name, base, token) == ("渠道A", BASE, TOKEN)


def test_没有选中渠道报错(tmp_path):
    db = make_db(tmp_path, [("x", env(), "claude", 0)])
    with pytest.raises(LookupError, match="没有选中的 Claude provider"):
        bal.read_current_provider(db)


def test_缺token报错且不含token(tmp_path):
    with pytest.raises(LookupError, match="渠道「渠道A」未配置网关地址或凭证"):
        bal.read_current_provider(current_db(tmp_path, token=None))


def test_缺网关地址报错(tmp_path):
    with pytest.raises(LookupError, match="未配置网关地址或凭证"):
        bal.read_current_provider(current_db(tmp_path, url=None))


def test_网关地址不合法不发请求(tmp_path):
    calls = []
    poller = make_poller(current_db(tmp_path, url="file:///etc/passwd"), lambda b, t: calls.append(t))
    result = poller.poll_once()
    assert isinstance(result, bal.BalanceError)
    assert "渠道网关地址不合法" in result.message
    assert calls == []
    assert TOKEN not in result.message


def test_remaining和balance两种字段都识别():
    a = bal.parse_snapshot({"remaining": 5.0}, "p", at=1.0)
    b = bal.parse_snapshot({"balance": 7.0}, "p", at=1.0)
    assert (a.balance, b.balance) == (5.0, 7.0)
    assert a.unit == "USD"


def test_缺字段时用零值():
    s = bal.parse_snapshot({}, "p", at=1.0)
    assert s.balance is None and s.today_cost == 0.0 and s.requests == 0


def test_返回非字典报错():
    with pytest.raises(ValueError):
        bal.parse_snapshot([1], "p")


def test_多key合计余额只算一份():
    a = bal.parse_snapshot(payload(cost=1, requests=1, tokens=10, rpm=1, tpm=5, remaining=100), "p", 1.0)
    b = bal.parse_snapshot(payload(cost=2, requests=2, tokens=20, rpm=2, tpm=6, remaining=100), "p", 1.0)
    merged = bal.merge_snapshots(a, [b])
    assert merged.balance == 100
    assert (merged.today_cost, merged.requests, merged.tokens, merged.rpm, merged.tpm) == (3, 3, 30, 3, 11)
    assert merged.key_count == 2
    assert a.key_count == 1  # 不就地修改


def test_轮询多key且去重并排除主key(tmp_path):
    seen = []

    def fetch(base, token):
        seen.append(token)
        return payload()

    poller = make_poller(current_db(tmp_path), fetch, extras=[EXTRA, EXTRA, TOKEN, ""])
    result = poller.poll_once()
    assert seen == [TOKEN, EXTRA]
    assert result.key_count == 2
    assert result.today_cost == 3.0
    assert result.at == 1000.0


def test_任何一把key失败整轮报错且不含token(tmp_path):
    def fetch(base, token):
        if token == EXTRA:
            raise urllib.error.HTTPError(base, 401, "no", None, None)
        return payload()

    result = make_poller(current_db(tmp_path), fetch, extras=[EXTRA]).poll_once()
    assert result == bal.BalanceError("HTTP 401", 1000.0)


def test_网络不可达文案(tmp_path):
    def fetch(base, token):
        raise urllib.error.URLError("超时")

    result = make_poller(current_db(tmp_path), fetch).poll_once()
    assert result.message == "网络不可达 超时"


def test_异常信息带出token时被抹掉(tmp_path):
    def fetch(base, token):
        raise urllib.error.URLError(f"连接 {token} 失败")

    result = make_poller(current_db(tmp_path), fetch).poll_once()
    assert TOKEN not in result.message
    assert "网络不可达" in result.message


def test_各类报错文案都不含token(tmp_path):
    for i, kwargs in enumerate([{"token": None}, {"url": "ftp://x"}]):
        sub = tmp_path / str(i)
        sub.mkdir()
        result = make_poller(current_db(sub, **kwargs), lambda b, t: payload()).poll_once()
        assert isinstance(result, bal.BalanceError)
        assert TOKEN not in result.message
    result = make_poller(tmp_path / "missing.db", lambda b, t: payload()).poll_once()
    assert TOKEN not in result.message


def test_库文件不存在时报错而不崩(tmp_path):
    result = make_poller(tmp_path / "none.db", lambda b, t: payload()).poll_once()
    assert isinstance(result, bal.BalanceError)


def test_refresh_now立刻触发下一轮(tmp_path):
    count = []
    poller = make_poller(current_db(tmp_path), lambda b, t: count.append(1) or payload())
    poller.start()
    try:
        deadline = time.time() + 2
        while len(count) < 1 and time.time() < deadline:
            time.sleep(0.01)
        poller.refresh_now()
        while len(count) < 2 and time.time() < deadline:
            time.sleep(0.01)
        assert len(count) >= 2
        assert isinstance(poller.latest, bal.BalanceSnapshot)
    finally:
        poller.stop()


def test_stop后一秒内退出(tmp_path):
    poller = make_poller(current_db(tmp_path), lambda b, t: payload())
    poller.start()
    time.sleep(0.1)
    poller.stop()
    poller.join(timeout=1)
    assert not poller.is_alive()


def test_格式化():
    assert bal.format_money(None) == "--"
    assert bal.format_money(1234.5) == "$1,234.50"
    assert bal.format_tokens(999) == "999"
    assert bal.format_tokens(1500) == "1.5K"
    assert bal.format_tokens(2_500_000) == "2.5M"
    assert bal.format_tokens(3e9) == "3.0B"


def test_字段类型不对时按缺失处理而不崩():
    # 第三方网关把 usage/today 返回成字符串或列表时，轮询线程不能被 AttributeError 打死
    snapshot = bal.parse_snapshot({"remaining": 5, "usage": "oops"}, "p", at=1.0)
    assert snapshot.today_cost == 0.0 and snapshot.balance == 5
    snapshot = bal.parse_snapshot({"usage": {"today": [1, 2]}}, "p", at=1.0)
    assert snapshot.requests == 0


def test_畸形响应不打死轮询线程(tmp_path):
    """IncompleteRead 之类属于 http.client.HTTPException，不是 OSError；
    以前会直接结束线程，铭牌永远停在最后一次的数据上。"""
    import http.client

    def fetch(_base, _token):
        raise http.client.IncompleteRead(b"partial")

    result = make_poller(current_db(tmp_path), fetch).poll_once()
    assert isinstance(result, bal.BalanceError)
    assert TOKEN not in result.message


def test_意外异常也转成错误且不带凭证(tmp_path):
    def fetch(_base, token):
        raise RuntimeError(f"奇怪的错误 {token}")

    result = make_poller(current_db(tmp_path), fetch).poll_once()
    assert isinstance(result, bal.BalanceError)
    assert TOKEN not in result.message


def test_网关重定向时不跟随也不把token带到别处():
    import http.server
    import threading

    received = []

    class Thief(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    thief = http.server.HTTPServer(("127.0.0.1", 0), Thief)

    class Gateway(Thief):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{thief.server_port}/steal")
            self.end_headers()

    gateway = http.server.HTTPServer(("127.0.0.1", 0), Gateway)
    for server in (thief, gateway):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(urllib.error.HTTPError) as exc:
            bal.fetch_usage(f"http://127.0.0.1:{gateway.server_port}", EXTRA)
        assert exc.value.code == 302
        assert received == []
    finally:
        for server in (thief, gateway):
            server.shutdown()
            server.server_close()
