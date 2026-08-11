# 每项目红绿灯（去总灯）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 去掉聚合总灯，悬浮窗改为「每个项目一行：迷你红绿灯（沿用现有 PNG）+ 项目名」纵向排列，最紧急的项目排最上。

**Architecture:** 数据层在 `state.py` 新增按 cwd 分组的纯函数 `group_rows`，产出 `ProjectRow` 列表；新模块 `panel.py` 把多行合成一张 PIL RGBA 大图（复用 `assets.build_frames()` 的灯图 + ImageDraw 写项目名）；`widget.py` 的单分层窗口渲染改为接收行列表，闪烁改为「相位由绝对时钟推导」的纯函数，每行按自己的状态独立闪。`main.py` 接线，托盘图标仍用 `resolve(slots)` 的单一颜色。

**Tech Stack:** Python 3 标准库 + Pillow + tkinter + pystray（全部已在用，不新增依赖）。

**Spec:** `docs/superpowers/specs/2026-08-11-per-project-lights-design.md`

## Global Constraints

- 只用已有依赖，不新增第三方库。
- hooks / store 层与 `~/.claude/tasklight/` 存储格式**零改动**。
- 所有 dataclass 用 `frozen=True`（项目既有风格）。
- 注释只写「代码本身说不出的约束」，密度对齐现有文件。
- 测试命令：`python -m pytest tests/ -v`（在 `E:\Github\TaskLight` 下执行）。
- **git/gh 命令一律走 Bash 工具，绝不用 PowerShell 工具**（用户全局规则）。
- commit message 用中文、conventional commits 格式，不带 attribution。

## 现有代码关键事实（实现者必读）

- `tasklight/state.py`：`Light` 枚举（WAITING/BUSY/BACKGROUND/IDLE）、`LIGHT_LABELS`、`Slot`（frozen dataclass，含 `cwd` 字段）、`resolve(slots) -> Light`、`summarize(slots, light) -> str`。
- `tasklight/assets.py`：`build_frames() -> dict[str, Image]`，键为 `FRAME_RED`/`FRAME_ORANGE`/`FRAME_GREEN`/`FRAME_RED_ORANGE`/`FRAME_DARK`（熄灭帧），全部宽 960 的 RGBA；`aspect_ratio() -> float`（宽/高）。
- `tasklight/widget.py`：`TrafficLightWidget` 持有 `render(light)`/`tick_blink(now)`/`blink_interval()`/`_paint()`，`LIGHT_TO_FRAME` 映射在此文件顶部；拖动/边缘缩放/位置记忆逻辑与本次改动正交。
- `tasklight/config.py`：`Config(blink_normal_ms=600, blink_fast_ms=250, blink_busy=True, blink_background=True)`。
- `main.py` `_tick()`（46-53 行）：读 slots → `resolve` → `widget.render(light)` → `tray.update(light, summarize(slots, light))`。
- `tests/test_blink.py`：现有闪烁测试基于 `blink_interval()`/`_last_flip`，本计划会**改写**它们。

---

### Task 1: state 层 —— ProjectRow 与 group_rows

**Files:**
- Modify: `tasklight/state.py`
- Test: `tests/test_state.py`

**Interfaces:**
- Consumes: 现有 `Slot`、`Light`、`resolve`。
- Produces（后续任务依赖，签名必须一字不差）:
  - `ProjectRow`（frozen dataclass）：字段 `name: str`（显示名，空状态占位行为 `""`）、`light: Light`。
  - `project_name(cwd: str) -> str`：取目录名；取不出返回 `"(未知)"`。
  - `group_rows(slots: list[Slot]) -> list[ProjectRow]`：按 cwd 分组聚合、按紧急度+名字排序；空输入返回 `[ProjectRow(name="", light=Light.IDLE)]`。

- [ ] **Step 1: 在 `tests/test_state.py` 追加失败测试**

在文件末尾追加（`slot()` 工厂已存在，先给它加 `cwd` 参数——把第 12-21 行的工厂改成）：

```python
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
```

再追加测试：

```python
from tasklight.state import ProjectRow, group_rows, project_name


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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_state.py -v`
Expected: 新测试全部 FAIL（`ImportError: cannot import name 'ProjectRow'`），旧测试 PASS。

- [ ] **Step 3: 在 `tasklight/state.py` 实现**

在 `resolve` 之后、`summarize` 之前插入：

```python
_URGENCY = {Light.WAITING: 0, Light.BUSY: 1, Light.BACKGROUND: 2, Light.IDLE: 3}


@dataclass(frozen=True)
class ProjectRow:
    name: str
    light: Light


def project_name(cwd: str) -> str:
    # 手工切分而不用 pathlib：cwd 来自 hook 原样透传，可能混用正反斜杠。
    # 盘符根目录（"E:\\" → 切出 "E:"）没有目录名可言，一并归入未知。
    name = cwd.replace("\\", "/").rstrip("/").rpartition("/")[2]
    if not name or name.endswith(":"):
        return "(未知)"
    return name


def group_rows(slots: list[Slot]) -> list[ProjectRow]:
    """按 cwd 分组，组内取最紧急状态；无会话时给一行绿灯占位，保证窗口始终存在。"""
    if not slots:
        return [ProjectRow(name="", light=Light.IDLE)]
    groups: dict[str, list[Slot]] = {}
    for s in slots:
        groups.setdefault(project_name(s.cwd), []).append(s)
    rows = [ProjectRow(name=name, light=resolve(group)) for name, group in groups.items()]
    return sorted(rows, key=lambda r: (_URGENCY[r.light], r.name))
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_state.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add tasklight/state.py tests/test_state.py
git commit -m "feat: state 层按 cwd 分组产出 ProjectRow"
```

---

### Task 2: state 层 —— summarize 改为按项目汇总

**Files:**
- Modify: `tasklight/state.py`（现有 `summarize`，54-62 行）
- Modify: `tests/test_state.py`（改写现有 4 个 summarize 测试）

**Interfaces:**
- Consumes: Task 1 的 `ProjectRow`、现有 `LIGHT_LABELS`。
- Produces: `summarize(rows: list[ProjectRow]) -> str` —— **签名变更**：不再接收 slots+light。Task 5 的 main.py 按此调用。

- [ ] **Step 1: 改写 `tests/test_state.py` 里的 summarize 测试**

删掉现有 `test_摘要含会话数与后台数`、`test_摘要把后台命令计入总数`、`test_待机摘要不带多余计数` 三个测试，替换为：

```python
def test_摘要带最紧急状态与项目名():
    rows = [ProjectRow("webapp", Light.WAITING), ProjectRow("docs", Light.IDLE)]
    assert summarize(rows) == "等待确认 · webapp、docs"


def test_摘要最多列三个项目名():
    rows = [ProjectRow(n, Light.BUSY) for n in ("a", "b", "c", "d", "e")]
    assert summarize(rows) == "忙碌 · a、b、c 等5个项目"


def test_占位行摘要为待机():
    assert summarize([ProjectRow("", Light.IDLE)]) == "待机"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_state.py -v -k 摘要 -k 占位`
Expected: FAIL（`summarize` 参数不匹配 / 断言失败）。

- [ ] **Step 3: 改写 `state.py` 的 `summarize`**

整体替换现有函数：

```python
MAX_TOOLTIP_NAMES = 3


def summarize(rows: list[ProjectRow]) -> str:
    """托盘 tooltip：最紧急状态 + 项目名列表。rows 已按紧急度排好序。"""
    names = [r.name for r in rows if r.name]
    if not names:
        return LIGHT_LABELS[Light.IDLE]
    text = f"{LIGHT_LABELS[rows[0].light]} · {'、'.join(names[:MAX_TOOLTIP_NAMES])}"
    if len(names) > MAX_TOOLTIP_NAMES:
        text += f" 等{len(names)}个项目"
    return text
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_state.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add tasklight/state.py tests/test_state.py
git commit -m "feat: 托盘摘要改为按项目汇总"
```

---

### Task 3: panel.py —— 多行合成渲染

**Files:**
- Create: `tasklight/panel.py`
- Test: `tests/test_panel.py`（新建）

**Interfaces:**
- Consumes: Task 1 的 `ProjectRow`；`assets.build_frames()`、`assets.aspect_ratio()`、`Light`。
- Produces（Task 4 依赖）:
  - `panel.LIGHT_TO_FRAME: dict[Light, str]`（从 widget.py 迁来）。
  - `panel.row_height(width: int) -> int`。
  - `panel.panel_height(count: int, width: int) -> int`：`max(1, count) * row_height(width)`。
  - `panel.render_panel(rows: list[ProjectRow], lit: tuple[bool, ...], width: int) -> Image.Image`：输出尺寸恰为 `(width, panel_height(len(rows), width))` 的 RGBA 图；`lit[i]` 为 False 的行用熄灭帧。

- [ ] **Step 1: 写失败测试 `tests/test_panel.py`**

```python
"""panel 合成的冒烟测试：只验证尺寸、模式与不抛异常，不做像素级断言。"""
import pytest
from PIL import Image

from tasklight import panel
from tasklight.state import Light, ProjectRow

ALL_LIGHTS = [Light.WAITING, Light.BUSY, Light.BACKGROUND, Light.IDLE]


def rows_of(*lights, name="proj"):
    return [ProjectRow(name=f"{name}{i}", light=l) for i, l in enumerate(lights)]


@pytest.mark.parametrize("light", ALL_LIGHTS)
def test_单行各灯态渲染成功(light):
    image = panel.render_panel(rows_of(light), (True,), 340)
    assert isinstance(image, Image.Image)
    assert image.mode == "RGBA"
    assert image.size == (340, panel.panel_height(1, 340))


def test_多行高度随行数增长():
    rows = rows_of(*ALL_LIGHTS)
    image = panel.render_panel(rows, (True,) * 4, 340)
    assert image.size == (340, panel.panel_height(4, 340))
    assert panel.panel_height(4, 340) == 4 * panel.row_height(340)


def test_熄灭相位不抛异常():
    image = panel.render_panel(rows_of(Light.WAITING, Light.BUSY), (False, False), 340)
    assert image.size[1] == panel.panel_height(2, 340)


def test_长名字与中文名不抛异常():
    rows = [
        ProjectRow(name="一个特别长的中文项目目录名称超出宽度限制" * 3, light=Light.BUSY),
        ProjectRow(name="x" * 200, light=Light.IDLE),
    ]
    panel.render_panel(rows, (True, True), 180)


def test_占位行无名字渲染成功():
    panel.render_panel([ProjectRow(name="", light=Light.IDLE)], (True,), 340)


def test_最小宽度渲染成功():
    panel.render_panel(rows_of(Light.IDLE), (True,), 180)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_panel.py -v`
Expected: FAIL（`ModuleNotFoundError: tasklight.panel`）。

- [ ] **Step 3: 实现 `tasklight/panel.py`**

```python
"""多行「迷你红绿灯 + 项目名」合成一张 RGBA 大图，由 widget 一次贴到分层窗口。"""
from __future__ import annotations

from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from . import assets
from .state import Light, ProjectRow

LIGHT_TO_FRAME = {
    Light.WAITING: assets.FRAME_RED_ORANGE,
    Light.BUSY: assets.FRAME_RED,
    Light.BACKGROUND: assets.FRAME_ORANGE,
    Light.IDLE: assets.FRAME_GREEN,
}

# 行内布局全部按窗口宽度等比推导，保证拖拽缩放时整体跟随
LIGHT_WIDTH_RATIO = 0.42
ROW_GAP_RATIO = 0.03
FONT_SIZE_RATIO = 0.075
MIN_FONT_SIZE = 10
TEXT_GAP_RATIO = 0.03
ELLIPSIS = "…"
# 微软雅黑优先：目录名可能是中文，Segoe UI 没有汉字字形
FONT_CANDIDATES = ("msyh.ttc", "segoeui.ttf")
TEXT_FILL = (255, 255, 255, 255)
SHADOW_FILL = (0, 0, 0, 200)


@lru_cache(maxsize=8)
def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _light_size(width: int) -> tuple[int, int]:
    light_w = round(width * LIGHT_WIDTH_RATIO)
    return light_w, round(light_w / assets.aspect_ratio())


def row_height(width: int) -> int:
    return _light_size(width)[1] + round(width * ROW_GAP_RATIO)


def panel_height(count: int, width: int) -> int:
    return max(1, count) * row_height(width)


def _truncate(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + ELLIPSIS, font=font) > max_width:
        text = text[:-1]
    return text + ELLIPSIS if text else ""


def render_panel(rows: list[ProjectRow], lit: tuple[bool, ...], width: int) -> Image.Image:
    frames = assets.build_frames()
    light_w, light_h = _light_size(width)
    row_h = row_height(width)
    font = _load_font(max(MIN_FONT_SIZE, round(width * FONT_SIZE_RATIO)))
    image = Image.new("RGBA", (width, panel_height(len(rows), width)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    text_x = light_w + round(width * TEXT_GAP_RATIO)
    for index, row in enumerate(rows):
        top = index * row_h
        name = LIGHT_TO_FRAME[row.light] if lit[index] else assets.FRAME_DARK
        frame = frames[name].resize((light_w, light_h))
        image.paste(frame, (0, top), frame)
        if not row.name:
            continue
        text = _truncate(draw, row.name, font, width - text_x)
        text_y = top + light_h // 2
        # 深色描边阴影：项目名直接悬浮在任意壁纸上，必须自带对比度
        draw.text((text_x + 1, text_y + 1), text, font=font, fill=SHADOW_FILL, anchor="lm")
        draw.text((text_x, text_y), text, font=font, fill=TEXT_FILL, anchor="lm")
    return image
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_panel.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add tasklight/panel.py tests/test_panel.py
git commit -m "feat: 新增 panel 多行灯合成渲染"
```

---

### Task 4: widget.py —— render(rows) 与按行闪烁

**Files:**
- Modify: `tasklight/widget.py`
- Modify: `tests/test_blink.py`（整体改写）

**Interfaces:**
- Consumes: Task 1 `ProjectRow`、Task 3 `panel.render_panel`/`panel.panel_height`、现有 `Config`。
- Produces（Task 5 依赖）:
  - `lit_phase(light: Light, config: Config, now: float) -> bool`（widget.py 模块级纯函数）。
  - `TrafficLightWidget.render(rows: list[ProjectRow]) -> None`（替换原 `render(light)`）。
  - `TrafficLightWidget.tick_blink(now: float | None = None) -> None` 保留签名。
  - `blink_interval()`、`LIGHT_TO_FRAME` 从 widget.py **删除**（后者已迁入 panel）。

**设计说明（实现者需理解再动手）：**
闪烁从「维护 `_last_flip` 翻转状态」改为「相位由绝对时钟推导」：`lit = int(now / interval) % 2 == 0`。理由：N 行各有各的节奏，逐行维护翻转状态要处理行增删的状态迁移；由时钟推导则天然无状态，且同节奏的行闪烁同步、视觉整齐。代价是状态切换瞬间可能落在灭相位，最多暗一个间隔（≤600ms），可接受。

- [ ] **Step 1: 整体改写 `tests/test_blink.py`**

用下面内容**替换整个文件**：

```python
"""闪烁引擎的纯逻辑测试：不起真窗口，替换掉绘制。"""
import tkinter as tk

import pytest

from tasklight.config import Config
from tasklight.state import Light, ProjectRow
from tasklight.widget import TrafficLightWidget, lit_phase


@pytest.fixture(scope="module")
def tk_root():
    """整个模块共用一个 Tk：反复 Tk()+destroy() 会让 Tcl 解释器失效
    （报 invalid command name "tcl_findLibrary"）。"""
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def widget(tk_root, monkeypatch):
    # 别让测试读到真实的窗口位置配置
    monkeypatch.setattr("tasklight.store.load_window", lambda *_a, **_k: None)
    holder = tk.Toplevel(tk_root)
    w = TrafficLightWidget(holder, Config())
    w._hwnd = 0  # 让 _paint 直接返回，不碰 Win32
    yield w
    holder.destroy()


def test_等待确认按快速间隔闪():
    c = Config(blink_fast_ms=200)
    assert lit_phase(Light.WAITING, c, now=0.0) is True
    assert lit_phase(Light.WAITING, c, now=0.25) is False
    assert lit_phase(Light.WAITING, c, now=0.45) is True


def test_等待确认无法被关闭():
    """它是唯一「不回去就一直卡着」的状态，不给关。"""
    c = Config(blink_busy=False, blink_background=False, blink_fast_ms=200)
    assert lit_phase(Light.WAITING, c, now=0.25) is False


def test_忙碌按常规间隔闪():
    c = Config(blink_normal_ms=600)
    assert lit_phase(Light.BUSY, c, now=0.7) is False
    assert lit_phase(Light.BUSY, c, now=1.3) is True


def test_关闭忙碌闪烁后常亮():
    c = Config(blink_busy=False, blink_normal_ms=600)
    assert all(lit_phase(Light.BUSY, c, now=t) for t in (0.0, 0.7, 1.3))


def test_关闭后台闪烁后常亮():
    c = Config(blink_background=False)
    assert all(lit_phase(Light.BACKGROUND, c, now=t) for t in (0.0, 0.7, 1.3))


def test_待机永远常亮():
    assert all(lit_phase(Light.IDLE, Config(), now=t) for t in (0.0, 0.7, 1.3))


def test_快慢间隔产生不同频率():
    c = Config(blink_fast_ms=100, blink_normal_ms=400)
    ticks = [i * 0.05 for i in range(16)]
    fast_flips = sum(
        lit_phase(Light.WAITING, c, a) != lit_phase(Light.WAITING, c, b)
        for a, b in zip(ticks, ticks[1:])
    )
    slow_flips = sum(
        lit_phase(Light.BUSY, c, a) != lit_phase(Light.BUSY, c, b)
        for a, b in zip(ticks, ticks[1:])
    )
    assert fast_flips > slow_flips


def rows(*lights):
    return [ProjectRow(name=f"p{i}", light=l) for i, l in enumerate(lights)]


def test_行未变化时render不重绘(widget, monkeypatch):
    calls = []
    monkeypatch.setattr(widget, "_paint", lambda: calls.append(1))
    widget.render(rows(Light.BUSY))
    widget.render(rows(Light.BUSY))
    assert len(calls) == 1


def test_行变化时render重绘(widget, monkeypatch):
    calls = []
    monkeypatch.setattr(widget, "_paint", lambda: calls.append(1))
    widget.render(rows(Light.BUSY))
    widget.render(rows(Light.WAITING))
    assert len(calls) == 2


def test_tick仅在相位翻转时重绘(widget, monkeypatch):
    widget.render(rows(Light.WAITING))
    calls = []
    monkeypatch.setattr(widget, "_paint", lambda: calls.append(1))
    c = widget._config
    interval = c.blink_fast_ms / 1000
    widget.tick_blink(now=interval * 0.5)   # 相位未变
    widget.tick_blink(now=interval * 1.5)   # 翻转
    widget.tick_blink(now=interval * 1.7)   # 相位未变
    assert len(calls) == 1


def test_窗口高度随行数变化(widget):
    widget.render(rows(Light.BUSY))
    h1 = widget._height()
    widget.render(rows(Light.BUSY, Light.IDLE, Light.WAITING))
    # panel_height = 行数 × row_height，三行恰为一行的 3 倍
    assert widget._height() == 3 * h1
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_blink.py -v`
Expected: FAIL（`cannot import name 'lit_phase'`）。

- [ ] **Step 3: 改写 `tasklight/widget.py`**

改动点（其余拖动/缩放/位置记忆代码不动）：

1. 导入改为 `from . import assets, layered, panel, store`、`from .state import Light, ProjectRow`；删除文件顶部的 `LIGHT_TO_FRAME` 字典。
2. 新增模块级纯函数（放在常量之后）：

```python
def lit_phase(light: Light, config: Config, now: float) -> bool:
    """相位由绝对时钟推导而非维护翻转状态：N 行各有各的节奏，逐行记状态
    要处理行增删的迁移；由时钟推导天然无状态，同节奏的行还能闪得同步。"""
    if light is Light.WAITING:
        interval = config.blink_fast_ms / 1000
    elif light is Light.BUSY and config.blink_busy:
        interval = config.blink_normal_ms / 1000
    elif light is Light.BACKGROUND and config.blink_background:
        interval = config.blink_normal_ms / 1000
    else:
        return True
    return int(now / interval) % 2 == 0
```

3. `__init__`：删掉 `self._light`/`self._lit`/`self._last_flip`/`self._frames`/`self._ratio`，改为：

```python
self._rows: list[ProjectRow] = [ProjectRow(name="", light=Light.IDLE)]
self._lit_flags: tuple[bool, ...] = (True,)
```

4. `_height()` 改为 `return panel.panel_height(len(self._rows), self._width)`。
5. `_width_delta` 里 `self._ratio` 改为 `self._width / self._height()`（纵向拖拽换算用当前实际宽高比）。
6. `render`/`set_config`/`blink_interval`/`tick_blink`/`_paint` 整体替换为：

```python
    def render(self, rows: list[ProjectRow]) -> None:
        """行内容没变就什么都不做 —— 闪烁由 tick_blink 驱动，避免每轮白重绘。"""
        if rows == self._rows:
            return
        self._rows = rows
        self._apply_geometry(self._root.winfo_x(), self._root.winfo_y())
        self.tick_blink(force=True)

    def set_config(self, config: Config) -> None:
        self._config = config
        self.tick_blink(force=True)

    def tick_blink(self, now: float | None = None, force: bool = False) -> None:
        now = time.monotonic() if now is None else now
        flags = tuple(lit_phase(r.light, self._config, now) for r in self._rows)
        if not force and flags == self._lit_flags:
            return
        self._lit_flags = flags
        self._paint()

    def _paint(self) -> None:
        if not self._hwnd:
            return
        image = panel.render_panel(self._rows, self._lit_flags, self._width)
        layered.paint(self._hwnd, image)
```

注意 `render` 里先调 `_apply_geometry` 再 `tick_blink(force=True)`：行数变化时窗口高度要先跟上，否则贴图和窗口尺寸不一致。`_lit_flags` 长度必须与 `_rows` 等长——`tick_blink(force=True)` 重算时天然保证。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_blink.py tests/test_panel.py tests/test_state.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add tasklight/widget.py tests/test_blink.py
git commit -m "feat: widget 改为多行渲染与按行闪烁"
```

---

### Task 5: main.py 接线 + 全量回归

**Files:**
- Modify: `main.py`（`_tick`，46-53 行）

**Interfaces:**
- Consumes: `group_rows`、`summarize(rows)`、`resolve`（托盘图标仍用单一聚合色）、`widget.render(rows)`。
- Produces: 无新接口，行为接通。

- [ ] **Step 1: 改 `main.py`**

导入行改为 `from tasklight.state import group_rows, resolve, summarize`，`_tick` 改为：

```python
    def _tick(self) -> None:
        now = time.time()
        store.prune_orphans(store.DEFAULT_ROOT, now)
        slots = self._drop_if_claude_gone(store.read_slots(store.DEFAULT_ROOT, now), now)
        rows = group_rows(slots)
        self._widget.render(rows)
        self._tray.update(resolve(slots), summarize(rows))
        self._root.after(TICK_MS, self._tick)
```

- [ ] **Step 2: 全量测试**

Run: `python -m pytest tests/ -v`
Expected: 全部 PASS。若 `test_tray.py` 等因 summarize 签名残留旧调用而挂，修测试调用方式（行为语义已在 Task 2 定死）。

- [ ] **Step 3: 手动验证（必须真跑）**

1. `python main.py` 启动，确认悬浮窗显示一行绿灯占位。
2. 开一个 Claude Code 会话跑任务，确认出现「红灯 + 项目目录名」一行且慢闪；触发权限确认时红+橙快闪。
3. 在第二个目录再开一个会话，确认两行、紧急的在上、窗口变高。
4. 拖动、边缘缩放、托盘 tooltip 逐一确认正常。

- [ ] **Step 4: Commit**

```bash
git add main.py
git commit -m "feat: 主循环接入每项目多行渲染"
```

---

### Task 6: 文档更新

**Files:**
- Modify: `README.md`（「聚合所有会话：汇总成一盏」的定位描述、灯语义表格上下文、工作原理段）
- Modify: `docs/USAGE.md`（涉及总灯/聚合行为的段落）

**Interfaces:** 无代码接口；约束是**文档必须与实测行为一致**（用户既有反馈：不许为了文档好写而失真，数字和命令要实测核对）。

- [ ] **Step 1: 改写 README 相关段落**

- 首段「聚合所有会话……汇总成一盏」改为「每个项目一行：迷你红绿灯 + 项目目录名，纵向排列，最紧急的项目排最上；同一项目的多个会话（CLI + VS Code）聚合成一行」。
- 灯语义表格保留（语义未变，只是从全局变成每行）。
- 「工作原理」示意图中「悬浮窗 + 托盘图标」的聚合描述同步改。

- [ ] **Step 2: 核对 docs/USAGE.md**

通读一遍，凡描述「一盏灯/聚合」的行为段落改为每项目一行的实际行为；设置项描述不变（闪烁设置仍然有效，作用到每行）。

- [ ] **Step 3: 对照实际运行核实**

对文档中每一处行为描述，对照 Task 5 手动验证的实际表现核对一遍再定稿。

- [ ] **Step 4: Commit**

```bash
git add README.md docs/USAGE.md
git commit -m "docs: 文档同步每项目红绿灯行为"
```
