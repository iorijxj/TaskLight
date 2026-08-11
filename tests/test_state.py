from tasklight.state import (
    Light,
    Slot,
    SESSION_BUSY,
    SESSION_IDLE,
    SESSION_WAITING,
    resolve,
    summarize,
    ProjectRow,
    group_rows,
    project_name,
)


def slot(state=SESSION_IDLE, agents=0, tasks=0, bg=0, cwd="E:\\proj"):
    return Slot(
        session_id="s1",
        state=state,
        cwd=cwd,
        bg_count=bg,
        updated_at=0.0,
        pending_agents=agents,
        pending_tasks=tasks,
    )


def test_waiting_压过_busy():
    assert resolve([slot(SESSION_BUSY), slot(SESSION_WAITING)]) is Light.WAITING


def test_busy_压过_未完成子agent():
    assert resolve([slot(SESSION_IDLE, agents=3), slot(SESSION_BUSY)]) is Light.BUSY


def test_busy_压过_后台任务():
    assert resolve([slot(SESSION_IDLE, bg=2), slot(SESSION_BUSY)]) is Light.BUSY


def test_前台全停但有未完成子agent时为橙():
    assert resolve([slot(SESSION_IDLE, agents=1)]) is Light.BACKGROUND


def test_前台全停但有未完成task时为橙():
    assert resolve([slot(SESSION_IDLE, tasks=1)]) is Light.BACKGROUND


def test_前台全停但有后台命令时为橙():
    assert resolve([slot(SESSION_IDLE, bg=1)]) is Light.BACKGROUND


def test_全部空闲为绿():
    assert resolve([slot(SESSION_IDLE)]) is Light.IDLE


def test_无任何会话为绿():
    assert resolve([]) is Light.IDLE


def test_其他会话的后台任务也算数():
    assert resolve([slot(SESSION_IDLE), slot(SESSION_IDLE, bg=1)]) is Light.BACKGROUND


def test_后台总数合并三个来源():
    assert slot(agents=2, tasks=1, bg=3).background_total == 6


def test_摘要带最紧急状态与项目名():
    rows = [ProjectRow("webapp", Light.WAITING), ProjectRow("docs", Light.IDLE)]
    assert summarize(rows) == "等待确认 · webapp、docs"


def test_摘要最多列三个项目名():
    rows = [ProjectRow(n, Light.BUSY) for n in ("a", "b", "c", "d", "e")]
    assert summarize(rows) == "忙碌 · a、b、c 等5个项目"


def test_占位行摘要为待机():
    assert summarize([ProjectRow("", Light.IDLE)]) == "待机"


def test_project_name_取目录名():
    assert project_name("E:\\Github\\TaskLight") == "TaskLight"


def test_project_name_兼容正斜杠():
    assert project_name("/home/me/webapp") == "webapp"


def test_project_name_空值归入未知():
    assert project_name("") == "(未知)"
    assert project_name("E:\\") == "(未知)"


def test_同目录多会话聚合成一行():
    rows = group_rows([slot(SESSION_BUSY, cwd="E:\\a"), slot(SESSION_IDLE, cwd="E:\\a")])
    assert rows == [ProjectRow(name="a", light=Light.BUSY)]


def test_不同目录各自一行():
    rows = group_rows([slot(SESSION_IDLE, cwd="E:\\a"), slot(SESSION_IDLE, cwd="E:\\b")])
    assert [r.name for r in rows] == ["a", "b"]


def test_行按紧急度排序_等待确认最上():
    rows = group_rows(
        [
            slot(SESSION_IDLE, cwd="E:\\idle"),
            slot(SESSION_WAITING, cwd="E:\\wait"),
            slot(SESSION_IDLE, bg=1, cwd="E:\\back"),
            slot(SESSION_BUSY, cwd="E:\\busy"),
        ]
    )
    assert [r.name for r in rows] == ["wait", "busy", "back", "idle"]


def test_同紧急度按名字排序():
    rows = group_rows([slot(SESSION_BUSY, cwd="E:\\bbb"), slot(SESSION_BUSY, cwd="E:\\aaa")])
    assert [r.name for r in rows] == ["aaa", "bbb"]


def test_组内聚合含后台计数():
    rows = group_rows([slot(SESSION_IDLE, agents=1, cwd="E:\\a")])
    assert rows[0].light is Light.BACKGROUND


def test_空cwd会话归入未知行():
    rows = group_rows([slot(SESSION_BUSY, cwd="")])
    assert rows == [ProjectRow(name="(未知)", light=Light.BUSY)]


def test_无会话时输出绿灯占位行():
    assert group_rows([]) == [ProjectRow(name="", light=Light.IDLE)]


def test_同名不同路径不合并():
    rows = group_rows(
        [slot(SESSION_IDLE, cwd="E:\\work\\web"), slot(SESSION_IDLE, cwd="D:\\other\\web")]
    )
    assert len(rows) == 2
    assert [r.name for r in rows] == ["web", "web"]


def test_同路径大小写与斜杠差异合并():
    rows = group_rows(
        [
            slot(SESSION_IDLE, cwd="E:\\Github\\TaskLight"),
            slot(SESSION_BUSY, cwd="e:/github/tasklight/"),
        ]
    )
    assert len(rows) == 1
    assert rows[0].light is Light.BUSY
