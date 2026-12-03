# 迭代 2026-12-03：新版兼容修复 + 性能监测仪表盘 + 余额条移植

## 背景与目标

**背景一：Claude Code 已从 2.1.220 升到 2.1.335。** 10 个已挂事件仍在、`Stop.background_tasks` 字段格式兼容、235 项测试全绿，基础链路未断。但静态读 `claude.exe` 与现有槽位发现以下问题（编号沿用评估结论）：

| 编号 | 问题 | 证据 |
|---|---|---|
| P1 | 按 Esc 中断 / 拒绝授权后不发 `Stop`，槽位卡在 busy（红灯）最长 4 小时 | 槽位 `2be71a4a`（Shanhai_Godot）停在 busy，transcript 末行 `[Request interrupted by user]`；近一月 723 个会话中 17 个有中断。新版新增低频事件 `Interrupt`，payload 带 `source`/`reason`（Esc=`user/stop`，拒绝授权=`system/permission_denied`） |
| P2 | `claude -p` / SDK 会话不发 `Stop`，留下假红灯行（`Temp`、`scratchpad`） | 5 个槽位卡 busy，transcript 的 `entrypoint` 全是 `sdk-cli`；本会话环境变量 `CLAUDE_CODE_ENTRYPOINT=cli` |
| P3 | `background_tasks` 新增类型：`monitor` / `local_agent` / `local_workflow` / `dream` / `auto_mode_scan` / `remote_agent` / `mcp_task` / `in_process_teammate` / `monitor_ws`，目前一律算橙灯 | 序列化函数中 `local_bash` 才带 `command`；Monitor 近一月用了 1327 次，持续型监听会让橙灯常亮 |
| P4 | 新 Notification 类型 `worker_permission_prompt`、`agent_needs_input` 未接；`AskUserQuestion`（120 个会话用过）是否发通知未知 | 二进制中的 `notificationType` 字面量 |
| P5 | `TaskCreated/TaskCompleted` 实为 **Todo 任务列表**事件（payload 带 `task_subject`/`teammate_name`），不是后台任务；未完成 todo 会亮橙灯，删除的 todo 标记残留 4 小时 | 二进制中的 payload 构造代码 |
| P6 | 陈旧槽位文件从不删除（`sessions/` 积了 26 个，最早 10 月） | 目录列表 |
| — | 遗留：`SubagentStop` 漏发导致 `agents/` 标记残留（2026-08-14 推迟的问题） | 见上次记录 |

**背景二：用户新需求。** 用户经常感觉电脑很卡，但不知道从哪里查。需要：

1. **每行左侧加一个圆形仪表盘**：圆环表示该项目 Claude 会话**整棵进程树**的 CPU 占用（按整机折算的百分比），中心数字表示内存占用。
2. **顶部加整机总览**：一排 5 个同款小圆盘，分别是 CPU / 内存 / 磁盘 / 网络 / GPU；每个圆盘下面写**当前占用最高的进程名**。
3. **风格和红绿灯一致**：拉丝金属 + LED 点阵，用**代码程序化绘制**（不做 PNG 素材）。
4. **把 CC-Switch 余额条移植进来**（原程序 `D:\Program Files\CC-Switch\balance-widget\widget.py`）：在总览区下面加一条金属铭牌，显示余额、今日花费/每日上限、百分比和 LED 进度条。原来右键菜单里的功能搬到托盘菜单和设置窗口。旧余额条停用，TaskLight 仍然手动启动。

**本机硬件（实测）**：i9-12900KF 24 线程 / 128 GB / RTX 4080 / Samsung 980 PRO 2TB（C:）+ 2× ST4000NM000B 机械盘（D: E: F:）/ 以太网 1000 Mbps。

**目标**：阶段 A 修完新版兼容问题，阶段 B 上线性能仪表盘，阶段 C 移植余额条。TaskLight 自身 CPU 占用要压在**整机 1% 以内**（监控工具不能成为卡顿的来源）。

**执行顺序**：A → C → B。C 和 B 互不依赖，C 工作量小，可以先替换掉旧余额条。两个阶段都要用到金属底板、LED 点阵这些绘制基础件，统一放在 `tasklight/skin.py`，**先做的那个阶段负责建，后做的直接复用**。

## 全局约束

- `hooks/`、`tasklight/store.py`、`tasklight/state.py`、`tasklight/winproc.py` **只能用标准库**；`psutil` 只能在界面侧新模块里用
- hook 任何情况下 `exit 0`；所有落盘 id 都要先过 `sanitize_id()`
- 测试一律用 `tmp_path` / 注入的假数据源，**禁止碰真实目录或依赖真实进程表**
- 函数 <50 行、文件 <800 行、嵌套 <4 层；数据类型用 frozen dataclass，不就地修改
- **测 hook 必须用交互式会话**（`claude -p` 不发后置事件，见 `docs/hook-payload-findings.md`）
- 采样线程**绝不碰 tkinter**：只产出不可变快照，由主线程读取（引用替换是原子的）
- `psutil.process_iter` 冷启动实测 **6.2 秒**（489 个进程），之后约 47ms —— 只能放后台线程
- 每个任务完成后运行 `python -m pytest -q`，全绿才能进入下一个任务
- 文档以实测为准：写进文档的数字和命令都要实际跑过

## 新增依赖

| 包 | 用途 | 位置 |
|---|---|---|
| `psutil>=7` | 进程树 CPU / 内存 / IO，整机 CPU / 内存 / 网络 | `pyproject.toml` dependencies（本机已装 7.0.0） |

GPU 和磁盘繁忙度走 Windows PDH 性能计数器（ctypes 调 `pdh.dll`），**不引入 `nvidia-ml-py`**：PDH 能拿到按进程拆分的 GPU 占用，而且不挑显卡厂商（实测 `\GPU Engine(*engtype_3D)\Utilization Percentage` 与 `\PhysicalDisk(*)\% Idle Time` 均可读）。

---

## 阶段 A：新版兼容修复

### T1 交互式抓样（需要用户配合操作）

- **做什么**：临时挂一个 payload 记录 hook，在**交互式**会话里逐个触发下表场景，把实测结论写进文档，然后摘掉记录 hook。
- **改哪里**：
  - 新建 `scripts/dump_payload.py`（只用标准库）：把 stdin 原始字节按 UTF-8 解码，加上环境变量 `CLAUDE_PID`、`CLAUDE_CODE_ENTRYPOINT`、`CLAUDE_CODE_SESSION_ATTENDED` 的值以及父进程 pid，追加写到 `~/.claude/tasklight/dump/<事件名>.jsonl`。
  - 临时往 `~/.claude/settings.json` 挂这些事件：`Interrupt`、`Notification`（不设 matcher）、`PermissionRequest`、`PermissionDenied`、`Stop`、`SubagentStart`、`SubagentStop`、`TaskCreated`、`SessionStart`、`SessionEnd`、`UserPromptSubmit`。挂之前先备份 settings.json。**注意 CC-Switch 可能把它冲掉**，每个场景做之前先确认 hooks 段还在。
  - 结论追加到 `docs/hook-payload-findings.md`，新章节标题为「2.1.335 复测」。
- **场景清单**：

| # | 操作 | 要回答的问题 |
|---|---|---|
| S1 | Claude 跑长命令时按 Esc | 是否发 `Interrupt`？是否也发 `Stop`？payload 里有没有 `background_tasks`？ |
| S2 | 弹出权限框后选「拒绝」；再试一次「拒绝并附说明」 | 分别发了哪些事件？`reason` 是什么？附说明时这一轮是否继续？ |
| S3 | 让 Claude 调用 `AskUserQuestion`，等 10 秒再回答 | 是否发 `Notification`？`notification_type` 是什么？是否发 `PermissionRequest`？ |
| S4 | 让 Claude 起一个 `Monitor`（持续型和一次性各一个） | `background_tasks` 里的 `type`、`status`、有没有 `command`、有没有 persistent 标记 |
| S5 | 让 Claude 派一个后台 Agent（`run_in_background`） | `background_tasks` 里是否出现 `local_agent`？结束后 `SubagentStop` 是否可靠触发？ |
| S6 | 后台起 `python -m http.server`，再起一个 `sleep 300` | `local_bash` 的字段格式是否和 2.1.220 一致 |
| S7 | 在临时目录执行 `claude -p "回复ok"` | 发了哪些事件？hook 进程里 `CLAUDE_CODE_ENTRYPOINT` 的值？ |
| S8 | 让 Claude 用 `TaskCreate` 建 2 条 todo，完成 1 条、删除 1 条 | 删除时是否发 `TaskCompleted` |
| S9 | 所有场景通用 | hook 进程能否读到 `CLAUDE_PID`？值是否就是该会话的 `claude.exe`？VS Code 扩展会话里是否也有？ |

- **验收标准**：
  - `docs/hook-payload-findings.md` 有「2.1.335 复测」章节，S1–S9 每项都写了**实际观察到的事件和字段**（没观察到就写"未触发"，不能空着）
  - 执行 `python -c "import json,pathlib;print([k for k,v in json.loads((pathlib.Path.home()/'.claude'/'settings.json').read_text(encoding='utf-8'))['hooks'].items() if 'dump_payload' in json.dumps(v)])"`，输出 `[]`
  - `~/.claude/tasklight/dump/` 已删除

### T2 处理 `Interrupt`：中断后不再卡红灯（P1）

- **做什么**：hook 收到 `Interrupt` 时把槽位置为 idle。payload 里有 `background_tasks` 就顺带更新计数，没有就保留原值。
- **改哪里**：
  - `hooks/tasklight_hook.py` 的 `STATE_EVENTS` 加上 `"Interrupt": SESSION_IDLE`（若 T1 证实 `Interrupt` 后还会补发 `Stop`，同样保留，两者幂等）
  - `install_hooks.py` 的 `HOOK_ENTRIES` 加 `"Interrupt": [{}]`
  - `tests/test_hook.py`、`tests/test_install_hooks.py` 补用例
- **前置**：T1 的 S1/S2 证实中断时会发 `Interrupt`。如果没发，本任务改为「transcript 末行是 `[Request interrupted by user…]` 时把 busy 显示成 idle」，在 `transcript.py` 里实现，判定方式与现有的 `clear_resumed_waiting` 对称。
- **验收标准**：
  - `python -m pytest -q tests/test_hook.py tests/test_install_hooks.py` 全绿，并包含新用例：`Interrupt` 让 busy 变 idle；`Interrupt` 不带 `background_tasks` 时保留原来的 `bg_count`
  - 重装 hooks 并重启 Claude Code 后手动验证：Claude 忙碌时按 Esc，该行 **2 秒内**不再是红灯

### T3 跳过 `-p` / SDK 会话（P2）

- **做什么**：hook 进程的环境变量 `CLAUDE_CODE_ENTRYPOINT` 是 `sdk-cli`（以 T1 的 S7 实测值为准）时直接返回，不写槽位。
- **改哪里**：`hooks/tasklight_hook.py` 的 `handle()` 开头；判断函数接收注入的 env，方便测试。`tests/test_hook.py` 补用例。
- **验收标准**：
  - 单测：entrypoint 为 `sdk-cli` 时 `tmp_path` 下不产生任何文件；为 `cli` 或缺省时行为不变
  - 手动验证：在临时目录执行 `claude -p "回复ok"` 后，`~/.claude/tasklight/sessions/` 下没有新增槽位

### T4 摘掉 Todo 事件（P5）

- **做什么**：删除 `TaskCreated` / `TaskCompleted` 的处理逻辑和 `tasks` 标记机制。
- **改哪里**：
  - `install_hooks.py` 的 `HOOK_ENTRIES` 去掉这两个事件（`install()` 会先按脚本路径清理旧条目，重装即可摘除）
  - `hooks/tasklight_hook.py` 去掉对应分支
  - `tasklight/store.py` 的 `MARK_KINDS` 去掉 `"tasks"`；`prune_orphans` 顺带清理遗留的 `tasks/` 目录
  - `tasklight/state.py` 的 `Slot` 去掉 `pending_tasks`
  - 同步更新测试
- **验收标准**：
  - `grep -rn "TaskCreated\|TaskCompleted\|pending_tasks" tasklight hooks install_hooks.py` 无输出
  - pytest 全绿
  - 执行 `python install_hooks.py` 后，settings.json 里不再有指向 tasklight 的 `TaskCreated` / `TaskCompleted` 条目

### T5 按抓样结论处理新任务类型与新通知（P3、P4、遗留的 agent 标记）

决策规则**事先定好**，T1 只负责提供事实，执行时不临场发挥：

| 子项 | T1 观察到 | 处理 |
|---|---|---|
| 5a | `dream` / `auto_mode_scan` 在 `Stop` 时出现在 running 列表里 | 不计入任何灯（这是 Claude Code 内部任务，用户不需要等它） |
| 5b | `monitor` 有 persistent 标记 | 持续型计入「常驻服务」，一次性计入后台；没有标记就一律算后台，并在文档里写明这个限制 |
| 5c | `worker_permission_prompt` / `agent_needs_input` 能经 Notification hook 送达 | 计为 waiting（红橙快闪）；matcher 改为 `permission_prompt\|worker_permission_prompt\|agent_needs_input` |
| 5d | `AskUserQuestion` 触发了 `permission_prompt` 或 `PermissionRequest` | 已被现有逻辑覆盖，或改挂 `PermissionRequest` 计为 waiting；都没有触发就记进「已知限制」，不另想办法 |
| 5e | 后台 Agent 以 `local_agent` 出现在 `background_tasks` 里 | 删掉 `SubagentStart/Stop` 的标记机制（`agents/` 目录、`pending_agents`），根治遗留的标记残留问题；`SubagentStop` 只保留更新 `background_tasks` 计数的作用 |

- **改哪里**：`hooks/tasklight_hook.py` 的 `_running_counts`（按 `type` 分类，不只看 `command`）、`install_hooks.py`、`tasklight/store.py`、`tasklight/state.py` 及对应测试。
- **验收标准**：
  - 每个子项要么有对应单测，要么在 `docs/hook-payload-findings.md` 写明「未触发 → 不处理」以及原因
  - pytest 全绿

### T6 槽位记录 `claude_pid`：按进程判断会话是否还活着（P6）

- **做什么**：hook 写槽位时带上 `claude_pid`（来自 `CLAUDE_PID`；T1 证实拿不到的话，用 `winproc` 沿父进程链往上找第一个 `claude.exe`，只在 `SessionStart` / `UserPromptSubmit` 时查）。面板每 2 秒扫一次进程时，把 `claude_pid` 已不在、或已不是 `claude.exe` 的槽位删掉（原来「一个 claude.exe 都没有才清空」的兜底保留）。同时删除超过 `STALE_SECONDS` 的槽位文件。
- **作用**：一次兜住「终端直接关掉、没发 `SessionEnd`」以及 P1、P2 的残留；阶段 B 也要靠它把进程归到项目。
- **改哪里**：`hooks/tasklight_hook.py`、`tasklight/store.py`（`Slot` 加 `claude_pid: int = 0`；新增删除陈旧槽位文件的函数）、`tasklight/state.py`、`main.py` 的 `_drop_if_claude_gone`、`tasklight/winproc.py`。
- **验收标准**：
  - 单测：pid 不在进程表里 → 删槽位；pid 在但进程名不是 `claude.exe`（pid 被复用）→ 删；`claude_pid=0`（旧槽位）→ 保持原来的行为；超过 4 小时的槽位文件被删
  - 手动验证：开一个 Claude 会话，直接关掉终端窗口，**4 秒内**该行消失

---

## 阶段 B：性能监测仪表盘

### 设计决定（已和用户确认，执行时不改）

| 项 | 决定 |
|---|---|
| 每行仪表盘 | 圆环 = 该项目所有会话进程树的 CPU 合计，按**整机**（24 线程）折算的百分比，口径和任务管理器「进程」页一致；中心 = 内存（工作集）合计，`<1 GB` 显示 `850M`，否则显示 `1.2G` |
| 进程树范围 | 从槽位的 `claude_pid` 往下的全部子孙进程：Bash、测试、dev server、MCP server 都算。用 `start` 脱离父子关系起的进程算不到，写进已知限制 |
| 顶部总览 | 一排 5 个小圆盘：CPU% / 内存% / 磁盘繁忙% / 网络 / GPU%；圆盘下面依次是标签和**占用最高的进程名** |
| 磁盘口径 | 圆环 = 最忙那块物理盘的活动时间%（`100 − % Idle Time`），标签写盘符（如 `C:`）。**变红条件是「活动时间 ≥80% 且平均排队长度 ≥1」**，见下方说明 |
| 网络口径 | 圆环 = 上下行合计 ÷ 已连接网卡的链路速率（本机以太网 1000 Mbps）；中心显示 MB/s。**拿不到按进程的网络流量**（psutil 在 Windows 上不支持），这一格的进程名显示 `—` |
| GPU 口径 | 用 PDH `GPU Engine` 计数器：先按引擎把各进程加总，再取最忙的那个引擎（与任务管理器算法一致）；占用最高的进程 = 加总后最大的 pid。不显示显存 |
| 颜色 | 沿用红绿灯的配色：<50% 绿、50–80% 橙、≥80% 红（RGB 从 `IMAGE/L_*.png` 的亮灯中心取样） |
| 刷新 | 后台线程每 2 秒采样一次；数值按 1% 量化，量化后没变就不重绘 |
| 可关闭 | 设置里加两个开关：「显示整机总览」「显示每行仪表盘」，默认都开 |

**为什么磁盘不能只看活动时间**：2026-12-03 实测，C:（980 PRO）的 `% Idle Time` 只有约 12–15%，也就是"88% 繁忙"；但同一时刻吞吐只有约 20 MB/s，平均排队长度约 0.03，对 NVMe 盘来说几乎是空载。NVMe 处理大量零碎小 IO 时活动时间会严重偏高，任务管理器的"活动时间"也是这个数。只按活动时间变红会一直误报，用户会被引到错误的排查方向。所以圆环照常显示活动时间（和任务管理器对得上），**红色告警额外要求排队长度 ≥1**，表示真的有 IO 在排队。

### T7 `tasklight/pdh.py`：PDH 计数器封装

- **做什么**：用 ctypes 封装 `pdh.dll`（`PdhOpenQueryW` / `PdhAddEnglishCounterW` / `PdhCollectQueryData` / `PdhGetFormattedCounterArrayW` / `PdhCloseQuery`），支持带通配符的实例数组。提供两个读取函数：
  - 每块物理盘的活动时间%和平均排队长度，排除 `_Total`
  - `GPU Engine` 的「按引擎取最大、按 pid 加总」结果，实例名用正则解析 `pid_(\d+)_.*_eng_(\d+)_engtype_(\w+)`
- **改哪里**：新建 `tasklight/pdh.py` 和 `tests/test_pdh.py`。测试只覆盖实例名解析和聚合纯函数；真实 PDH 调用另写一个标了 `@pytest.mark.integration`、默认跳过的用例。
- **验收标准**：
  - pytest 全绿
  - 执行 `python -c "from tasklight import pdh; import time; q=pdh.open_default(); time.sleep(1); print(pdh.read_disks(q)); print(pdh.read_gpu(q))"`，打印出 3 块盘的数据和 GPU 结果，单次读取耗时 <20ms（实测值写进 HANDOFF 或提交说明）
  - 任何 PDH 调用失败都降级为空结果，不抛异常

### T8 `tasklight/metrics.py`：采样与聚合

- **做什么**：
  - 纯函数：输入两次进程表快照（pid、ppid、name、cpu_times、内存、io 字节数）加上时间间隔，算出各进程的 CPU%、IO 速率；再给定「项目键 → claude_pid 列表」，汇总每个项目的进程树负载 `ProjectLoad(cpu_pct, mem_bytes)`；算出整机 `SystemLoad`（5 项数值，每项附带占用最高的进程名）
  - `MetricsSampler` 线程：每 2 秒采一次，数据源（psutil 和 PDH）都通过注入传入；最新结果放在一个属性上，供主线程读取；`stop()` 后线程在 2 秒内退出
- **改哪里**：新建 `tasklight/metrics.py` 和 `tests/test_metrics.py`；`pyproject.toml` 加 `psutil>=7`。
- **验收标准**：
  - 单测：父子孙三层进程树按项目正确加总；两个项目的进程树互不串；pid 两次快照之间消失或被复用时不报错、不产生负数；CPU% 按逻辑核数折算；占用最高的进程判断正确；网络那一格的进程名为 `—`
  - 首次采样在线程里完成，构造 `MetricsSampler` 不阻塞调用方（单测断言构造耗时 <50ms）
  - pytest 全绿

### T9 `tasklight/gauge.py`：程序化绘制仪表盘（需要用户看图确认）

- **做什么**：用 Pillow 画一个圆形仪表盘，尺寸可以任意缩放：
  - 外圈：拉丝金属表圈，用径向渐变和高光弧做出来，跟灯的金属面板同一色调
  - 内圈：黑色表面
  - 刻度：270° 的 LED 点阵弧，点亮的点数按数值比例，未点亮的点用灯熄灭时的暗灰色
  - 中心：数字，带一层与当前颜色相同的轻微光晕
  - 小尺寸下自动减少点数，保证点不会糊成一片
  - 结果按（直径、量化后的数值、颜色、中心文字）做 `lru_cache` 缓存
- **改哪里**：新建 `tasklight/gauge.py`、`tests/test_gauge.py`；`scripts/preview_widget.py` 增加仪表盘预览，在 32 / 64 / 128 px 三个尺寸下各画 0% / 45% / 75% / 100% 四个数值，导出为一张 PNG。
- **验收标准**：
  - 单测：输出尺寸正确；颜色按阈值切换；0% 时没有点亮的点、100% 时全部点亮（通过采样像素断言）；相同参数第二次调用命中缓存
  - 预览 PNG 生成后放在灯图旁边交给**用户确认风格**，确认通过才进入 T10（用户反馈写进本文件的「审查记录」）

### T10 面板集成：顶部总览 + 每行仪表盘

- **做什么**：
  - `ProjectRow` 加一个 `key` 字段（归一化后的 cwd），用来对上 `ProjectLoad`
  - `panel.render_panel` 增加参数 `loads: dict[str, ProjectLoad]` 和 `system: SystemLoad | None`；顶部画总览区，每行最左边画仪表盘，直径等于灯图高度；所有尺寸都按窗口宽度的比例推导，和现有布局一致
  - `panel_height` 计入总览区的高度
  - widget 在负载数据（量化后）变化时重绘；整个总览区都可以拖动，边缘缩放的判定区域覆盖新的总高度
  - `main.py`：启动时创建 `MetricsSampler`，每次 tick 把 `{项目 key: [claude_pid…]}` 交给它，取回最新的负载结果交给 widget；退出时调用 `stop()`
- **改哪里**：`tasklight/state.py`、`tasklight/panel.py`、`tasklight/widget.py`、`main.py` 以及对应测试（`test_panel.py`、`test_drag.py`）。
- **验收标准**：
  - 单测：有总览区时 `panel_height` 正确；没有负载数据的行（`claude_pid` 未知）显示空表盘，不报错；关掉两个开关后布局和本迭代之前**逐像素一致**（拿旧版渲染结果做基准图对比）
  - `python scripts/preview_widget.py` 能渲染出五种灯态 + 总览区 + 每行仪表盘
  - 手动验证：真实运行时，在某个项目里让 Claude 跑 `python -c "while True: pass"`，该行圆环在 4 秒内升到约 4%（1/24 核）；顶部 CPU 圆盘下面显示 `python.exe`

### T11 设置项

- **做什么**：`Config` 加 `show_system_header: bool = True` 和 `show_row_gauges: bool = True`；设置窗口加两个勾选框，改完立即生效。
- **改哪里**：`tasklight/config.py`、`tasklight/settings_window.py`、`tests/test_config.py`、`tests/test_settings_save.py`。
- **验收标准**：单测覆盖默认值、坏值回落到默认、能正确读写；手动验证勾选后立刻生效，重启后保持。

### T12 开销验收与文档

- **做什么**：
  - 写 `scripts/measure_overhead.py`：用 psutil 跟踪 TaskLight 进程 5 分钟，输出 CPU 平均值和峰值、内存
  - 更新 README / USAGE：仪表盘和总览分别是什么意思、磁盘为什么看排队长度、网络那一格为什么没有进程名、已知限制
- **验收标准**：
  - 采样 5 分钟，TaskLight 的 CPU 平均值 **<1%（按整机折算）**，内存 <200 MB；把实测数字写进 USAGE
  - 文档里的每个数字和命令都实际跑过
  - pytest 全绿

---

## 阶段 C：移植 CC-Switch 余额条

### 原程序要点（实现者必读，原文件 `D:\Program Files\CC-Switch\balance-widget\widget.py`）

- **数据来源**：每次轮询都以只读方式（`file:…?mode=ro`）打开 `~/.cc-switch/cc-switch.db`，执行 `SELECT name, settings_config FROM providers WHERE app_type='claude' AND is_current=1`，从 `settings_config.env` 取 `ANTHROPIC_BASE_URL` 和 `ANTHROPIC_AUTH_TOKEN`。在 CC-Switch 里切换渠道后会自动跟着切
- **请求**：`GET {base}/v1/usage`，请求头 `Authorization: Bearer {token}`，超时 20 秒，**不走系统代理**（`ProxyHandler({})`）
- **字段**：余额取 `remaining`，没有就取 `balance`；今日数据取 `usage.today.{cost, requests, total_tokens}`；速率取 `usage.{rpm, tpm}`；单位取 `unit`，默认 USD
- **多 key 合计**：余额是账号级的，只取一份；今日花费、请求数、tokens、rpm、tpm 按 key 累加。任何一把 key 请求失败，整轮都显示报错，不能悄悄少算
- **颜色档位**：今日占比 <80% 绿、80%–100% 黄、≥100% 红（数字也变红）。**沿用这套阈值**，不改成性能仪表盘的 50/80，这是用户用惯了的规则
- **过期**：数据超过 180 秒没更新，文字变暗
- **报错**：显示 `⚠ HTTP 401`、`⚠ 网络不可达 …`、`⚠ CC-Switch 中没有选中的 Claude provider` 这类文案
- **凭证**：token 只在内存里用，不写盘、不写日志、不出现在报错文案里

**用户现有配置**（`~/.cc-switch-widget/config.json`）：`dailyLimitUsd=1000.0`、`refreshSeconds=30`、`extraTokens` 里有 1 把 key。`x`/`y`/`opacity` 不迁移。

### T13 `tasklight/balance.py`：数据层

- **做什么**：把原程序的这些函数移植过来，行为保持一致：`read_current_provider`、`fetch_usage`、`parse_snapshot`、`merge_snapshots`、`format_money`、`format_tokens`。返回不可变的 `BalanceSnapshot`（frozen dataclass），出错时返回 `BalanceError(message)`。`BalancePoller` 线程负责轮询：数据库路径、请求函数、时钟都通过注入传入；支持 `refresh_now()` 和 `stop()`；最新结果放在一个属性上，供主线程读取。
- **新增的校验**（系统边界）：`ANTHROPIC_BASE_URL` 必须是 `http://` 或 `https://` 开头，否则报「渠道网关地址不合法」，不发请求。
- **改哪里**：新建 `tasklight/balance.py`、`tests/test_balance.py`。只用标准库（`sqlite3`、`urllib`）。
- **验收标准**：
  - 单测覆盖：用 `tmp_path` 建一个假的 cc-switch.db，能读出当前渠道；没有选中渠道、缺 token、URL 不合法分别报对应的错；`remaining` 和 `balance` 两种字段名都能识别；多 key 合计时余额只算一份；其中一把 key 失败整轮报错；**所有报错文案里都不包含 token 字符串**（断言）；`refresh_now()` 能立刻触发下一轮；`stop()` 后线程 1 秒内退出
  - pytest 全绿

### T14 配置与一次性迁移

- **做什么**：
  - `Config` 加 `show_balance: bool = True`、`balance_daily_limit_usd: float = 300.0`（≥0.01）、`balance_refresh_seconds: int = 30`（≥5）；`from_dict` 逐字段校验，坏值回落到默认
  - 额外的 key 存在**单独的文件** `~/.claude/tasklight/balance_keys.json`，格式 `{"extraTokens": [...]}`，不进 `config.json`，设置窗口不显示也不编辑
  - 启动时做一次迁移：`balance_keys.json` 不存在、但旧文件 `~/.cc-switch-widget/config.json` 存在时，把 `extraTokens` 写进 `balance_keys.json`；`config.json` 里还没有这两个余额字段时，把 `dailyLimitUsd`、`refreshSeconds` 写进去。**旧文件不删、不改**
- **改哪里**：`tasklight/config.py`、新建 `tasklight/balance_keys.py`（读写 key 文件和迁移逻辑）、`tests/test_config.py`、新建 `tests/test_balance_keys.py`。
- **验收标准**：
  - 单测：迁移只发生一次（第二次启动不覆盖）；旧文件缺失或格式坏时安静跳过；旧文件迁移前后内容逐字节相同；`config.json` 里不出现 `extraTokens`
  - 真实环境跑一次迁移后执行 `python -I -c "import json,pathlib;d=json.loads((pathlib.Path.home()/'.claude'/'tasklight'/'balance_keys.json').read_text(encoding='utf-8'));print(len(d['extraTokens']))"`，输出 `1`（**只打印数量，不打印 key**）

### T15 余额铭牌的绘制与面板集成

- **做什么**：
  - `tasklight/skin.py`（阶段 B 还没做的话由这里新建）：拉丝金属底板（横向细噪声纹理 + 圆角 + 四角螺丝，和灯图面板一个色调）、LED 文字（带同色轻微光晕）、LED 点阵进度条（点亮的点用状态色，没点亮的用灯熄灭时的暗灰色）
  - 铭牌内容：第一行 `$283.32 · 今日 $157.23/$1000.00 · 16%`，第二行 LED 进度条；数据过期时整体变暗；出错时第一行显示报错文案，进度条清空
  - 面板从上到下的顺序：总览区（阶段 B）→ 余额铭牌 → 项目行；每块都能单独关掉，`panel_height` 按实际显示的块计算
  - 余额数据变化或过期状态翻转时才重绘
- **改哪里**：`tasklight/skin.py`、`tasklight/panel.py`、`tasklight/widget.py`、`main.py`（启动时创建 `BalancePoller`，退出时 `stop()`）、`scripts/preview_widget.py`，以及对应测试。
- **验收标准**：
  - 单测：三种颜色档位的进度条取色正确（采样像素）；过期时文字亮度低于正常状态；报错状态下渲染不抛异常；`show_balance=False` 时布局和本阶段之前逐像素一致
  - `python scripts/preview_widget.py` 导出正常、预警、超限、过期、报错五种铭牌状态的图，**交给用户确认风格**，反馈写进「审查记录」
  - 手动验证：在 CC-Switch 里切换渠道，30 秒内铭牌数据跟着变

### T16 托盘菜单与设置窗口

- **做什么**：
  - 托盘菜单加「立即刷新余额」「今日明细…」两项。明细弹窗的内容和原程序 `_show_details` 一致：渠道名和统计了几把 key、余额、今日花费、每日上限、剩余额度、请求数、tokens、速率、更新时间。弹窗要通过 `root.after` 转回主线程再创建
  - 设置窗口加一个「余额」分组：显示余额铭牌（勾选框）、每日上限（USD）、刷新间隔（秒）
  - 悬浮窗**仍然不响应右键**
- **改哪里**：`tasklight/tray.py`、`tasklight/settings_window.py`、`main.py`、`tests/test_tray.py`、`tests/test_settings_save.py`。
- **验收标准**：单测覆盖菜单项回调和设置项的读写；手动验证改了上限后铭牌百分比立刻变化，改了刷新间隔后下一轮按新间隔轮询。

### T17 停用旧余额条与文档

- **做什么**：
  - 用户确认 TaskLight 里的余额显示和旧余额条数字一致后：结束正在运行的旧余额条进程，把开机启动项 `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\CC-Switch 余额条.lnk` **移到** `D:\Program Files\CC-Switch\balance-widget\disabled-startup\` 备份（不删除），旧程序目录和 `~/.cc-switch-widget/` 都保持原样，随时可以回退
  - README、USAGE 加余额铭牌的说明：数据来源、颜色档位、多 key 文件的位置，以及**这个文件里是明文 key，不要外传**；写明回退方法
- **前置**：动启动项之前**先征求用户同意**。
- **验收标准**：
  - 启动目录里已经没有 `CC-Switch 余额条.lnk`，备份目录里有
  - 执行 `powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*balance-widget*widget.py*' } | Measure-Object | Select-Object -ExpandProperty Count"`，输出 `0`
  - 文档中的路径和命令都实际跑过

---

## 约束与开放问题

1. **T1 需要用户在交互式会话里亲手操作**（按 Esc、点拒绝、回答问题），Claude 不能代替。T2–T6 的部分实现依赖 T1 的结论。
2. **哪些情况可能需要回头改计划**：
   - T1 发现 hook 进程里拿不到 `CLAUDE_PID`，T6 改用沿父进程链往上找；如果 VS Code 扩展会话也找不到 `claude.exe`，那这类会话的行仪表盘就是空的，记进已知限制
   - T7 实测 PDH 的 GPU 计数器单次读取超过 50ms（实例可能有几百个），改为每 6 秒读一次 GPU
3. **CPU% 口径**：按整机折算，一个跑满单核的进程只显示约 4%。好处是各行相加能和顶部 CPU 对得上；代价是数字看起来偏小。如果用户觉得不直观，可以在 T9 看图时改成「按单核折算，可超过 100%」。
4. **明确不做**：显存、按进程的网络流量、历史曲线、告警通知、把监测数据写到磁盘；余额超限弹系统通知（原余额条也只变色）；Codex / Gemini 渠道的余额（原余额条同样不支持，接口地址未知）；TaskLight 开机自启（用户选择继续手动启动）。
5. **余额请求不走系统代理**，沿用原余额条的实测结论（网关直连可达）。如果以后网络必须走代理，要改 `balance.fetch_usage` 里的 `ProxyHandler({})`。

## 审查记录

### [Claude 2026-12-03] 执行记录

用户要求一口气做完、中间不确认，所以 T9、T15 的「交给用户确认风格」改为 Claude 看预览图把关；T17 停用旧余额条也直接执行（启动项是移走备份，不是删除）。

| 任务 | 结果 | 偏离或补充 |
|---|---|---|
| T1 | 部分完成 | Esc 中断、拒绝授权、`AskUserQuestion`、`TaskCreate` 要人手操作，改用静态证据，结论写在 `docs/hook-payload-findings.md`「2.1.335 复测」。实测发现 `background_tasks` 的 `type` 是 `shell`/`monitor`/`subagent`，结束中的子 agent 会把自己列为 running；2.1.335 的 `-p` 已经会发 `Stop`/`SessionEnd` |
| T2 | 完成 | 因为 `Interrupt` 没实测，**同时**加了 transcript 兜底（末行 `[Request interrupted by user…]` 就显示 idle） |
| T3–T6 | 完成 | T5 全部按「对代码的影响」小节执行；agent 标记机制整个删除；`SubagentStop` 计数时排除自身 |
| T7/T8 | 完成 | PDH 读取实测 3.6ms，没做 GPU 降频。**真机发现 PDH 初始化在整机 CPU 99% 时要 32 秒**，原实现让所有仪表盘陪着空等，已改为独立线程初始化（有回归测试）。**链路速率误取到 VPN 网卡的「未知」值 4294**，已排除（有回归测试） |
| T9/T10/T11 | 完成 | 看图发现总览区进程名压到四角螺丝，已加大留白。开关不放在 `render_panel` 的 config 里，而是显式参数，以保住「关掉时逐像素一致」的基准（48 组哈希） |
| T12 | 完成 | 开销数字见文档「开销」小节 |
| T13/T14 | 完成 | 补修：网关返回字段类型不对时，`AttributeError` 会打死轮询线程 |
| T15/T16 | 完成 | 看图发现报错前缀 `⚠` 在微软雅黑里是方块，改成「异常 ·」 |
| T17 | 完成 | 真实渠道新旧实现对比：余额、今日花费、请求数、key 数完全一致。旧启动项移到 `D:\Program Files\CC-Switch\balance-widget\disabled-startup\`，迁移在真实目录跑过一次（上限 $1000、间隔 30 秒、1 把 key，`config.json` 不含 key） |

**真机顺带发现**：2026-12-03 下午整机 CPU 持续 99%，主因是 `AI-StoryForge-ui-v4/frontend` 会话后台跑全量质量门，vitest 起了 18 个 node worker（每个约占整机 3%）。

**仍需用户人工验证**：Esc 中断后灯是否 2 秒内退出红灯；拒绝授权；`AskUserQuestion` 是否亮红橙；直接关终端后该行是否 4 秒内消失；VS Code 扩展会话能否读到 `CLAUDE_PID`。
