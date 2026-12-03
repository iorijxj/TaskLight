import pytest

from tasklight.settings_window import parse_limit, parse_refresh


@pytest.mark.parametrize(
    "text,expected",
    [("500", 500.0), ("0.01", 0.01), ("0", 300.0), ("-5", 300.0), ("", 300.0), ("abc", 300.0), ("nan", 300.0)],
)
def test_上限解析(text, expected):
    assert parse_limit(text, 300.0) == expected


@pytest.mark.parametrize(
    "text,expected", [("30", 30), ("5", 5), ("4", 30), ("", 30), ("x", 30), ("12.7", 12)]
)
def test_刷新间隔解析(text, expected):
    assert parse_refresh(text, 30) == expected


@pytest.mark.parametrize(
    "text,expected", [("3600", 3600), ("99999", 3600), ("inf", 30), ("1e400", 30), ("nan", 30)]
)
def test_刷新间隔有上限且不被inf打崩(text, expected):
    assert parse_refresh(text, 30) == expected
