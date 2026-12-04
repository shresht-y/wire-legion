"""Render the per-task Claude Code settings file that every legionnaire is launched with (`--settings`).

The base rules live in guardrails/legion-settings.base.json. Next to the settings goes the task's MCP config
(`mcp.json`), passed with `--strict-mcp-config` (`claude_launch_args`). Per task we add:
- deny rules for the spec's protected paths and the loop's own control files, as absolute paths,
- allow rules for the spec's check commands,
- PreToolUse hooks (command checks, vault access, tool-call cap) with absolute paths,
- a status-line command that records the plan's usage-limit windows for the driver,
- Praetorium's environment (agent identity, and the engine's address and token from this host), its MCP tools and
  `prae` allow rules, and the vault guardrail: the vault is reached only through Praetorium,
- the OS sandbox on Linux, with no way for the agent to switch it off for a command.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath

from wire_legion.paths import guardrails_dir
from wire_legion.platforms import host_platform
from wire_legion.spec import TaskSpec

CONTROL_DIR = ".legion"  # inside the worktree; excluded from git
READ_ONLY_CONTROL_FILES = ("spec.json", "prompt.md", "ratelimits.json")
# Allowed commands that need more than the worktree (hcom's database in ~/.hcom, gh's config and the network,
# git push's network and credentials) run outside the sandbox by configuration. Taken from the allow rules,
# so the two stay in step; Claude Code still checks them against the permission rules.
# `prae` talks to Praetorium's engine (client mode), which needs the network, even on localhost.
UNSANDBOXED_PREFIXES = ("hcom ", "gh ", "git push ", "prae ")
# Every legionnaire reaches the knowledge vault only through Praetorium's CLI (`prae`), in client mode against the
# engine (`praetoriumd`): it checks each write against the vault's schema, takes leases and logs who changed what.
# Everyone may search and read; only the vault loop writes. The vault guardrail hook denies every other way in.
PRAETORIUM_READS = ("prae search ", "prae read ")
PRAETORIUM_WRITES = ("prae append ", "prae supersede ", "prae create ")
PRAETORIUM_WRITERS = ("vault",)
# Taken from the host that launches the agent. The token stays out of git: see write_settings.
PRAETORIUM_HOST_VARS = ("PRAETORIUM_URL", "PRAETORIUM_TOKEN", "PRAETORIUM_VAULT")
VAULT_MCP_SERVERS = ("vault",)  # the Obsidian vault's own MCP server, which edits files directly
# Praetorium's MCP tools, from the engine's `/mcp` (one per `prae` command). Agents write through them: a tool call
# is no shell command, so text holding backticks reaches the engine intact, while a `prae` command holding one stays
# inside the Linux sandbox, with no network (Task 2f gate, G6). Everyone reads; the vault loop also writes. Every
# other tool is denied, which hides it; one Praetorium adds later is in neither list, so it would wait for a
# permission answer no legionnaire can give, and the loop ends blocked until it is listed here.
PRAETORIUM_MCP_SERVER = "praetorium"
PRAETORIUM_MCP_READS = ("search", "read", "neighbors", "backlinks")
PRAETORIUM_MCP_WRITES = ("append", "supersede", "create")
PRAETORIUM_MCP_TOOLS = (*PRAETORIUM_MCP_READS, *PRAETORIUM_MCP_WRITES, "set-props", "draft", "write", "rename",
                        "lease", "renew", "release", "leases", "versions", "events")
MCP_CONFIG_NAME = "mcp.json"
VAULT_HOOK_MATCHER = "|".join(["Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Glob", "Grep", "LS", "Bash",
                               "PowerShell", *(f"mcp__{server}__.*" for server in VAULT_MCP_SERVERS)])


def praetorium_env(spec: TaskSpec, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Identity for Praetorium's event log, and this host's engine address and token, for every agent.

    `PRAETORIUM_VAULT` lets `prae` read the vault directly when the engine is down (it never writes that way).
    """
    environ = os.environ if environ is None else environ
    env = {
        "PRAETORIUM_AGENT": spec.loop,  # the role, until named agent profiles exist
        "PRAETORIUM_ROLE": spec.loop,
        "PRAETORIUM_SESSION": f"{spec.project}#{spec.issue or 'x'}",
    }
    env.update({name: environ[name] for name in PRAETORIUM_HOST_VARS if environ.get(name)})
    return env


def vault_paths(environ: Mapping[str, str] | None = None) -> list[Path]:
    """The knowledge vaults on this host that agents may reach only through `prae`: `PRAETORIUM_VAULT`."""
    environ = os.environ if environ is None else environ
    vault = environ.get("PRAETORIUM_VAULT", "").strip()
    return [Path(vault).expanduser()] if vault else []


def launch_problem(spec: TaskSpec, worktree: Path, environ: Mapping[str, str] | None = None) -> str | None:
    """Why this host can't launch this loop with its vault rules, or None."""
    environ = os.environ if environ is None else environ
    if environ.get("PRAETORIUM_URL") and not environ.get("PRAETORIUM_TOKEN"):
        return "PRAETORIUM_URL is set but PRAETORIUM_TOKEN isn't: `prae` can't reach the engine without it"
    if spec.loop in PRAETORIUM_WRITERS and not environ.get("PRAETORIUM_URL"):
        return (f"the {spec.loop} loop writes the vault through Praetorium's engine: set PRAETORIUM_URL and "
                "PRAETORIUM_TOKEN on this host (docs/host-setup.md)")
    wt = worktree.resolve()
    for vault in vault_paths(environ):
        v = vault.resolve()
        if wt == v or v in wt.parents or wt in v.parents:
            return (f"the worktree {worktree} overlaps the knowledge vault {vault}; agents reach the vault only "
                    "through `prae`, so give the loop a worktree outside it")
    return None


def praetorium_tools(spec: TaskSpec) -> tuple[str, ...]:
    """The Praetorium MCP tools this loop may call."""
    return PRAETORIUM_MCP_READS + (PRAETORIUM_MCP_WRITES if spec.loop in PRAETORIUM_WRITERS else ())


def render_mcp_config(environ: Mapping[str, str] | None = None) -> dict:
    """The task's MCP servers: Praetorium's engine over HTTP, when this host has one (`PRAETORIUM_URL`).

    Launched with `--strict-mcp-config`, an agent gets these servers and none of the host's own (the vault's
    file-editing server among them). The headers are `${VAR}` references that Claude Code fills from the settings'
    env, so this file holds no token.
    """
    environ = os.environ if environ is None else environ
    url = environ.get("PRAETORIUM_URL", "").strip().rstrip("/")
    servers: dict[str, dict] = {}
    if url:
        servers[PRAETORIUM_MCP_SERVER] = {
            "type": "http",
            "url": f"{url}/mcp",
            "headers": {
                "Authorization": "Bearer ${PRAETORIUM_TOKEN}",
                "X-Praetorium-Agent": "${PRAETORIUM_AGENT}",
                "X-Praetorium-Role": "${PRAETORIUM_ROLE:-}",
                "X-Praetorium-Session": "${PRAETORIUM_SESSION:-}",
            },
        }
    return {"mcpServers": servers}


def mcp_config_path(settings_path: Path) -> Path:
    return settings_path.with_name(MCP_CONFIG_NAME)


def claude_launch_args(settings_path: Path) -> list[str]:
    """Claude Code's arguments for a task: its settings, and its MCP config as the only MCP servers."""
    return ["--settings", str(settings_path), "--mcp-config", str(mcp_config_path(settings_path)),
            "--strict-mcp-config"]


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
    environ: Mapping[str, str] | None = None,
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
    # The MCP config too: a server added there would run its command, outside the sandbox, at the next launch.
    perms["deny"].append(f"Edit({abs_rule_path(mcp_config_path(settings_path))})")
    perms["deny"].append(f"Edit({abs_rule_path(guardrails_dir())}/**)")

    for check in spec.checks:
        perms["allow"].append(f"Bash({check}*)")

    base["env"] = {**base.get("env", {}), **praetorium_env(spec, environ)}
    commands = PRAETORIUM_READS + (PRAETORIUM_WRITES if spec.loop in PRAETORIUM_WRITERS else ())
    perms["allow"] += [f"Bash({command}*)" for command in commands]
    tools = praetorium_tools(spec)
    perms["allow"] += [f"mcp__{PRAETORIUM_MCP_SERVER}__{tool}" for tool in tools]
    perms["deny"] += [f"mcp__{PRAETORIUM_MCP_SERVER}__{tool}" for tool in PRAETORIUM_MCP_TOOLS if tool not in tools]
    vaults = vault_paths(environ)
    # The vault guardrail hook below is the full check; these rules stop the plain cases even if it can't run.
    perms["deny"] += [f"mcp__{server}" for server in VAULT_MCP_SERVERS]
    for vault in vaults:
        perms["deny"] += [f"Read({abs_rule_path(vault)}/**)", f"Edit({abs_rule_path(vault)}/**)"]

    py = python or sys.executable
    hooks = guardrails_dir() / "hooks"
    fenced = "".join(f' "{str(vault).rstrip(os.sep + "/")}"' for vault in vaults)
    base["hooks"] = {
        "PreToolUse": [
            {
                "matcher": "Bash|PowerShell",  # PowerShell is denied on Windows; checked too in case it's allowed
                "hooks": [{"type": "command", "command": f'"{py}" "{hooks / "check_command.py"}"'}],
            },
            {
                "matcher": VAULT_HOOK_MATCHER,
                "hooks": [{"type": "command", "command": f'"{py}" "{hooks / "vault_access.py"}"' + fenced}],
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
    """Write the settings, and the MCP config next to them. The settings hold the engine's token, so the file is
    the owner's alone (on POSIX) and stays out of the config repo's git: its folder's .gitignore lists both files,
    which are rendered for this host."""
    settings = render_settings(spec, worktree, settings_path, **kwargs)
    mcp_config = render_mcp_config(kwargs.get("environ"))
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    mcp_path = mcp_config_path(settings_path)
    ignore = settings_path.parent / ".gitignore"
    listed = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    missing = [name for name in (settings_path.name, mcp_path.name) if name not in listed]
    if missing:
        with ignore.open("a", encoding="utf-8") as f:
            f.writelines(f"{name}\n" for name in missing)
    mcp_path.write_text(json.dumps(mcp_config, indent=2), encoding="utf-8")
    fd = os.open(settings_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(settings, indent=2))
    if os.name == "posix":
        os.chmod(settings_path, 0o600)  # an existing file keeps its old mode through os.open
    return settings_path
