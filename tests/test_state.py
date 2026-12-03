from dataclasses import replace

import pytest

from tasklight.state import (
    project_pids,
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
    resolve_name,
)


def slot(state=SESSION_IDLE, bg=0, svc=0, cwd="E:\\proj", sid="s1"):
    return Slot(
        session_id=sid,
        state=state,
        cwd=cwd,
        bg_count=bg,
        updated_at=0.0,
        svc_count=svc,
    )


def test_waiting_压过_busy():
    assert resolve([slot(SESSION_BUSY), slot(SESSION_WAITING)]) is Light.WAITING


def test_busy_压过_后台任务():
    assert resolve([slot(SESSION_IDLE, bg=2), slot(SESSION_BUSY)]) is Light.BUSY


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


@pytest.mark.parametrize(
    "command",
    [
        "pip install uvicorn",
        "npm install -D nodemon",
        "uv add uvicorn fastapi",
        "rm -rf node_modules/.vite && npx vite build",
        "cd packages/vite && npm run build",
        "npm run vite:build",
        "cat vite.config.ts",
        "tail -f /tmp/uvicorn.log",
    ],
)
def test_程序名不在命令位置时不误判(command):
    """包名、路径、脚本名里带服务名并不代表在执行它，只认命令位置上的程序名。"""
    assert is_service_command(command) is False


@pytest.mark.parametrize(
    "command",
    [
        "npx vite",
        "npx vite --port 5173",
        "python -m uvicorn app:app",
        "uv run uvicorn app:app --reload",
        "cd web && npm run dev",
        "pnpm dev",
        "uvicorn.exe app:app",
    ],
)
def test_命令位置上的服务仍被认出(command):
    assert is_service_command(command) is True


def test_命令缺失或非字符串时不判为服务():
    """payload 里 command 缺失的情况没实测到，但认不出就退回普通后台任务最安全。"""
    for bad in (None, 123, ["uvicorn"]):
        assert is_service_command(bad) is False


def test_无任何会话为绿():
    assert resolve([]) is Light.IDLE


def test_其他会话的后台任务也算数():
    assert resolve([slot(SESSION_IDLE), slot(SESSION_IDLE, bg=1)]) is Light.BACKGROUND


def test_后台总数只看后台计数():
    assert slot(bg=3, svc=2).background_total == 3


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


def test_同项目两个会话产生两行():
    rows = group_rows(
        [slot(SESSION_BUSY, cwd="E:\\a", sid="s1"), slot(SESSION_IDLE, cwd="E:\\a", sid="s2")]
    )
    assert [(r.name, r.light, r.key) for r in rows] == [
        ("a", Light.BUSY, "s1"),
        ("a", Light.IDLE, "s2"),
    ]


def test_不同目录各自一行():
    rows = group_rows(
        [slot(SESSION_IDLE, cwd="E:\\a", sid="s1"), slot(SESSION_IDLE, cwd="E:\\b", sid="s2")]
    )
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
    rows = group_rows(
        [slot(SESSION_BUSY, cwd="E:\\bbb", sid="s1"), slot(SESSION_BUSY, cwd="E:\\aaa", sid="s2")]
    )
    assert [r.name for r in rows] == ["aaa", "bbb"]


def test_同名同紧急度按会话id排序_顺序稳定():
    slots = [slot(SESSION_BUSY, cwd="E:\\a", sid=sid) for sid in ("s3", "s1", "s2")]
    assert [r.key for r in group_rows(slots)] == ["s1", "s2", "s3"]
    assert [r.key for r in group_rows(slots[::-1])] == ["s1", "s2", "s3"]


def test_行自身带后台与服务计数():
    rows = group_rows([slot(SESSION_IDLE, bg=2, svc=1, cwd="E:\\a")])
    assert rows[0].light is Light.BACKGROUND
    assert (rows[0].bg_count, rows[0].svc_count, rows[0].cwd) == (2, 1, "E:\\a")


def test_空cwd会话归入未知行():
    rows = group_rows([slot(SESSION_BUSY, cwd="")])
    assert rows == [ProjectRow(name="(未知)", light=Light.BUSY, key="s1")]


def test_无会话时输出绿灯占位行():
    assert group_rows([]) == [ProjectRow(name="", light=Light.IDLE)]


def test_同名不同路径各自一行():
    rows = group_rows(
        [
            slot(SESSION_IDLE, cwd="E:\\work\\web", sid="s1"),
            slot(SESSION_IDLE, cwd="D:\\other\\web", sid="s2"),
        ]
    )
    assert [r.name for r in rows] == ["web", "web"]


@pytest.mark.parametrize(
    "custom, title, expected",
    [
        ("手改", "/rename 标题", "手改"),
        ("", "/rename 或自动标题", "/rename 或自动标题"),
        ("", "", "proj"),
    ],
)
def test_行名优先级_自定义_标题_目录名(custom, title, expected):
    assert resolve_name(custom, title, "E:\\proj") == expected


def test_group_rows_按会话取标题与自定义名():
    slots = [slot(sid="s1"), slot(sid="s2"), slot(sid="s3")]
    rows = group_rows(slots, titles={"s1": "标题一", "s2": "标题二"}, customs={"s2": "手改二"})
    by_key = {r.key: r for r in rows}
    assert by_key["s1"].name == "标题一"
    assert by_key["s2"].name == "手改二"
    assert (by_key["s2"].title, by_key["s2"].custom) == ("标题二", "手改二")
    assert by_key["s3"].name == "proj"


def test_project_pids_按会话收集并跳过_pid_0():
    a1 = replace(slot(SESSION_BUSY, cwd="E:\\a", sid="s1"), claude_pid=11)
    a2 = replace(slot(SESSION_IDLE, cwd="E:\\a", sid="s2"), claude_pid=22)
    unknown = slot(SESSION_IDLE, cwd="E:\\b", sid="s3")
    assert project_pids([a1, a2, unknown]) == {"s1": [11], "s2": [22]}


@pytest.mark.parametrize(
    "command",
    ['bash -c "npm run dev"', "sh -c 'uvicorn app:app'", "(cd web && npm run dev)"],
)
def test_引号或括号包起来的服务命令仍被认出(command):
    # `bash -c "..."` / 子 shell 里起的 dev server 同样永不退出，引号和括号后面也是命令位置
    assert is_service_command(command)
