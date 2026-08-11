# 每项目红绿灯（去总灯）设计

日期：2026-08-11
状态：已确认

## 背景与目标

现状：TaskLight 把所有 Claude Code 会话聚合成**一盏**红绿灯（`state.resolve` → 单个 `Light`，widget 画一张 PNG）。

目标：去掉总灯，改为**每个项目一行**——「迷你红绿灯（沿用现有 PNG 灯图）+ 项目名」从上到下排列，最紧急的项目排最上。用户在样式选择中选定「A · 经典红绿灯行」。

## 1. 数据与聚合（state 层，纯函数）

- 按 `slot.cwd` 分组：同一目录下的多个会话（CLI + VS Code 扩展）聚合成一行，组内沿用现有 `resolve` 优先级（waiting > busy > background > idle）取最紧急状态。
- 新增数据结构 `ProjectRow`（frozen dataclass）：`name`（显示名）、`light`（Light）。计数类信息不进 ProjectRow，`summarize` 需要时直接从 slots 计算。
- 行标签 = cwd 的目录名（basename）：`E:\Github\TaskLight` → `TaskLight`；cwd 为空的会话归入 `(未知)`。
- 排序：紧急度优先（waiting > busy > background > idle），同级按名字字典序。
- **空状态**：没有任何活跃会话时输出一行绿灯占位（不带名字），保证窗口始终存在、可拖动调位。
- 托盘 tooltip 的 `summarize` 改为按项目汇总，如「等待确认 · TaskLight」；多项目时最多列出 3 个最紧急的项目名，超出部分以「等 N 个项目」收尾。

## 2. 渲染（widget 重构 + 新模块 panel.py）

- 仍是**单个分层窗口**（WS_EX_LAYERED + UpdateLayeredWindow 管线不动）。
- 新模块 `tasklight/panel.py`：输入 `list[ProjectRow]`、每行的亮/灭相位、目标宽度，输出一张合成的 PIL RGBA 大图：
  - 每行 = 现有红绿灯 PNG 缩小版（复用 `assets.build_frames()`，含红+橙合成帧与熄灭帧 `FRAME_DARK`）+ 右侧项目名文字。
  - 文字用 `ImageDraw` + 系统字体（微软雅黑 / Segoe UI，兼容中文目录名），带阴影保证任意壁纸上可读；字体加载失败降级 PIL 内置字体。
  - 长名字按可用宽度截断加省略号 `…`。
- **闪烁按行独立**：等待确认快闪（`blink_fast_ms`，不可关）、忙碌/后台按设置慢闪（`blink_busy` / `blink_background`、`blink_normal_ms`）、待机常亮。共享一个闪烁时钟，任何行相位翻转就重绘整图。
- 行数变化时窗口高度自动增减；宽度与位置照旧持久化（`window.json`），边缘拖拽仍按宽度等比缩放，字号与灯图随宽度缩放。
- `TrafficLightWidget.render(light)` 接口改为 `render(rows: list[ProjectRow])`，行内容未变化时不重绘（闪烁除外）。

## 3. 设置与清理

- 现有闪烁设置继续生效，作用到每一行；不新增设置项。
- 删除总灯专属的旧渲染路径（`LIGHT_TO_FRAME` 整图渲染逻辑迁入 panel 的行渲染）。
- hooks / store 层不改动——slot 里已有 `cwd` 字段，数据基础现成。

## 4. 错误处理

- 字体加载失败 → 降级 `ImageFont.load_default()`，功能不受影响。
- cwd 异常值（非法路径、纯分隔符）→ basename 取不出时归入 `(未知)`。
- `layered.paint` 失败返回 False 的降级行为保持不变。

## 5. 测试

- **纯函数单测（核心路径）**：分组（同 cwd 聚合、不同 cwd 分行）、组内状态聚合优先级、排序（紧急度 + 名字）、空 cwd 归组、空状态占位行。
- **panel 冒烟测试**：各灯态、长名字、中文名、0/1/多行输入下图像尺寸正确且不抛异常；灭相位使用熄灭帧。
- 现有 `state.resolve` 相关测试按新接口调整。

## 不做的事（YAGNI）

- 不做每行独立可拖的多窗口。
- 不做行内点击交互（点名字跳转会话等）。
- 不新增设置项（如行数上限、面板开关）。
- 不改 hook 侧与 store 存储格式。
