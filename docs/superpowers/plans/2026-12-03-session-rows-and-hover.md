# 迭代 2026-12-03-b：每会话一行 + 自定义名 + 悬停详情

## 背景与目标

上一迭代（`2026-12-03-compat-and-perf-monitor.md`）上线后，用户反馈两点：

1. 总览区圆盘下的进程名被截断（`node.e…`、`vmme…`），看不全 —— 希望**悬停显示完整信息**
2. 右侧名字是项目目录名（如 `frontend`），不好认 —— 希望对应到会话，或者能自定义

**已和用户确认的设计**：

| 项 | 决定 |
|---|---|
| 行的粒度 | **每个会话一行**（不再按项目合并）。圆盘统计该会话自己的 `claude_pid` 进程树 |
| 行名优先级 | TaskLight 里的自定义名 > `/rename` 设的标题（transcript 的 `custom-title.customTitle`）> Claude 自动标题（`ai-title.aiTitle`）> 目录名 |
| 改名入口 | **双击某一行**，弹出同风格的小输入框；回车确定、Esc 取消；清空 = 恢复自动名 |
| 悬停 | 鼠标停在总览区圆盘、某一行、余额铭牌上约 0.4 秒，弹出同风格浮窗显示完整信息；移开、拖动、按下鼠标时立即隐藏 |

**实测事实**（2026-12-03）：
- 用户近两个月的 transcript 里没有 `custom-title` 记录（没用过 `/rename`）；Windows Terminal / VS Code 标签页里手改的名字 Claude Code 不记录，**读不到**
- `ai-title` 很常见（约 2.1 万条），会周期性地重复写入，所以读 transcript 尾部通常能拿到最新标题；Claude Code 落盘时 `custom-title` 也会和 `ai-title` 一起重复写入
- 当前会话标题示例：`8900c930` → 「PlotPilot 等竞品上游更新对比」，`9daa7cc3` → 「Claude Code 任务监测工具版本适配」

## 任务分解

### T1 会话标题读取
- 做什么：`TranscriptWatcher` 增加 `title(session_id) -> str | None`：custom-title 优先，其次 ai-title。复用已有的路径定位和按 mtime 缓存；尾部 64KB 里找不到标题时，**首次**对该文件做一次全量逐行扫描（只认以 `{"type":"custom-title"` / `{"type":"ai-title"` 开头的行，避免对每行 `json.loads`），之后只看尾部，找不到就沿用缓存
- 改哪里：`tasklight/transcript.py`、`tests/test_transcript.py`
- 验收标准：单测覆盖 custom 优先于 ai；尾部没有标题时退回全量扫描且只扫一次；文件不存在返回 None；`python -m pytest -q tests/test_transcript.py` 全绿

### T2 自定义名存储
- 做什么：新建 `tasklight/names.py`：`~/.claude/tasklight/names.json`，格式 `{session_id: {"name": str, "seen": 时间戳}}`；`get / set(清空即删除) / touch(更新 seen) / prune(30 天未见的删除)`；写入用 tmp + `os.replace`；名字去首尾空白、截到 60 字符；文件损坏按空处理
- 改哪里：`tasklight/names.py`、`tests/test_names.py`
- 验收标准：单测覆盖上述行为（只用 `tmp_path`）

### T3 每会话一行
- 做什么：`state.group_rows` 改为每个槽位一行：`ProjectRow` 的 `key` 改为 session_id，新增 `cwd`、`title`、`custom` 等悬停要用的字段（或另建 `SessionRow`，自己判断，保持 frozen）；`name` 按优先级解析（解析函数做成纯函数，输入 custom / title / cwd）；排序：紧急度 → 名字 → session_id（稳定，不会因为同名来回跳）；无会话时仍保留一行绿灯占位
- 性能采样的 targets 改为 `{session_id: [claude_pid]}`
- 托盘 tooltip 的 `summarize` 仍按行名汇总
- 改哪里：`tasklight/state.py`、`main.py`、相关测试
- 验收标准：单测覆盖：同项目两个会话产生两行；名字优先级四档；排序稳定

### T4 双击改名
- 做什么：widget 绑定 `<Double-Button-1>`：命中某一行时弹出输入框（`overrideredirect` 的 Toplevel，金属深色底 `#25272c`、浅色字、微软雅黑；显示「显示名」、输入框预填当前自定义名、提示「清空 = 恢复自动名」；回车确定、Esc 或失焦取消）；确定后写 `names.json` 并立即重绘。双击不能触发拖动位移，也不能误存窗口位置
- 悬浮窗仍不响应右键
- 改哪里：`tasklight/widget.py`、新建 `tasklight/rename_dialog.py`（或并入 tooltip 模块）、`main.py`、测试
- 验收标准：命中测试（坐标 → 行）写纯函数单测；改名回调写入 names.json 的流程有单测

### T5 悬停浮窗
- 做什么：
  - `panel` 提供纯函数 `hit_regions(...)`，返回各区域矩形与目标（总览区第 i 格 / 余额铭牌 / 第 i 行），与 `render_panel` 的排版共用同一套尺寸计算，保证不偏
  - 内容生成写成纯函数：
    - 总览格：标签、数值、完整的占用最高进程，以及**前 3 名**（名字 + 数值，如 `node.exe  12.3%`）。需要在 `metrics.Gauge` 增加 `tops: tuple[tuple[str, str], ...]`（网络格为空）
    - 行：完整显示名、会话标题（与显示名不同时）、项目完整路径、状态中文名、后台任务数 / 常驻服务数、CPU% 和内存、会话 id 前 8 位、「双击可改名」提示
    - 余额铭牌：沿用 `balance_view.format_details`
  - 浮窗：`overrideredirect` + `-topmost` 的 Toplevel，风格同改名框；出现在鼠标右下方，超出屏幕时翻到另一侧；悬停约 0.4 秒后出现，移开 / 按下 / 拖动时隐藏；内容变化（数值刷新）时原地更新
- 改哪里：`tasklight/panel.py`（或 `header.py`）、`tasklight/metrics.py`、新建 `tasklight/tooltip.py`、`tasklight/widget.py`、测试
- 验收标准：`hit_regions` 与渲染尺寸一致（单测：区域都落在 `panel_height` 内、互不重叠、各开关组合下数量正确）；内容生成纯函数单测；`metrics` 前 3 名单测

### T6 文档与验收
- 做什么：README / USAGE 更新（每会话一行、名字优先级、双击改名、悬停、`names.json` 位置、Windows Terminal 标签名读不到的说明）；README 测试数写实际值
- 验收标准：`python -m pytest -q` 全绿；真机运行 60 秒 stderr 为空；截图确认行名显示为会话标题

### T7 仪表盘数字清晰度（用户追加，已选 D 风格）
- 背景：用户反馈圆盘数字看不清。原因有二：① TaskLight 进程 **DPI 感知为 0**，三块显示器都是 125% 缩放，整个面板被 Windows 位图拉伸 1.25 倍而发虚；② 中心字号只有直径的约 15%（微软雅黑常规体），加上高斯光晕糊边，数字和单位挤在一起
- 做什么（D 风格）：数字改用 Bahnschrift SemiBold（Windows 自带），字号约为直径的 30%；单位（`%`、`G`、`M`）拆出来，用约 17% 的小号灰色字；数字颜色与点阵环相同，只保留很轻的光晕
- 改哪里：`tasklight/gauge.py`、`tests/test_gauge.py`
- 验收标准：单测覆盖「数值/单位拆分」；对比图 `%TEMP%\tasklight_preview\gauge_variants.png` 的 D 列即目标效果

### T8 开启 DPI 感知
- 做什么：进程启动、创建 Tk 之前调用 `SetProcessDpiAwareness(1)`（系统级；用户三块屏都是 125%，暂不做跨屏动态 DPI）；保存的窗口宽度仍按逻辑像素理解，渲染和摆放时乘以缩放系数，这样升级后窗口的视觉大小不变；拖拽缩放换算回逻辑像素再保存
- 改哪里：`main.py`、`tasklight/widget.py`、新建或复用 `tasklight/winproc.py` 里的 DPI 函数，以及测试
- 验收标准：真机上 `GetProcessDpiAwareness` 返回 1；窗口视觉宽度和升级前一致；截图中文字边缘锐利

## 约束与开放问题

- 全局约束同上一迭代（只读 transcript；hook 不变；frozen dataclass；函数 <50 行；测试不碰真实目录）
- 本迭代**不改 hook**，标题全部在面板侧从 transcript 读
- `claude --resume` 是否沿用原 session_id 未验证；如果换了 id，自定义名不会跟过去（写进已知限制）

## 审查记录

### 2026-12-03 实施与审查

- T1–T6 由子代理实施；T7、T8 由主会话实施。全量测试 `python -m pytest -q`：597 passed、1 skipped（含下方多显示器修复）
- **T7**：新增 `gauge.split_value`；数字改用 Bahnschrift SemiBold，字号为直径的 30%，颜色与环相同，光晕半径降到字号的 6%；单位用 Regular 字重、字号为数字的 57%、颜色 `#9aa0a8`；字体加载失败时回退面板通用字体。预览图 `gauges_sizes.png` 已检查：36px 的行内小表盘也能读出数值
- **T8**：新增 `winproc.enable_dpi_awareness` / `dpi_scale`，`main()` 在创建 Tk 之前调用。widget 内部按物理像素工作；以下几项按逻辑像素处理：`window.json` 的读写、宽度上下限、边缘把手宽度、默认宽度、右边距
  - 真机核对：`GetProcessDpiAwareness` = 1；`window.json` 存的逻辑值 x=4215 / y=314 / 宽 443，与实际窗口矩形（5269, 392, 宽 554）正好是 ×1.25 的关系
- 计划外：
  - `touch` 加了节流（seen 落后超过 1 天才落盘）
  - 新增模块 `hover.py`（浮窗内容的纯函数）和 `popup.py`（共用配色与定位）
  - `_on_release` 改为只有真拖动过才落盘
  - `Gauge.tops` 按单个进程排名，没有按进程名合并，所以多进程应用可能占掉多个名次
- **reviewer 审查**：没有 CRITICAL / HIGH，以下各条已按「先写失败测试再修」处理：
  - M1：`_tick` 改为先排下一轮再刷新，首轮也用 `after(0)` 启动。原先 `_refresh` 一抛异常，刷新循环就永久停掉，灯色冻结
  - M2+M3+M5+L6：`title()` 同一会话 2 秒内直接用缓存；全量扫描的触发条件改为「还没见过 custom-title」，因为 `/rename` 可能只写一次 custom-title，而 ai-title 会继续重复写入；全局每秒最多扫描一个文件，免得重启时多个大文件挤在同一个 tick 里扫描
  - M4：改名框打开期间不弹悬停浮窗
  - L7：`names.json` 的 seen 字段损坏时按当前时间处理，不崩溃，也不会被 prune 删掉
  - L8：浮窗内容暂时为空时，在同一目标上再移动会重试
  - L10：在边缘缩放条上双击不弹改名框
  - L9 判定不成立：加了重入测试，不改代码也能通过
  - 未处理，记录在案：
    - L11：托盘 tooltip 按会话汇总，名字可能重复，文字可能超过 127 字被截断
    - L12：各缓存字典只增不减，增长量很小
    - L13：只支持系统级 DPI，三块屏缩放不同时不准
- 待用户真机确认：
  - 悬停 0.4 秒弹出浮窗，靠屏幕边缘时翻到另一侧
  - 双击改名框能拿到焦点，回车 / Esc / 点别处的行为正确
  - 双击不会让窗口移位
  - `claude --resume` 之后 session_id 是否改变

### 2026-12-03 用户反馈：改名框出现在另一块显示器

- 根因：`popup.place_near` 用 `winfo_screenwidth/height`（只返回主屏尺寸）做夹取。用户主屏在 x 0–2560，TaskLight 在副屏 x≈4084，弹窗被拉回主屏右边缘。悬停浮窗也有同样问题
- 同类老 bug：`store.load_window` 也只按主屏尺寸校验存档位置，副屏上的窗口每次重启都被重置回主屏右侧
- 修复：
  - 新增 `winproc.monitor_work_area`（`MonitorFromPoint` + `GetMonitorInfoW` 取工作区）和 `winproc.point_on_monitor`
  - `place_near` 改为接收鼠标所在显示器的边界
  - `load_window` 改为接收「点是否在任意显示器上」的判定函数；取不到 user32 时退回主屏判断
- 验收：
  - 新增测试 9 项，全量 597 passed
  - 真机调用：`monitor_work_area(4084, 608)` = (2560, 0, 5120, 1440)
  - 重启后窗口回到副屏存档位置：实际 (5240, 428)，存档逻辑坐标 ×1.25 的预期为 (5240, 427.5)

### 2026-12-03 分支整体审查（code-review high，main...feat/service-light）

10 条发现，逐条对照代码核实后处理（均先写失败测试）。全量 612 passed：

- [修] 余额轮询线程遇到 `http.client.HTTPException`（IncompleteRead 等）或其他意外异常时会退出，铭牌永久停在旧数据上 → 前者单独捕获；其余异常兜底转成 BalanceError（凭证已脱敏）
- [修] npm 安装的 Claude Code 整机没有 claude.exe，旧逻辑每 2 秒清空全部槽位 → 「整机没有 claude.exe」只用来判断没记 pid 的旧槽位；main 不再调用 `clear_all`（函数已删）
- [修] 常驻服务会话 4 小时不交互，就会从面板消失 → 记了 claude_pid 的槽位改为按进程存活判断，时间上限放宽到 7 天（只防 pid 被复用的极端情况）
- [修] 子 agent 申请授权后，主会话停在 waiting 解不开 → hook 记录 `wait_from`（进入等待前的状态）；`SubagentStop` 且再没有别的 agent 在跑时恢复该状态；主会话自己的授权等待、以及任何状态事件都会清掉记录。通知里看不出是哪个 agent 在等，所以宁可晚灭也不早灭
- [修] 槽位字段被写坏时，整轮刷新失败 → 只跳过坏掉的那一个槽位（既有问题）
- [修] `MonitorFromPoint` / `GetMonitorInfoW` 补上 restype / argtypes（HMONITOR 为指针宽度）
- [修] 采样线程停止时不关闭 PDH query，反复开关仪表盘会泄漏句柄 → `Sources.close`；PDH 打开慢于停止时，打开后立即关闭
- [修] 改名写盘失败时，内存里的名字已改、重启后丢失，且用户看不到任何提示 → `NameStore` 先落盘再换内存；main 弹出「改名失败」
- [修] Agent SDK 会话（sdk-ts / sdk-py）仍会上面板 → 改为按 `sdk-` 前缀过滤
- [不修] CLAUDE_PID 的进程名在其他安装方式下可能不是 claude.exe / node.exe：CLAUDE_PID 是 Claude Code 进程自身的 pid，原生版本是 claude.exe，npm 版本是 node.exe，VS Code 扩展启动的也是同一个 CLI。属于推测，没有反例，暂不改；如果实测遇到，再放宽白名单
- 附：全量测试偶尔出现 1 条 SyntaxWarning，来自测试文件里原本就有的 `"E:\p"` 无效转义，只在文件被重新编译时出现，与本次改动无关
