# Hook Payload 实测结论

**日期**：2026-08-04　**环境**：Windows 11 / Claude Code 2.1.220 / Python 3.13.2

采样方式：临时挂 `dump_payload.py` 到各事件，跑真实交互会话（CLI + VS Code）。验证完临时 hook 已摘除。

---

## 结论一览

| 待验证假设 | 结论 |
|---|---|
| `SubagentStart.session_id` 是主会话还是子代理的？ | **主会话的**。设计中 `agents\<session_id>\<agent_id>` 的归属方式正确，无需修改 |
| VS Code 扩展会触发 hooks 吗？ | 未单独确证，但采样中出现多个不同 cwd 的会话，且扩展与 CLI 共用同一 `claude.exe` 引擎与同一份 settings.json |
| 后台 Bash 的 payload 形态？ | **发现了更好的东西 —— 见下** |

---

## 关键发现 1：`Stop` payload 直接给出后台任务列表

`Stop` 与 `SubagentStop` 的 payload 含 `background_tasks` 字段：

```json
"background_tasks": [
  {"id": "bebxmpum0", "type": "shell", "status": "running",
   "description": "起一个 5 分钟后台任务用于验证", "command": "python -c \"import time; time.sleep(300)\""}
],
"session_crons": []
```

- **每会话独立**：实测同一时刻，本会话为 `[{running}]`，另一会话为 `[]`
- 任务结束后的下一个 `Stop` 中该项消失
- 缺 `status` 字段的情况未观察到，代码按「运行中」保守处理

**影响**：整套「扫进程树 + 比对创建时间」的推断方案作废。删除 `probe.py`、`winproc` 的 `created_at`/`find_ancestor_pid`、槽位的 `bg_since`/`claude_pid`，以及唯一的中频 hook `PostToolUse(Bash)`。判定从推断变为事实。

---

## 关键发现 2：hook 读 stdin 必须自行按 UTF-8 解码

`sys.stdin.read()` 在 Windows 上用 locale 编码（cp936）解 UTF-8 的 payload，遇到解不了的字节产生 surrogate 字符，写文件时抛 `UnicodeEncodeError`。顶层 `try/except` 把它静默吞掉。

实测：5 个 payload 落盘，**4 个 0 字节**，唯一成功的 `SubagentStart` 恰好是纯 ASCII。

| payload 特征 | 结果 |
|---|---|
| `Stop`（含中文 `last_assistant_message`） | 崩 |
| `UserPromptSubmit`（含中文输入） | 崩 |
| `PostToolUse`（含中文 `description`） | 崩 |
| `SessionStart` / `SubagentStart` / `Notification`（纯 ASCII） | 正常 |

**后果**：中文对话下红绿灯完全失灵，且不报任何错——只有纯 ASCII 事件能落盘，灯只会亮不会灭。

**修复**：`sys.stdin.buffer.read().decode("utf-8", errors="replace")`。已加 3 项回归测试，用 UTF-8 字节流喂 stdin 复现真实场景。

---

## 关键发现 3：授权通过后没有任何状态事件

`Notification(permission_prompt)` 把会话置为 waiting，但**批准之后 Claude Code 不再发任何状态事件** —— 下一个只有本轮结束的 `Stop`。槽位会一直停在 waiting，红+橙闪到你提交下一条消息为止。

补这个缺口的正路是挂 `PostToolUse`，但那是每次工具调用都要冷启动一个 Python 进程的中频 hook（设计上刻意否决过）。改从面板侧读会话 transcript 判活，零新增 hook。

取证（扫全部 19 万行 transcript）：

| 待验证 | 结论 |
|---|---|
| 等待授权期间 transcript 会不会被写入？ | **会，12.6%**。见下，这一条一开始判错了 |
| 权限提示本身会写 `system` 行吗？ | **不会**。紧跟 `tool_use` 的 `system` 行全库仅 4 条，均为 `model_refusal_fallback` / `informational` |
| 子 Agent 会写主会话 transcript 吗？ | **不会**。19 万行中 `isSidechain` 行为 0，子 Agent 走独立文件 |

### 一个自己踩的统计陷阱

最初的取证是「统计 `assistant(tool_use) → user(tool_result)` 的**相邻**长间隔」，得到 2333 处、最长 8 小时、中间零行，据此认定「等待期间不写入」。

这是幸存者偏差 —— **中间夹了东西的窗口，本来就不满足「相邻」，全被统计漏掉了**。改成按 tool_use 起、tool_result 止逐窗口扫描后：2439 个等待窗口里有 308 个（12.6%）夹着其他行。

| 窗口内出现的行 | 次数 | 什么时候产生 |
|---|---|---|
| `queue-operation` | 274 | 你在等授权时先把下一句话打进去了 |
| `last-prompt` / `ai-title` / `mode` | 702 | 会话元数据，无 `timestamp` |
| `permission-mode` | 96 | 切权限模式 |
| `attachment` / `file-history-delta` | 8 | 旁路记录，带 `timestamp` |

所以判据不能是文件 mtime，得是**最后一条 `type` 为 `user` / `assistant` 的行的时间戳**。只有这两类带 `timestamp` 且代表会话真的推进；元数据行连 `timestamp` 都没有。

真实数据上的反证：一个 idle 会话的 mtime 比槽位新 3360 秒，但最后一条对话行比槽位早 186 秒 —— 按 mtime 判会点亮成红灯，按对话行判才是对的。

## 关键发现 4：Windows 上 `os.replace` 会被读句柄挡掉，静默丢更新

面板每 400ms 读一遍全部槽位，hook 恰好在那几十微秒里落盘，`os.replace` 就抛 `PermissionError`（WinError 5）—— 而 hook 的顶层 `except` 把它吞掉，**那一次状态更新永久丢失**，灯停在旧状态不动。

现场证据：`sessions` 目录里留下过三个内容完整的 `.tmp`（8-04 / 8-11 / 8-14 各一个）。压测复现：读线程死循环时 400 次写入丢 157 次；加退避重试后同场景丢 10 次，按真实的 400ms 刷新节奏则 0/300。

POSIX 上 `rename` 不受读句柄影响，这是 Windows 特有语义 —— 原子写在这里**必须配退避重试**才算数。

---

## 排查过程中的两个假信号

记录下来，避免以后重蹈覆辙：

1. **`claude -p` 非交互模式不发后置 hook**。我最初用 `claude -p` 做实验，观察到 `Stop`/`PostToolUse`/`SubagentStop` 从不触发，据此得出「后置事件不可靠」的错误结论。交互式会话中这些事件一直正常。**测 hook 必须用交互式会话。**

2. **matcher 语义正常**。一度怀疑 `matcher: "Bash"` 不匹配，实测 `Bash` / `^Bash$` / `Bash.*` / `.*` / `^Bash` / `Write|Edit|Bash` 六种写法**全部命中**。当时的「不触发」实为上述编码 bug 所致。

---

## 其余确认

- `SubagentStart` 带 `agent_id`、`agent_type`（实测 `Explore`）
- `Notification` 的 `notification_type: "permission_prompt"` 工作正常，`message` 为 `"Claude needs your permission"`
- `Stop` 带 `stop_hook_active`、`permission_mode`、`effort`
- 直接编辑 settings.json 的 hooks 会被 file watcher 自动拾取，**不需要**在 `/hooks` 里确认；但已在运行的会话可能要等下一轮才生效
- `/hooks` 是只读的分层浏览器，需选中事件回车才能看到 handler 详情

---

# 2.1.335 复测（2026-12-03）

**环境**：Windows 11 / Claude Code 2.1.335 / Python 3.13。
**方式**：临时挂 `scripts/dump_payload.py` 到 12 个事件，在**交互式**会话里触发能自助触发的场景；`claude -p` 单独在临时目录跑一次。按 Esc、点拒绝、回答提问这三类需要人手操作的场景无法自助触发，改用读 `claude.exe` 内嵌 JS 的静态证据，结论中明确标注。验证完临时 hook 已摘除。

## 实测结论

| # | 场景 | 结论 | 依据 |
|---|---|---|---|
| S1 | 忙碌时按 Esc | **未实测**。代码里存在 `Interrupt` 事件，`user-cancel` 映射为 `{source:"user", reason:"stop", via:"terminal"}`，受开关 `tengu_jolly_tulip`（默认开）控制 | 静态 |
| S2 | 拒绝授权 | **未实测**。代码中 `permission-stop` 映射为 `Interrupt{source:"system", reason:"permission_denied"}`。另外实测到：auto 模式下分类器拒绝会发 `PermissionDenied`（带 `tool_name`/`reason`），但这一轮**不中断**，Claude 继续干活 | 静态 + 实测 |
| S3 | `AskUserQuestion` | **未实测**。代码中各类对话框都登记在同一张表里，权限类对话框的通知是 `{text:"Claude needs your permission"}`，没写类型时默认 `permission_prompt` —— 提问框大概率走这条路径 | 静态 |
| S4 | Monitor | `background_tasks` 中 `type:"monitor"`、`status:"running"`，**带 `command`**，没有 persistent 标记（Monitor 最长 1 小时就会到期） | 实测 |
| S5 | 后台 Agent | 以 `type:"subagent"` + `agent_type` 出现在 `background_tasks` 里，**没有 `command`**。**它自己的 `SubagentStop` 里仍然把自己列为 running** —— 用这份列表计数会把正在结束的那个 agent 也算进去 | 实测 |
| S6 | 后台 Bash | `type` 现在是 **`"shell"`**（不再是内部名 `local_bash`），带 `id/status/description/command`，格式与 2.1.220 一致 | 实测 |
| S7 | `claude -p` | hook 进程环境变量 `CLAUDE_CODE_ENTRYPOINT=sdk-cli`、`CLAUDE_CODE_SESSION_ATTENDED=0`。**2.1.335 的 `-p` 会发 `Stop` 和 `SessionEnd`**（8 月时不发）；11 月残留的 busy 槽位是旧版本或被强杀留下的 | 实测 |
| S8 | `TaskCreate` todo | 未实测。payload 构造代码带 `task_subject/task_description/teammate_name/team_name`，确认是 todo 列表事件 | 静态 |
| S9 | `CLAUDE_PID` | hook 进程能读到，值就是该会话的 `claude.exe`（实测 pid 的子进程有 MCP server 和 bash）。hook 的直接父进程是每次新建的 shell，所以不能拿 `ppid` 当会话进程。VS Code 扩展会话未实测 | 实测 |

`background_tasks` 里 `type` 的全集（静态，来自序列化函数）：`shell`、`monitor`、`subagent`，以及 `local_workflow`、`remote_agent`、`mcp_task`、`in_process_teammate`、`dream`、`monitor_ws`、`auto_mode_scan`（后几种映射后的名字未实测）。`post_turn_memory` 会被排除。

Notification 的 `notification_type` 全集（静态）：`permission_prompt`、`idle_prompt`、`auth_success`、`elicitation_dialog`、`agent_needs_input`、`agent_completed`、`elicitation_url_dialog`、`worker_permission_prompt`、`push_notification`、`computer_use_enter/exit`、`quota_auto_resume_*`、`model_refusal_fallback`、`auth_storage_failure`、`plugin_notification`。权限提示通知在弹框 **6 秒后**才发，6 秒内处理掉就不发。

## 对代码的影响（T2–T6 的决策）

- **`Interrupt` → idle**：照计划挂上。因为没实测，**同时加 transcript 兜底**：busy 槽位如果 transcript 最后一条对话行是 `[Request interrupted by user…]`，并且时间晚于槽位更新时间，就显示为 idle（与授权后解除等待的判定对称）。真实数据中 Shanhai_Godot 槽位就是这种情况
- **跳过 `sdk-cli`**：照做。虽然新版 `-p` 会发 `SessionEnd`，但没必要让脚本调用的一次性会话在面板上闪一下红灯
- **后台任务按 `type` 分类**：`dream`、`auto_mode_scan` 不计入；`shell`/`monitor` 按命令区分常驻服务和普通后台；其余计为普通后台。**计数时排除 `id == agent_id` 的那一项**（S5 的自我计数问题）
- **Monitor 没有 persistent 标记**：一律算后台（它最长 1 小时就到期，不会像 dev server 那样常亮）
- **`worker_permission_prompt`、`agent_needs_input` 计为 waiting**；`AskUserQuestion` 由现有的 `permission_prompt` 覆盖（静态证据）
- **去掉 agent 标记机制**：后台 Agent 已经出现在 `background_tasks` 里；前台子 Agent 运行期间主会话本来就是 busy。`SubagentStart` 不再挂，`SubagentStop` 只用来更新计数
- **`claude_pid` 取自 `CLAUDE_PID`**，不需要沿父进程链往上找
