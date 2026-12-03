import json

from tasklight import balance_keys as bk
from tasklight import config as cfg

LEGACY = {"dailyLimitUsd": 1000.0, "refreshSeconds": 45, "x": 1, "y": 2, "opacity": 0.5,
          "extraTokens": ["sk-a", "", 5, "sk-b"]}


def write_legacy(tmp_path, data=LEGACY):
    path = tmp_path / "legacy" / "config.json"
    path.parent.mkdir()
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_key文件往返且只收非空字符串(tmp_path):
    bk.save_keys(tmp_path, ["a", "", None, 3, "b"])
    assert bk.load_keys(tmp_path) == ["a", "b"]
    assert list(tmp_path.glob("*.tmp")) == []


def test_key文件缺失或损坏时返回空(tmp_path):
    assert bk.load_keys(tmp_path) == []
    (tmp_path / bk.KEYS_FILE).write_text("{坏", encoding="utf-8")
    assert bk.load_keys(tmp_path) == []


def test_迁移key和余额配置(tmp_path):
    root = tmp_path / "root"
    legacy = write_legacy(tmp_path)
    before = legacy.read_bytes()
    result = bk.migrate_legacy(root, legacy, cfg.Config())
    assert bk.load_keys(root) == ["sk-a", "sk-b"]
    assert result.balance_daily_limit_usd == 1000.0
    assert result.balance_refresh_seconds == 45
    assert legacy.read_bytes() == before


def test_config里不出现extraTokens(tmp_path):
    root = tmp_path / "root"
    result = bk.migrate_legacy(root, write_legacy(tmp_path), cfg.Config())
    cfg.save(root, result)
    assert "extraTokens" not in (root / cfg.CONFIG_FILE).read_text(encoding="utf-8")


def test_迁移只发生一次(tmp_path):
    root = tmp_path / "root"
    legacy = write_legacy(tmp_path)
    first = bk.migrate_legacy(root, legacy, cfg.Config())
    cfg.save(root, first)
    bk.save_keys(root, ["用户后来改的"])
    # 旧文件后来变了，第二次启动也不能覆盖
    legacy.write_text(json.dumps({**LEGACY, "dailyLimitUsd": 5, "extraTokens": ["x"]}), encoding="utf-8")
    second = bk.migrate_legacy(root, legacy, cfg.load(root))
    assert bk.load_keys(root) == ["用户后来改的"]
    assert second == first


def test_已有余额字段时不用旧值_即使等于默认值(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / cfg.CONFIG_FILE).write_text(
        json.dumps({"balance_daily_limit_usd": 300.0}), encoding="utf-8")
    result = bk.migrate_legacy(root, write_legacy(tmp_path), cfg.load(root))
    assert result.balance_daily_limit_usd == 300.0
    assert result.balance_refresh_seconds == 45  # 这个键还没有，照迁


def test_旧文件缺失时安静跳过(tmp_path):
    root = tmp_path / "root"
    c = cfg.Config()
    assert bk.migrate_legacy(root, tmp_path / "nope.json", c) == c
    assert not (root / bk.KEYS_FILE).exists()


def test_旧文件格式坏时安静跳过(tmp_path):
    root = tmp_path / "root"
    legacy = tmp_path / "bad.json"
    legacy.write_text("{坏", encoding="utf-8")
    c = cfg.Config()
    assert bk.migrate_legacy(root, legacy, c) == c
    legacy.write_text("[1,2]", encoding="utf-8")
    assert bk.migrate_legacy(root, legacy, c) == c
    assert not (root / bk.KEYS_FILE).exists()


def test_旧值非法时回落默认(tmp_path):
    legacy = write_legacy(tmp_path, {"dailyLimitUsd": "很多", "refreshSeconds": 1})
    result = bk.migrate_legacy(tmp_path / "root", legacy, cfg.Config())
    assert result.balance_daily_limit_usd == 300.0
    assert result.balance_refresh_seconds == 5
