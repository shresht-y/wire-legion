"""statusLine command: records the Claude plan's usage-limit windows for the loop driver.

Claude Code pipes its status-line JSON to this script whenever the status line refreshes. For claude.ai
subscribers it includes `rate_limits.five_hour` and `rate_limits.seven_day`, each with `used_percentage`
(0-100) and `resets_at` (Unix epoch seconds). They are saved to <cwd>/.legion/ratelimits.json, with the time
they were seen, so the driver knows when a usage limit resets. The script prints a short status line.

Standard library only; never fails loudly (a broken status line must not disturb the agent).
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    workspace = payload.get("workspace") if isinstance(payload.get("workspace"), dict) else {}
    cwd = payload.get("cwd") or workspace.get("current_dir") or "."
    limits = payload.get("rate_limits")
    windows = {}
    if isinstance(limits, dict):
        for name in ("five_hour", "seven_day"):
            window = limits.get(name)
            if isinstance(window, dict) and isinstance(window.get("resets_at"), (int, float)):
                windows[name] = {
                    "used_percentage": window.get("used_percentage"),
                    "resets_at": window["resets_at"],
                }
    control = Path(cwd) / ".legion"
    if windows and control.is_dir():
        record = {"seen_at": time.time(), **windows}
        tmp = control / "ratelimits.json.tmp"
        try:
            tmp.write_text(json.dumps(record), encoding="utf-8")
            os.replace(tmp, control / "ratelimits.json")
        except OSError:
            pass
    parts = ["legion"]
    for name, label in (("five_hour", "5h"), ("seven_day", "7d")):
        used = windows.get(name, {}).get("used_percentage")
        if isinstance(used, (int, float)):
            parts.append(f"{label} {used:.0f}%")
    print(" · ".join(parts))


if __name__ == "__main__":
    main()
