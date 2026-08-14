import pytest

from tasklight.state import (
    Light,
    Slot,
    SESSION_BUSY,
    SESSION_IDLE,
    SESSION_WAITING,
    is_service_command,
    resolve,
    summarize,
    ProjectRow,
    group_rows,
    project_name,
)


def slot(state=SESSION_IDLE, agents=0, tasks=0, bg=0, svc=0, cwd="E:\\proj"):
    return Slot(
        session_id="s1",
        state=state,
        cwd=cwd,
        bg_count=bg,
        updated_at=0.0,
        pending_agents=agents,
        pending_tasks=tasks,
        svc_count=svc,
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


def test_只有常驻服务时为橙加绿():
    assert resolve([slot(SESSION_IDLE, svc=1)]) is Light.SERVICE


def test_后台任务压过常驻服务():
    """真后台任务是「等它跑完」，常驻服务是「一直挂着」，前者更该被看见。"""
    assert resolve([slot(SESSION_IDLE, svc=1, bg=1)]) is Light.BACKGROUND


def test_忙碌压过常驻服务():
    assert resolve([slot(SESSION_IDLE, svc=2), slot(SESSION_BUSY)]) is Light.BUSY


def test_常驻服务不计入后台总数():
    """两者要能分开显示，svc 混进 background_total 就又变回一个橙灯了。"""
    assert slot(svc=3).background_total == 0


def test_常驻服务行排在后台之后待机之前():
    rows = group_rows(
        [
            slot(SESSION_IDLE, cwd="E:\\idle"),
            slot(SESSION_IDLE, svc=1, cwd="E:\\svc"),
            slot(SESSION_IDLE, bg=1, cwd="E:\\back"),
            slot(SESSION_BUSY, cwd="E:\\busy"),
        ]
    )
    assert [r.name for r in rows] == ["busy", "back", "svc", "idle"]


@pytest.mark.parametrize(
    "command",
    [
        "cd /e/proj/backend && ./.venv/Scripts/python.exe -m uvicorn app.main:app --port 19528",
        "pnpm exec next dev -p 13002 > /tmp/frontend.log 2>&1",
        "npm run dev",
        "yarn dev --host",
        "vite --port 5173",
        "python -m http.server 8000",
        "flask run --reload",
        "python manage.py runserver",
        "streamlit run app.py",
        "gunicorn -w 4 app:app",
        "ng serve",
        "rails server -p 3000",
        "dotnet watch run",
        "hugo server -D",
        # Windows 下装出来的入口是 .exe
        "./.venv/Scripts/uvicorn.exe app:app",
        # npm 惯用 `dev:xxx` 表示 dev server 的变体，冒号后缀不能一刀切排除
        "npm run dev:mock -- --port 3000",
        # vite preview 起的是本地预览服务器，同样常驻
        "vite preview",
    ],
)
def test_常驻开发服务被认出(command):
    assert is_service_command(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "sleep 295; tail -2 /tmp/w3_full2.log",
        "pytest -q > /tmp/full.log 2>&1",
        "./check-all.bat --fast",
        "npm run build",
        "vitest run",
        "curl -s -X POST http://127.0.0.1:19528/api/compose",
        "git push origin main",
        "",
    ],
)
def test_普通后台任务不被误判为服务(command):
    assert is_service_command(command) is False


@pytest.mark.parametrize(
    "command",
    [
        # 服务名带子命令时语义反转：build 是跑完就退出的一次性任务
        "vite build",
        # dev / run 后面接的是别的脚本名，不是 dev server
        "npm run dev-check",
        "flask run-tests",
        # 服务名出现在文件名或路径里，并没有被执行
        "echo x | tee /tmp/http.server.log",
        "cat vite.config.ts",
        "pytest --config vite.config.ts",
        "tail -f /tmp/uvicorn.log",
    ],
)
def test_服务名只是子串时不误判(command):
    """光靠 `\\b` 收不住边界 —— 右边必须是命令真正结束的位置，否则一次性任务
    会被当成「不用管我」的常驻服务，真该看结果的任务就被降级了。"""
    assert is_service_command(command) is False


def test_命令缺失或非字符串时不判为服务():
    """payload 里 command 缺失的情况没实测到，但认不出就退回普通后台任务最安全。"""
    for bad in (None, 123, ["uvicorn"]):
        assert is_service_command(bad) is False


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
