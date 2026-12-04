"""`legion` command line."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from wire_legion import __version__
from wire_legion.backends.hcom import claude_version_warning
from wire_legion.guardrails import launch_problem
from wire_legion.paths import config_dir, data_dir, guardrails_dir
from wire_legion.platforms import default_terminal, host_platform, wrong_host
from wire_legion.spec import SpecError, TaskSpec

TOOLS = {
    "claude": ["claude", "--version"],
    "hcom": ["hcom", "--version"],
    "herdr": ["herdr", "--version"],
    "git": ["git", "--version"],
    "gh": ["gh", "--version"],
}
# On a Windows worker: zellij instead of herdr, and Git Bash, which Claude Code's Bash tool runs commands in.
WINDOWS_TOOLS = {
    "claude": ["claude", "--version"],
    "hcom": ["hcom", "--version"],
    "zellij": ["zellij", "--version"],
    "git": ["git", "--version"],
    "gh": ["gh", "--version"],
}


def git_bash(environ=os.environ, which=shutil.which) -> Path | None:
    """Git for Windows' bash.exe, which Claude Code's Bash tool runs commands in. Not `bash` on PATH: on Windows
    that is usually System32\\bash.exe, the WSL launcher."""
    configured = environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if configured:
        return Path(configured) if Path(configured).exists() else None
    git = which("git")
    if not git:
        return None
    for root in Path(git).resolve().parents[:3]:  # …\Git\cmd\git.exe or …\Git\bin\git.exe
        candidate = root / "bin" / "bash.exe"
        if candidate.exists():
            return candidate
    return None


def host_tools(platform: str | None = None) -> dict[str, list[str]]:
    return WINDOWS_TOOLS if (platform or host_platform()) == "windows" else TOOLS
PLANNED = {
    "bootstrap": "Phase 2: install and check herdr, hcom, Claude Code, git and gh on a new host",
    "dashboard": "Phase 3: static analytics report from runs/ and GitHub",
    "metrics": "Phase 3: run records into metrics.sqlite for the Grafana self-improvement dashboards",
}


def load_caps(cfg: Path) -> dict:
    caps = tomllib.loads((guardrails_dir() / "caps.toml").read_text(encoding="utf-8"))
    override = cfg / "caps.toml"
    if override.exists():
        for section, values in tomllib.loads(override.read_text(encoding="utf-8")).items():
            caps.setdefault(section, {}).update(values)
    return caps


BILLING_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
               "CLAUDE_CODE_USE_FOUNDRY")


def billing_problems(auth: dict, environ, user_settings: dict) -> list[str]:
    """Anything that would make Claude Code use billed usage instead of the claude.ai plan."""
    problems = []
    if auth.get("authMethod") != "claude.ai":
        problems.append(f"Claude Code is not signed in with a claude.ai plan (auth: {auth.get('authMethod', 'none')}); "
                        "run `claude` and log in with your subscription")
    for name in BILLING_ENV:
        if environ.get(name):
            problems.append(f"{name} is set: Claude Code would use it instead of your plan, and usage would be billed")
    if user_settings.get("apiKeyHelper"):
        problems.append("apiKeyHelper is set in ~/.claude/settings.json: Claude Code would use an API key, "
                        "and usage would be billed")
    return problems


def _user_claude_settings() -> dict:
    path = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def terminal_problem(hcom_terminals: str, want: str) -> str | None:
    """From `hcom config terminal`: why hcom can't launch agents into `want` on this host, if it can't."""
    line = next((ln.strip() for ln in hcom_terminals.splitlines() if ln.strip().split(" ")[0] == want), None)
    if line is None:
        return f"hcom has no {want!r} terminal preset"
    if "unavailable" in line:
        return f"hcom's {want} preset is unavailable on this platform"
    return None


def praetorium_status(which=shutil.which, runner=subprocess.run) -> str:
    """Agents read the knowledge vault, and the vault loop writes it, through Praetorium's `prae`. A host without
    it can still run code loops, so a missing `prae` is a warning, not a failed check."""
    if not which("prae"):
        return ("WARNING  praetorium (`prae`) not installed: agents on this host can't read the vault, and the vault "
                "loop can't run here. See docs/host-setup.md, step 9")
    out = runner(["prae", "--version"], capture_output=True, text=True)
    version = (out.stdout or out.stderr).strip() or "?"
    return f"ok       praetorium: {version}"


def vault_status(environ=os.environ) -> list[str]:
    """How agents launched here will reach the vault: the engine they talk to, and the vault path the guardrail
    fences. Warnings, not failed checks: a host that runs only code loops needs neither."""
    lines = []
    url, token, vault = (environ.get(name, "") for name in ("PRAETORIUM_URL", "PRAETORIUM_TOKEN", "PRAETORIUM_VAULT"))
    if url and token:
        lines.append(f"ok       praetorium engine: {url} (token set)")
    elif url:
        lines.append("WARNING  PRAETORIUM_URL is set but PRAETORIUM_TOKEN isn't: `prae` can't reach the engine")
    else:
        lines.append("WARNING  PRAETORIUM_URL not set: agents here can't use the engine, and the vault loop won't start")
    if vault:
        lines.append(f"ok       vault guardrail: agents reach {vault} only through Praetorium")
    else:
        # Normal everywhere but the hub's Windows, the one place that holds the vault (decided 2026-12-03).
        lines.append("note     no PRAETORIUM_VAULT: no vault folder on this host to fence; agents reach the vault "
                     "through the engine (the vault's MCP server is still denied)")
    return lines


def cmd_doctor(args: argparse.Namespace) -> int:
    ok = True
    print(f"wire-legion {__version__}  (data: {data_dir()})")
    platform = host_platform()
    print(f"python {sys.version.split()[0]}  platform {sys.platform} ({platform} worker)")
    for name, cmd in host_tools(platform).items():
        if not shutil.which(cmd[0]):
            print(f"  MISSING  {name}")
            ok = False
            continue
        out = subprocess.run(cmd, capture_output=True, text=True)
        print(f"  ok       {name}: {(out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else '?'}")
    if platform == "windows":
        bash = git_bash()
        if bash:
            print(f"  ok       git bash: {bash}")
        else:
            print("  MISSING  git bash (Git for Windows; or set CLAUDE_CODE_GIT_BASH_PATH): Claude Code's Bash tool "
                  "needs it, and the legion's hooks only check Bash commands")
            ok = False
    if shutil.which("claude"):
        version = subprocess.run(TOOLS["claude"], capture_output=True, text=True).stdout
        warning = claude_version_warning(version)
        if warning:
            print(f"  WARNING  {warning}")
        status = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True).stdout
        try:
            auth = json.loads(status)
        except ValueError:
            auth = {}
        print(f"  claude sign-in: {auth.get('authMethod', '?')}, plan {auth.get('subscriptionType', '?')}")
        for problem in billing_problems(auth, os.environ, _user_claude_settings()):
            print(f"  WARNING  {problem}")
            ok = False
        print("  note: keep usage credits (extra usage) off in your claude.ai settings; the legion waits for limit resets")
    if shutil.which("hcom"):
        out = subprocess.run(["hcom", "config", "terminal"], capture_output=True, text=True).stdout
        problem = terminal_problem(out, default_terminal(platform))
        current = out.strip().splitlines()[0] if out.strip() else "?"
        print(f"  hcom {current} (loops launch with --terminal {default_terminal(platform)})")
        if problem:
            print(f"  WARNING  {problem}")
            ok = False
    print(f"  {praetorium_status(shutil.which)}")
    for line in vault_status():
        print(f"  {line}")
    if platform == "windows":
        print("  note: no OS sandbox on native Windows. Agents here rely on the separate `legion` account, the permission "
              "rules and the hooks (docs/windows-worker.md)")
    elif platform != "linux":
        print("  note: the Claude Code OS sandbox only runs on Linux/WSL2; this host relies on permission rules alone")
    cfg = config_dir(args.config)
    print(f"config: {cfg} ({'found' if cfg.is_dir() else 'not found; run `legion init-config`'})")
    return 0 if ok else 1


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        spec = TaskSpec.load(args.spec)
    except SpecError as exc:
        print(f"invalid: {exc}")
        return 1
    print(f"ok: {spec.loop} loop for {spec.project} #{spec.issue}, max {spec.max_iterations} iterations")
    return 0


def backend_options(backend: str, terminal: str | None) -> dict:
    """hcom launches agents into this host's terminal: herdr on Linux, zellij on Windows (no herdr build)."""
    return {"terminal": terminal or default_terminal()} if backend == "hcom" else {}


def cmd_spawn(args: argparse.Namespace) -> int:
    from wire_legion.backends import get_backend
    from wire_legion.breaker import BreakerConfig
    from wire_legion.loop import LoopDriver

    cfg = config_dir(args.config)
    caps = load_caps(cfg)
    task_dir = Path(args.task_dir).resolve()
    try:
        spec = TaskSpec.load(task_dir / "spec.json")
    except (SpecError, OSError) as exc:
        print(f"cannot start: {exc}")
        return 1
    reason = wrong_host(spec.platform)
    if reason:
        print(f"cannot start: {reason}")
        return 1
    worktree = Path(args.worktree).resolve()
    if not (worktree / ".git").exists():
        print(f"cannot start: {worktree} is not a git worktree")
        return 1
    reason = launch_problem(spec, worktree)
    if reason:
        print(f"cannot start: {reason}")
        return 1
    if (cfg / "PAUSE").exists():
        print("the legion is paused (`legion resume` to continue)")
        return 3
    breaker = caps.get("breaker", {})
    limits = caps.get("limits", {})
    driver = LoopDriver(
        spec=spec,
        task_dir=task_dir,
        worktree=worktree,
        backend=get_backend(args.backend, **backend_options(args.backend, args.terminal)),
        breaker_config=BreakerConfig(
            no_progress_threshold=breaker.get("no_progress_threshold", 3),
            same_error_threshold=breaker.get("same_error_threshold", 5),
            token_budget=spec.token_budget,
        ),
        is_paused=lambda: (cfg / "PAUSE").exists(),
        usage_limit_wait_s=limits.get("usage_limit_wait_min", 60) * 60,
        usage_reset_margin_s=limits.get("usage_reset_margin_min", 2) * 60,
        five_hour_start_limit=float(limits.get("five_hour_start_limit_percent", 95)),
        max_usage_waits=limits.get("max_usage_waits", 6),
        tool_cap=limits.get("tool_calls_per_iteration", 150),
    )
    report = driver.run()
    print(json.dumps({"outcome": report.outcome.value, "reason": report.reason,
                      "iterations": report.iterations, "tokens": report.tokens}, indent=2))
    return 0 if report.outcome.value == "done" else 2


def cmd_pause(args: argparse.Namespace) -> int:
    cfg = config_dir(args.config)
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "PAUSE").write_text("paused\n", encoding="utf-8")
    print("paused: running loops stop at their next iteration boundary")
    # Phase 2: --now (interrupt + WIP checkpoint push) and the GitHub legion:pause-all label + host lease.
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    flag = config_dir(args.config) / "PAUSE"
    flag.unlink(missing_ok=True)
    print("resumed")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from wire_legion import statusview

    cfg = config_dir(args.config)
    if args.watch is not None and not args.json:
        statusview.watch(cfg, max(args.watch, 1.0), show_all=args.all)
    else:
        statusview.show(cfg, as_json=args.json, show_all=args.all)
    return 0


def cmd_init_config(args: argparse.Namespace) -> int:
    target = Path(args.path).expanduser().resolve()
    if target.exists() and any(target.iterdir()):
        print(f"{target} exists and is not empty; not touching it")
        return 1
    shutil.copytree(data_dir() / "examples" / "wire-legion-config", target, dirs_exist_ok=True)
    for sub in ("tasks", "runs", "reports"):
        (target / sub).mkdir(exist_ok=True)
    print(f"created {target}; set LEGION_CONFIG={target} or pass --config")
    return 0


def cmd_onboard(args: argparse.Namespace) -> int:
    from wire_legion import onboard

    cfg = config_dir(args.config)
    if not cfg.is_dir():
        print(f"config not found at {cfg}; run `legion init-config` or pass --config")
        return 1
    gh = onboard.Gh()
    try:
        plan = onboard.build_plan(gh, cfg, args.repo, checks_override=args.check, base_override=args.base,
                                  platform_override=args.platform)
        print(onboard.render_plan(plan, args.repo, applying=args.apply))
        if not args.apply:
            return 2 if plan.blocked else 0
        if plan.blocked:
            return 2
        print("Applying:")
        for line in onboard.apply_plan(plan):
            print(f"  done  {line}")
    except onboard.OnboardError as exc:
        print(f"onboard failed: {exc}")
        return 1
    return 0


def cmd_planned(args: argparse.Namespace) -> int:
    print(f"`legion {args.command}` is not built yet ({PLANNED[args.command]}).")
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="legion", description="Wire Legion: a fleet of Claude Code loop agents.")
    parser.add_argument("--version", action="version", version=f"wire-legion {__version__}")
    parser.add_argument("--config", help="path to your wire-legion-config checkout (default: $LEGION_CONFIG)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check the tools and config on this host").set_defaults(func=cmd_doctor)

    p = sub.add_parser("validate", help="check a spec.json")
    p.add_argument("spec")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("spawn", help="run one loop for a task folder containing spec.json")
    p.add_argument("task_dir")
    p.add_argument("--worktree", required=True, help="git worktree the agent works in")
    p.add_argument("--backend", default="hcom", choices=["hcom", "herdr"])
    p.add_argument("--terminal", help="hcom terminal preset (default: herdr on Linux, zellij on Windows)")
    p.set_defaults(func=cmd_spawn)

    p = sub.add_parser("pause", help="stop loops at their next iteration boundary")
    p.set_defaults(func=cmd_pause)
    p = sub.add_parser("resume", help="clear the pause flag")
    p.set_defaults(func=cmd_resume)
    p = sub.add_parser("status", help="what the legion is doing now: running loops, recent outcomes, plan usage")
    p.add_argument("--watch", nargs="?", type=float, const=10.0, metavar="SECONDS",
                   help="redraw every SECONDS (default 10) until Ctrl+C")
    p.add_argument("--json", action="store_true", help="print the snapshot as JSON")
    p.add_argument("--all", action="store_true", help="list every finished and not-yet-run task")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("init-config", help="create a private wire-legion-config folder from the example")
    p.add_argument("path")
    p.set_defaults(func=cmd_init_config)

    p = sub.add_parser("onboard", help="set up a GitHub repo for the legion: labels, guard workflow, board")
    p.add_argument("repo", help="owner/name")
    p.add_argument("--check", action="append", metavar="COMMAND",
                   help="a check command for a new project's entry (repeatable); replaces the detected ones")
    p.add_argument("--base", metavar="BRANCH",
                   help="a new project's base branch, where legion PRs go (default: develop, dev or development "
                        "if the repo has one, else its default branch)")
    p.add_argument("--platform", choices=["linux", "windows", "macos"],
                   help="a new project's platform: the OS its code builds, tests and runs on (default: linux)")
    p.add_argument("--apply", action="store_true", help="make the changes (without it, only show the plan)")
    p.set_defaults(func=cmd_onboard)

    for name, text in PLANNED.items():
        sub.add_parser(name, help=f"(planned) {text}").set_defaults(func=cmd_planned)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
