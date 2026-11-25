"""Render the per-task Claude Code settings file that every legionnaire is launched with (`--settings`).

The base rules live in guardrails/legion-settings.base.json. Per task we add:
- deny rules for the spec's protected paths and the loop's own control files, as absolute paths,
- allow rules for the spec's check commands,
- PreToolUse hooks (command checks, tool-call cap) with absolute paths,
- a status-line command that records the plan's usage-limit windows for the driver,
- Praetorium's environment (agent identity, and the vault path for the vault loop) plus `prae` allow rules,
- the OS sandbox on Linux, with no way for the agent to switch it off for a command.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

from wire_legion.paths import guardrails_dir
from wire_legion.platforms import host_platform
from wire_legion.spec import TaskSpec

CONTROL_DIR = ".legion"  # inside the worktree; excluded from git
READ_ONLY_CONTROL_FILES = ("spec.json", "prompt.md", "ratelimits.json")
# Allowed commands that need more than the worktree (hcom's database in ~/.hcom, gh's config and the network,
# git push's network and credentials) run outside the sandbox by configuration. Taken from the allow rules,
# so the two stay in step; Claude Code still checks them against the permission rules.
UNSANDBOXED_PREFIXES = ("hcom ", "gh ", "git push ")
# The vault loop reads and writes the knowledge vault through Praetorium's CLI (`prae`), which checks the vault's
# schema and logs who changed what. Phase 1 runs it in direct mode on the vault loop's own worktree.
PRAETORIUM_LOOPS = ("vault",)
PRAETORIUM_COMMANDS = ("prae search ", "prae read ", "prae append ", "prae supersede ")


def praetorium_env(spec: TaskSpec, worktree: Path) -> dict[str, str]:
    """Identity for Praetorium's event log on every agent; the vault path only where the loop may use the vault."""
    env = {
        "PRAETORIUM_AGENT": spec.loop,  # the role, until named agent profiles exist
        "PRAETORIUM_ROLE": spec.loop,
        "PRAETORIUM_SESSION": f"{spec.project}#{spec.issue or 'x'}",
    }
    if spec.loop in PRAETORIUM_LOOPS:
        env["PRAETORIUM_VAULT"] = str(worktree)
    return env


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
    extra_write: list[Path] | None = None,
    platform: str | None = None,
) -> dict:
    base = json.loads((guardrails_dir() / "legion-settings.base.json").read_text(encoding="utf-8"))
    perms = base["permissions"]
    wt = abs_rule_path(worktree)
    platform = platform or host_platform()

    if platform == "windows":
        # Claude Code on Windows also has a PowerShell tool. The deny rules and the command hook are written for
        # the Bash tool (Git Bash), so the PowerShell tool is off and every command goes through Bash and its hook.
        # PowerShell scripts still run as `powershell -File …` from Bash, where the hook sees them.
        perms["deny"].append("PowerShell")

    for pattern in spec.protected_paths:
        perms["deny"].append(f"Edit({wt}/{pattern.lstrip('/')})")
    for name in READ_ONLY_CONTROL_FILES:
        perms["deny"].append(f"Edit({wt}/{CONTROL_DIR}/{name})")
    perms["deny"].append(f"Edit({abs_rule_path(settings_path)})")
    perms["deny"].append(f"Edit({abs_rule_path(guardrails_dir())}/**)")

    for check in spec.checks:
        perms["allow"].append(f"Bash({check}*)")

    base["env"] = {**base.get("env", {}), **praetorium_env(spec, worktree)}
    if spec.loop in PRAETORIUM_LOOPS:
        perms["allow"] += [f"Bash({command}*)" for command in PRAETORIUM_COMMANDS]

    py = python or sys.executable
    hooks = guardrails_dir() / "hooks"
    base["hooks"] = {
        "PreToolUse": [
            {
                "matcher": "Bash|PowerShell",  # PowerShell is denied on Windows; checked too in case it's allowed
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
        linux_sandbox = platform == "linux"
    if linux_sandbox:
        base["sandbox"] = {
            "enabled": True,
            "failIfUnavailable": True,
            # Without this an agent can re-run any allowed command with `dangerouslyDisableSandbox`.
            "allowUnsandboxedCommands": False,
            "excludedCommands": unsandboxed_commands(perms["allow"]),
        }
        if extra_write:  # e.g. the main repo's .git, where a linked worktree's commits go
            base["sandbox"]["filesystem"] = {"allowWrite": [str(p) for p in extra_write]}
    return base


def unsandboxed_commands(allow_rules: list[str]) -> list[str]:
    patterns = []
    for rule in allow_rules:
        if rule.startswith("Bash(") and rule.endswith(")") and rule[5:].startswith(UNSANDBOXED_PREFIXES):
            patterns.append(rule[5:-1])
    return patterns


def write_settings(spec: TaskSpec, worktree: Path, settings_path: Path, **kwargs) -> Path:
    settings = render_settings(spec, worktree, settings_path, **kwargs)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    return settings_path
