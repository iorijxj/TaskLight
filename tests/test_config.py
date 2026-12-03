from tasklight import config as cfg


def test_默认值合理():
    c = cfg.Config()
    assert c.blink_fast_ms < c.blink_normal_ms
    assert c.blink_busy and c.blink_background


def test_往返读写(tmp_path):
    c = cfg.Config(blink_normal_ms=800, blink_fast_ms=150, blink_busy=False)
    cfg.save(tmp_path, c)
    assert cfg.load(tmp_path) == c


def test_没有配置文件时用默认值(tmp_path):
    assert cfg.load(tmp_path) == cfg.Config()


def test_配置文件损坏时用默认值(tmp_path):
    (tmp_path / cfg.CONFIG_FILE).write_text("{ 不是 json", encoding="utf-8")
    assert cfg.load(tmp_path) == cfg.Config()


def test_间隔过小被夹到下限():
    assert cfg.from_dict({"blink_normal_ms": 1}).blink_normal_ms == cfg.MIN_INTERVAL_MS


def test_间隔过大被夹到上限():
    assert cfg.from_dict({"blink_normal_ms": 999999}).blink_normal_ms == cfg.MAX_INTERVAL_MS


def test_间隔是非数字时退回默认():
    """配置文件用户可手改，坏值不能让程序崩。"""
    assert cfg.from_dict({"blink_fast_ms": "快一点"}).blink_fast_ms == cfg.Config().blink_fast_ms


def test_缺字段时逐项退回默认():
    c = cfg.from_dict({"blink_busy": False})
    assert c.blink_busy is False
    assert c.blink_normal_ms == cfg.Config().blink_normal_ms


def test_传入非字典时退回默认():
    assert cfg.from_dict([1, 2, 3]) == cfg.Config()


def test_不残留临时文件(tmp_path):
    cfg.save(tmp_path, cfg.Config())
    assert list(tmp_path.glob("*.tmp")) == []


def test_常驻服务默认闪得比常规慢():
    """它是「不用管我」的状态，闪快了反而抢注意力。"""
    c = cfg.Config()
    assert c.blink_service_ms > c.blink_normal_ms
    assert c.blink_service is True


def test_常驻服务间隔被夹在上下限内():
    assert cfg.from_dict({"blink_service_ms": 1}).blink_service_ms == cfg.MIN_INTERVAL_MS
    assert cfg.from_dict({"blink_service_ms": 999999}).blink_service_ms == cfg.MAX_INTERVAL_MS


def test_常驻服务间隔非数字时退回默认():
    assert (
        cfg.from_dict({"blink_service_ms": "慢一点"}).blink_service_ms
        == cfg.Config().blink_service_ms
    )


def test_常驻服务配置往返读写(tmp_path):
    c = cfg.Config(blink_service_ms=2000, blink_service=False)
    cfg.save(tmp_path, c)
    assert cfg.load(tmp_path) == c


def test_文字样式默认值():
    c = cfg.Config()
    assert c.text_color == "#ffffff"
    assert c.text_stroke_color == "#000000"
    assert c.text_backplate is False


def test_文字颜色大写被归一化为小写():
    assert cfg.from_dict({"text_color": "#FFAA00"}).text_color == "#ffaa00"


def test_文字颜色非法时退回默认():
    """配置文件用户可手改，坏值不能让 PIL 渲染崩掉。"""
    for bad in ("红色", "#fff", "#12345g", 123, None):
        assert cfg.from_dict({"text_color": bad}).text_color == cfg.Config().text_color


def test_描边颜色非法时退回默认():
    assert cfg.from_dict({"text_stroke_color": "white"}).text_stroke_color == "#000000"


def test_文字样式往返读写(tmp_path):
    c = cfg.Config(text_color="#222222", text_stroke_color="#eeeeee", text_backplate=True)
    cfg.save(tmp_path, c)
    assert cfg.load(tmp_path) == c


def test_余额配置默认值():
    c = cfg.Config()
    assert c.show_balance is True
    assert c.balance_daily_limit_usd == 300.0
    assert c.balance_refresh_seconds == 30


def test_余额每日上限坏值退回默认():
    default = cfg.Config().balance_daily_limit_usd
    for bad in (0, 0.001, -5, "很多", None, True, float("nan"), float("inf")):
        assert cfg.from_dict({"balance_daily_limit_usd": bad}).balance_daily_limit_usd == default
    assert cfg.from_dict({"balance_daily_limit_usd": 1000}).balance_daily_limit_usd == 1000.0
    assert cfg.from_dict({"balance_daily_limit_usd": 0.01}).balance_daily_limit_usd == 0.01


def test_余额刷新间隔低于下限被夹到5():
    assert cfg.from_dict({"balance_refresh_seconds": 1}).balance_refresh_seconds == 5
    assert cfg.from_dict({"balance_refresh_seconds": 60}).balance_refresh_seconds == 60


def test_余额刷新间隔夹到上限3600():
    assert cfg.from_dict({"balance_refresh_seconds": 10**9}).balance_refresh_seconds == 3600
    assert cfg.from_dict({"balance_refresh_seconds": 3600}).balance_refresh_seconds == 3600


def test_余额刷新间隔非数字退回默认():
    default = cfg.Config().balance_refresh_seconds
    for bad in ("快", None, True, [1]):
        assert cfg.from_dict({"balance_refresh_seconds": bad}).balance_refresh_seconds == default


def test_余额配置往返读写(tmp_path):
    c = cfg.Config(show_balance=False, balance_daily_limit_usd=1000.0, balance_refresh_seconds=10)
    cfg.save(tmp_path, c)
    assert cfg.load(tmp_path) == c


def test_仪表盘开关默认开启():
    c = cfg.Config()
    assert c.show_system_header is True and c.show_row_gauges is True


def test_仪表盘开关读写与坏值():
    off = cfg.from_dict({"show_system_header": False, "show_row_gauges": False})
    assert off.show_system_header is False and off.show_row_gauges is False
    assert cfg.from_dict({"show_system_header": None}).show_system_header is False
    assert cfg.from_dict("bad") == cfg.Config()


def test_仪表盘开关落盘后读回(tmp_path):
    c = cfg.Config(show_system_header=False)
    cfg.save(tmp_path, c)
    assert cfg.load(tmp_path) == c
