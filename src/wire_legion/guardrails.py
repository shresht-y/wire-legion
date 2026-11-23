"""Render the per-task Claude Code settings file that every legionnaire is launched with (`--settings`).

The base rules live in guardrails/legion-settings.base.json. Per task we add:
- deny rules for the spec's protected paths and the loop's own control files, as absolute paths,
- allow rules for the spec's check commands,
- PreToolUse hooks (command checks, tool-call cap) with absolute paths,
- a status-line command that records the plan's usage-limit windows for the driver,
- the OS sandbox on Linux.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

from wire_legion.paths import guardrails_dir
from wire_legion.spec import TaskSpec

CONTROL_DIR = ".legion"  # inside the worktree; excluded from git
READ_ONLY_CONTROL_FILES = ("spec.json", "prompt.md", "ratelimits.json")


def abs_rule_path(path: Path | str) -> str:
    """Claude Code permission rules write absolute paths with a leading `//` (`//c/...` on Windows)."""
    text = str(path)
    win = PureWindowsPath(text)
    if win.drive:
        rest = "/".join(win.parts[1:])
        return f"//{win.drive[0].lower()}/{rest}"
    return "/" + str(PurePosixPath(text.replace("\\", "/")))


def render_settings(
    spec: TaskSpec,
    worktree: Path,
    settings_path: Path,
    *,
    linux_sandbox: bool | None = None,
    python: str | None = None,
    tool_cap: int = 150,
) -> dict:
    base = json.loads((guardrails_dir() / "legion-settings.base.json").read_text(encoding="utf-8"))
    perms = base["permissions"]
    wt = abs_rule_path(worktree)

    for pattern in spec.protected_paths:
        perms["deny"].append(f"Edit({wt}/{pattern.lstrip('/')})")
    for name in READ_ONLY_CONTROL_FILES:
        perms["deny"].append(f"Edit({wt}/{CONTROL_DIR}/{name})")
    perms["deny"].append(f"Edit({abs_rule_path(settings_path)})")
    perms["deny"].append(f"Edit({abs_rule_path(guardrails_dir())}/**)")

    for check in spec.checks:
        perms["allow"].append(f"Bash({check}*)")

    py = python or sys.executable
    hooks = guardrails_dir() / "hooks"
    base["hooks"] = {
        "PreToolUse": [
            {
                "matcher": "Bash",
                "hooks": [{"type": "command", "command": f'"{py}" "{hooks / "check_command.py"}"'}],
            },
            {
                "matcher": "*",
                "hooks": [{"type": "command", "command": f'"{py}" "{hooks / "tool_cap.py"}" {tool_cap}'}],
            },
        ]
    }
    # Claude Code hands the status line the plan's 5-hour and weekly usage windows (used %, reset time).
    base["statusLine"] = {"type": "command", "command": f'"{py}" "{hooks / "rate_limits.py"}"'}

    if linux_sandbox is None:
        linux_sandbox = sys.platform.startswith("linux")
    if linux_sandbox:
        base["sandbox"] = {"enabled": True, "failIfUnavailable": True}
    return base


def write_settings(spec: TaskSpec, worktree: Path, settings_path: Path, **kwargs) -> Path:
    settings = render_settings(spec, worktree, settings_path, **kwargs)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    return settings_path
