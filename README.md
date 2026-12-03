# TaskLight 🚦

Windows 桌面红绿灯，余光一扫就知道 Claude Code 在忙什么。

不用切窗口、不用盯屏幕 —— 它把「Claude 卡住在等你批准」和「其实早跑完了」这两件最耗时间的事，变成桌面角落一盏灯。**每个会话一行**：迷你红绿灯 + 会话名（自定义名 > `/rename` 标题 > Claude 自动标题 > 目录名），纵向排列，最紧急的排最上；同一项目开了几个会话就各占一行。双击某行可改名，鼠标悬停圆盘 / 行 / 铭牌能看完整信息。

| 灯 | 含义 | 默认表现 |
|---|---|---|
| 🔴🟠 红+橙 | Claude 停下来等你**批准权限** —— 不回去它就一直卡着 | **快闪** |
| 🔴 红 | Claude 正在干活，可以走开 | 慢闪 |
| 🟠 橙 | 前台都停了，但后台子 Agent / Bash / Monitor 还在跑 | 慢闪 |
| 🟠🟢 橙+绿 | 只剩你手动起的常驻开发服务（`uvicorn` / `next dev` …）挂着 | 慢闪（更慢） |
| 🟢 绿 | 全部完成，待机 | 常亮 |

悬浮窗从上到下还有两块：**整机总览**（CPU / 内存 / 磁盘 / 网络 / GPU 五个圆盘，每个下面写占用最高的进程）和**余额铭牌**（CC-Switch 当前渠道的余额与今日花费）；**每一行最左边**是一个小圆盘，圆环 = 该会话进程树的 CPU，中心 = 内存。全部程序化绘制（拉丝金属 + LED 点阵），三块都可以在设置里单独关掉。

闪烁节奏和规则可在**托盘右键 → 设置**里改，作用到每一行；托盘图标本身取所有会话里最紧急的那个颜色。

**每行的名字**按优先级取第一个有的：TaskLight 里的**自定义名** > 你用 `/rename` 设的会话标题 > Claude 自动起的会话标题 > 目录名。**双击某一行**弹出小输入框改自定义名（回车确定，Esc 或点别处取消，清空 = 恢复自动名）；自定义名存在 `~\.claude\tasklight\names.json`，30 天没见到该会话就自动清掉。Windows Terminal / VS Code 标签页里手改的名字 Claude Code 不记录，**读不到**，想要自定义名只能在这里改。名字太长时悬浮窗会**向左加宽**把它完整显示出来（右边缘不动，灯和字号不变），名字变短后再缩回去。

**悬停看详情**：鼠标在总览圆盘、某一行、余额铭牌上停约 0.4 秒，弹出同风格浮窗 —— 总览格显示完整的占用最高进程和前 3 名；行显示完整名字、会话标题、项目完整路径、状态、后台任务 / 常驻服务数、CPU 与内存、会话 id 前 8 位；铭牌显示今日明细。移开、按下鼠标或拖动时立即消失。


## 快速上手

```powershell
python -m pip install -e .
python install_hooks.py
```

然后**重启 Claude Code**（hook 在会话启动时加载，这步不能省），双击 `start.cmd`。

| 操作 | 效果 |
|---|---|
| 灯上左键拖动 | 移动 |
| 拖边缘或四角 | 等比缩放 |
| 托盘左键 | 显示 / 隐藏 |
| 托盘右键 → 设置 | 调闪烁节奏、仪表盘、余额 |
| 托盘右键 → 立即刷新余额 / 今日明细… | 余额铭牌的手动刷新与详情 |
| 托盘右键 → 退出 | 唯一的退出入口 |

位置尺寸会记住。悬浮窗刻意不响应右键，免得误点关掉。

**卸载**：`python install_hooks.py --uninstall`，再删 `~\.claude\tasklight\`。

> 📖 详细说明、设置项、故障排查见 **[使用文档](docs/USAGE.md)**

## 工作原理

```
Claude Code hooks ──写──► ~\.claude\tasklight\sessions\<session_id>.json
                                      │
                                      ▼  每 400ms 读取，每个会话一行
                        悬浮窗（每会话一行）+ 托盘图标（取全局最紧急）
```

三个关键设计：

**全部用低频 hook。** 挂的 8 个事件都是每轮对话触发一次的，刻意不用 `PreToolUse`/`PostToolUse` —— Windows 上每次 hook 都要冷启动一个 Python 进程（约 100ms），挂在高频事件上会实打实拖慢 Claude Code。

**后台任务不靠推断。** `Stop` 的 payload 直接带 `background_tasks` 列表，是 Claude Code 给出的事实，不用扫进程树去猜。运行中的任务再按命令文本分成「常驻开发服务」与「真后台任务」—— 开发服务永不自行退出，跟真后台任务共用一盏橙灯的话橙灯就永远亮着，也就不再有提醒意义。

**子 Agent 也走 `background_tasks`。** 后台 Agent 本身就在这份列表里，不再单独挂 `SubagentStart` 记标记文件；`SubagentStop` 只用来刷新计数（结束中的那个 Agent 会把自己列为运行中，计数时按 `agent_id` 排除）。会话死活按槽位里的 `claude_pid` 判断，进程没了的行会被清掉。

## 性能仪表盘

用来回答「电脑为什么卡」，数据全在本机采样（后台线程每 2 秒一次，不写盘）。

| 位置 | 圆环 | 中心 | 圆盘下面 |
|---|---|---|---|
| 总览 CPU | 整机 CPU 占用 | `NN%` | `CPU` / 占用最高的进程 |
| 总览 内存 | 物理内存占用 | `NN%` | `内存` / 工作集最大的进程 |
| 总览 磁盘 | 最忙那块物理盘的活动时间 | 活动 `NN%` | `磁盘 C:` / IO 速率最高的进程 |
| 总览 网络 | 上下行合计 ÷ 已连接网卡的链路速率 | `X.XM`（MB/s） | `网络` / `—` |
| 总览 GPU | 最忙的 GPU 引擎占用 | `NN%` | `GPU` / 占用最高的进程 |
| 会话行 | 该会话进程树的 CPU，**按整机折算** | 进程树内存（`850M` / `1.2G`） | — |

颜色：<50% 绿、50–80% 橙、≥80% 红。**磁盘例外**：红色要求「活动时间 ≥80% **且**平均排队长度 ≥1」。实测 NVMe 的 C: 活动时间常年 88% 左右，但吞吐只有约 20 MB/s、排队长度约 0.03，其实近乎空载，只看活动时间会一直误报；所以圆环照常显示活动时间（和任务管理器对得上），只有真有 IO 在排队才变红。

网络这一格没有进程名：psutil 在 Windows 上取不到按进程的网络流量，宁可写 `—` 也不瞎猜。

没有数据时（刚启动约 6 秒冷启动、会话行的 `claude_pid` 未知或已不在进程表）显示空表盘和 `—`。

### 已知限制

- 会话行的进程树从槽位的 `claude_pid` 往下数。用 `start` 之类脱离父子关系起的进程算不进该会话
- VS Code 扩展会话的 hook 里是否有 `CLAUDE_PID` 未实测；拿不到的话那行显示空表盘
- CPU% 按整机折算，所以一个跑满单核的进程在 24 线程机器上只显示约 4%；好处是各行相加能和总览 CPU 对得上
- GPU 占用走 Windows 性能计数器，不显示显存；悬停榜单里 GPU 至多一项（PDH 只给出占用最高的那个进程）
- `claude --resume` 是否沿用原 session_id 未验证；如果换了 id，自定义名不会跟过去
- 会话标题读自 transcript 尾部 64KB，刚开的会话在 Claude 起好标题之前显示目录名
- 后台 worker / 后台 agent 发出的「需要你确认」（`worker_permission_prompt`、`agent_needs_input`）在你处理之后，要等到该 agent 结束（且没有别的 agent 还在跑）、主会话 transcript 出现新的对话行，或下一轮对话，红橙快闪才会解除。通知里看不出是哪个 agent 在等，所以宁可晚灭也不早灭
- `Interrupt` 事件在 Claude Code 2.1.335 上已确认存在；更早的版本未验证，如果安装后 hooks 整体失效，先确认版本

### 开销

采样线程只在任一仪表盘开关打开时才运行。实测：

```powershell
python main.py                                  # 先启动 TaskLight
python scripts/measure_overhead.py 300          # 采样 300 秒，输出 CPU 与内存
```

CPU 平均（按整机折算）：0.63%，峰值 3.63%；内存工作集：平均 90 MB，峰值 102 MB（2026-12-03 实测 5 分钟，期间整机 CPU 多在 90% 以上）。

## 余额铭牌

从 CC-Switch 移植的余额条，显示在总览区下面、项目行上面：`$283.32 · 今日 $157.23/$1000.00 · 16%` 加一条 LED 进度条。

- **数据来源**：只读打开 `~\.cc-switch\cc-switch.db`，取当前选中的 Claude 渠道的网关地址和 token，请求 `{网关}/v1/usage`（不走系统代理）。在 CC-Switch 里切换渠道后自动跟着变
- **颜色**：今日花费 ÷ 每日上限，<80% 绿、80%–100% 橙、≥100% 红；数据超过 180 秒没更新整体变暗；出错时第一行显示原因、进度条清空
- **托盘菜单**：「立即刷新余额」、「今日明细…」（渠道、余额、今日花费、请求数、tokens、速率、更新时间）
- **设置**：显示余额铭牌、每日上限（USD，默认 300）、刷新间隔（秒，默认 30，最低 5）
- **多把 key**：额外的 key 存在 `~\.claude\tasklight\balance_keys.json`，**里面是明文 key，不要外传、不要提交到 git**。首次启动会从旧余额条的 `~\.cc-switch-widget\config.json` 迁移一次（旧文件不改不删）
- **旧余额条回退**：旧程序已停用，开机启动项被移到备份目录。要恢复就把 `D:\Program Files\CC-Switch\balance-widget\disabled-startup\CC-Switch 余额条.lnk` 移回 `shell:startup`

## 项目结构

```
tasklight/
├── state.py       灯色判定（纯函数，零 I/O）
├── store.py       槽位读写、陈旧清理、窗口位置
├── transcript.py  授权后解除等待、打断判定、会话标题（读会话 transcript）
├── names.py       自定义会话名（names.json）
├── config.py      闪烁、余额、仪表盘配置
├── assets.py      灯态图加载与红+橙合成
├── layered.py     Win32 分层窗口逐像素 alpha 绘制
├── widget.py      悬浮窗：拖动、缩放、闪烁引擎
├── hover.py       悬停浮窗的内容生成（纯函数）
├── tooltip.py     悬停浮窗（延迟、隐藏、原地刷新）
├── rename_dialog.py  双击改名框
├── popup.py       浮窗与改名框共用的外观和定位
├── settings_window.py  设置界面
├── skin.py        拉丝金属底板、LED 文字与点阵（余额铭牌和仪表盘共用）
├── gauge.py       程序化圆形仪表盘
├── header.py      整机总览区绘制与视图量化
├── metrics.py     性能采样线程与聚合（psutil）
├── pdh.py         Windows PDH 计数器（磁盘、GPU）
├── balance.py     余额轮询（CC-Switch 渠道 → /v1/usage）
├── balance_keys.py  额外 key 文件与旧余额条迁移
├── balance_view.py  余额铭牌的显示状态
├── tray.py        托盘图标
└── winproc.py     进程快照、单实例互斥
hooks/tasklight_hook.py   8 个事件的分派入口
install_hooks.py          幂等安装 / 卸载
scripts/measure_overhead.py  测量 TaskLight 自身 CPU / 内存
```

## 开发

```powershell
python -m pytest -q                 # 612 项测试（另有 1 项集成测试默认跳过）
python scripts/preview_widget.py    # 手动预览五种灯态
python scripts/preview_widget.py --export-gauges   # 导出仪表盘与完整面板 PNG
python scripts/preview_widget.py --export-hover    # 导出悬停浮窗示意图
```

设计文档见 `docs/superpowers/specs/`，hook payload 实测结论见 `docs/hook-payload-findings.md`。

## 环境要求

Windows 10/11 · Python 3.13+（需 tkinter）· 依赖 `pystray` + `Pillow` + `psutil`（仅界面侧，hook 只用标准库）
