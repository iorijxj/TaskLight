import pytest

from tasklight.balance import BalanceError, BalanceSnapshot
from tasklight.balance_view import (
    PENDING_TEXT,
    STALE_SECONDS,
    build_view,
    format_details,
)
from tasklight.config import Config

NOW = 10_000.0
CFG = Config(balance_daily_limit_usd=1000.0)


def snap(cost, at=NOW, balance=283.32):
    return BalanceSnapshot("渠道A", balance, "USD", cost, 12, 3400, 5, 2500, at, 2)


def test_正常文字格式与绿档():
    view = build_view(snap(157.23), CFG, NOW)
    assert view.text == "$283.32 · 今日 $157.23/$1,000.00 · 16%"
    assert view.tone == "green" and view.ratio == pytest.approx(0.15723)
    assert not view.stale


@pytest.mark.parametrize(
    "cost,tone",
    [(799, "green"), (800, "orange"), (999, "orange"), (1000, "red"), (1200, "red")],
)
def test_颜色档边界(cost, tone):
    assert build_view(snap(cost), CFG, NOW).tone == tone


def test_超限进度条夹到满():
    view = build_view(snap(1200), CFG, NOW)
    assert view.ratio == 1.0 and view.text.endswith("120%")


def test_过期阈值():
    assert not build_view(snap(1, at=NOW - STALE_SECONDS), CFG, NOW).stale
    assert build_view(snap(1, at=NOW - STALE_SECONDS - 1), CFG, NOW).stale


def test_报错清空进度():
    view = build_view(BalanceError("HTTP 401", NOW), CFG, NOW)
    assert view.text == "异常 · HTTP 401" and view.ratio == 0.0


def test_尚无数据():
    view = build_view(None, CFG, NOW)
    assert view.text == PENDING_TEXT and view.ratio == 0.0 and view.stale


def test_view不可变():
    with pytest.raises(Exception):
        build_view(None, CFG, NOW).text = "x"


def test_明细内容():
    text = format_details(snap(157.23), CFG)
    for part in ("渠道A", "2 把 key", "$283.32", "$157.23", "$1,000.00", "$842.77", "12", "3.4K", "5 RPM"):
        assert part in text


def test_明细无数据与报错():
    assert format_details(None, CFG) == "暂无数据"
    assert format_details(BalanceError("HTTP 500", NOW), CFG) == "⚠ HTTP 500"
