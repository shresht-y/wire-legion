"""PreToolUse hook (all tools): caps tool calls per loop iteration.

Interactive Claude Code has no --max-turns, so this is the brake inside one iteration.
The count lives in <worktree>/.legion/toolcount; the loop driver deletes it before each iteration.
Past the cap, only writes to .legion/status.json and .legion/progress.md are still allowed,
so the agent can hand off cleanly.

Usage: tool_cap.py <cap>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HANDOFF_FILES = ("status.json", "progress.md")


def main() -> None:
    cap = int(sys.argv[1]) if len(sys.argv) > 1 else 150
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    control = Path(payload.get("cwd", ".")) / ".legion"
    if not control.is_dir():
        return
    counter = control / "toolcount"
    try:
        count = int(counter.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        count = 0
    count += 1
    counter.write_text(str(count), encoding="utf-8")
    if count <= cap:
        return
    target = str(payload.get("tool_input", {}).get("file_path", "")).replace("\\", "/")
    if any(target.endswith(f".legion/{name}") for name in HANDOFF_FILES):
        return
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"Wire Legion guardrail: tool-call cap ({cap}) reached for this iteration. "
                "Update .legion/progress.md with what is left, write .legion/status.json, and end your turn."
            ),
        }
    }))


if __name__ == "__main__":
    main()
