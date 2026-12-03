"""临时抓样 hook：把 payload 和关键环境变量追加到 ~/.claude/tasklight/dump/<事件>.jsonl。

只用于 T1 复测，验证完从 settings.json 摘掉。任何异常都吞掉并以 0 退出。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ENV_KEYS = ("CLAUDE_PID", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ATTENDED")


def main() -> None:
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    payload = json.loads(raw)
    record = {
        "at": time.time(),
        "ppid": os.getppid(),
        "env": {key: os.environ.get(key) for key in ENV_KEYS},
        "payload": payload,
    }
    out = Path.home() / ".claude" / "tasklight" / "dump"
    out.mkdir(parents=True, exist_ok=True)
    name = str(payload.get("hook_event_name") or "unknown")
    with (out / f"{name}.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
