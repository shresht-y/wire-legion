"""The vault guardrail: legionnaires reach the knowledge vault only through Praetorium's `prae`."""

import importlib.util
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from wire_legion.cli import main as legion
from wire_legion.cli import vault_status
from wire_legion.guardrails import (PRAETORIUM_MCP_READS, PRAETORIUM_MCP_TOOLS, PRAETORIUM_MCP_WRITES,
                                    VAULT_HOOK_MATCHER, abs_rule_path, claude_launch_args, launch_problem,
                                    render_mcp_config, render_settings, write_settings)
from wire_legion.paths import guardrails_dir
from wire_legion.spec import TaskSpec

HOOK = guardrails_dir() / "hooks" / "vault_access.py"
_spec = importlib.util.spec_from_file_location("vault_access", HOOK)
vault_access = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vault_access)


def make_spec(loop="build"):
    return TaskSpec.from_dict({"loop": loop, "project": "Demo", "goal": "g", "issue": 1,
                               "acceptance": [{"name": "a", "passes": False}], "checks": ["npm test"]})


@pytest.fixture
def home(tmp_path):
    """A home folder with the vault at ~/Notes/DevVault and a worktree at ~/wt."""
    (tmp_path / "Notes" / "DevVault").mkdir(parents=True)
    (tmp_path / "wt").mkdir()
    return tmp_path


def check(home, payload, vaults=None):
    fence = vault_access.Fence([home / "Notes" / "DevVault"] if vaults is None else vaults, home)
    return vault_access.problem(payload, fence)


def bash(command, cwd):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def tool(name, cwd, **tool_input):
    return {"tool_name": name, "tool_input": tool_input, "cwd": str(cwd)}


@pytest.mark.parametrize("command", [
    "cat {vault}/Home.md",
    "cat {vault_fwd}/Home.md",
    "cat {vault_back}\\Home.md",
    "cat '{vault}/Projects/A note.md'",
    "cat ~/Notes/DevVault/Home.md",
    "cat $HOME/Notes/DevVault/Home.md",
    "ls ${{HOME}}/notes/devvault",  # any letter case
    "cat ../Notes/DevVault/Home.md",  # relative to the worktree
    "cd ~/Notes/DevVault",
    "grep -r sqlite ~/Notes/DevVault",
    "rg --files --glob=*.md ~/Notes/DevVault/",
    "python tool.py --vault={vault}",
    'grep -r x "$PRAETORIUM_VAULT"',
    "cat $env:PRAETORIUM_VAULT/Home.md",
    "prae search x && cat ~/Notes/DevVault/Home.md",  # prae is allowed, the cat after it isn't
    'prae search "$(cat ~/Notes/DevVault/Home.md)"',  # nor what prae's arguments would run first
    "git -C ~/Notes/DevVault log",
])
def test_shell_commands_naming_the_vault_are_denied(home, command):
    vault = home / "Notes" / "DevVault"
    command = command.format(vault=vault, vault_fwd=str(vault).replace("\\", "/"),
                             vault_back=str(vault).replace("/", "\\"))
    assert check(home, bash(command, home / "wt"))


@pytest.mark.parametrize("command", [
    'prae search "sqlite gotcha"',
    'prae read "Projects/wire-legion#Gotchas"',
    "PRAETORIUM_SESSION=x prae append Notes --section Gotchas '2026-12-03: a bullet'",
    "/usr/local/bin/prae read Home",
    "praetorium.exe search x",
    "git status && git log --oneline -3",
    "cat ~/Notes/DevVault2/x.md",  # another folder whose name starts the same
    "ls ~/Notes",  # the folder around the vault
    "git commit -m 'fix the build'",
])
def test_other_commands_and_prae_are_allowed(home, command):
    assert check(home, bash(command, home / "wt")) is None


def test_any_command_but_prae_is_denied_inside_the_vault(home):
    inside = home / "Notes" / "DevVault" / "Projects"
    assert "inside the vault" in check(home, bash("ls", inside))
    assert check(home, bash("prae read Home", inside)) is None


def test_windows_spellings_of_the_vault(tmp_path):
    fence = vault_access.Fence([Path(r"C:\Users\legion\DevVault")], Path(r"C:\Users\legion"))
    for command in (r"type C:\Users\legion\DevVault\Home.md", "cat C:/Users/legion/DevVault/Home.md",
                    "cat /c/Users/legion/DevVault/Home.md", "cat /mnt/c/users/legion/devvault/Home.md",
                    r"type %USERPROFILE%\DevVault\Home.md", r"Get-Content $env:USERPROFILE\DevVault\Home.md",
                    "cat ~/DevVault/Home.md"):
        assert vault_access.problem(bash(command, tmp_path), fence), command
    assert vault_access.problem(bash("cat /c/Users/legion/DevVault-old/x", tmp_path), fence) is None


@pytest.mark.parametrize("payload", [
    lambda h: tool("Read", h / "wt", file_path=str(h / "Notes" / "DevVault" / "Home.md")),
    lambda h: tool("Read", h / "wt", file_path="../Notes/DevVault/Home.md"),
    lambda h: tool("Edit", h / "wt", file_path=str(h / "Notes" / "DevVault" / "Home.md"), old_string="a",
                   new_string="b"),
    lambda h: tool("Write", h / "wt", file_path=str(h / "Notes" / "DevVault" / "New.md"), content="x"),
    lambda h: tool("NotebookEdit", h / "wt", notebook_path=str(h / "Notes" / "DevVault" / "n.ipynb")),
    lambda h: tool("Glob", h / "wt", pattern=str(h / "Notes" / "DevVault") + "/**/*.md"),
    lambda h: tool("Glob", h / "Notes" / "DevVault", pattern="**/*.md"),  # no path: the working folder
    lambda h: tool("Grep", h / "wt", pattern="sqlite", path=str(h / "Notes" / "DevVault")),
    lambda h: tool("LS", h / "wt", path=str(h / "Notes" / "DevVault")),
    lambda h: tool("mcp__vault__read_note", h / "wt", path="Home.md"),
    lambda h: tool("mcp__vault__patch_note", h / "wt"),
])
def test_file_tools_and_the_vaults_mcp_server_are_denied(home, payload):
    assert check(home, payload(home))


@pytest.mark.parametrize("payload", [
    lambda h: tool("Read", h / "wt", file_path=str(h / "wt" / "README.md")),
    lambda h: tool("Grep", h / "wt", pattern="DevVault", path=str(h / "wt")),  # a pattern is not a path
    lambda h: tool("Glob", h / "wt", pattern="**/*.md"),
    lambda h: tool("mcp__praetorium__search", h / "wt", q="x"),
    lambda h: tool("WebFetch", h / "wt", url="https://example.com"),
])
def test_other_tool_calls_are_allowed(home, payload):
    assert check(home, payload(home)) is None


def test_without_a_vault_path_only_the_mcp_server_is_denied(home):
    assert check(home, bash("cat ~/Notes/DevVault/Home.md", home / "wt"), vaults=[]) is None
    assert check(home, tool("mcp__vault__read_note", home / "wt"), vaults=[])


def run_hook(command_line, payload):
    proc = subprocess.run(command_line, input=json.dumps(payload), capture_output=True, text=True, check=True)
    return json.loads(proc.stdout) if proc.stdout.strip() else None


def test_the_hook_denies_with_the_way_through_praetorium(home):
    vault = home / "Notes" / "DevVault"
    out = run_hook([sys.executable, str(HOOK), str(vault)], bash(f"cat {vault}/Home.md", home / "wt"))
    decision = out["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "prae search" in decision["permissionDecisionReason"]
    assert run_hook([sys.executable, str(HOOK), str(vault)], bash("prae read Home", home / "wt")) is None
    assert run_hook([sys.executable, str(HOOK)], {"not": "a tool call"}) is None


def test_the_hook_fails_closed(home, monkeypatch, capsys):
    def broken(payload, fence):
        raise RuntimeError("boom")

    monkeypatch.setattr(vault_access, "problem", broken)
    monkeypatch.setattr(sys, "argv", ["vault_access.py", str(home / "Notes" / "DevVault")])
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps(bash("ls", home))))
    with pytest.raises(SystemExit):
        vault_access.main()
    decision = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny" and "boom" in decision["permissionDecisionReason"]


ENGINE = {"PRAETORIUM_URL": "http://127.0.0.1:7341", "PRAETORIUM_TOKEN": "t0ken"}


def test_rendered_settings_fence_the_hosts_vault(home):
    vault = home / "Notes" / "DevVault"
    s = render_settings(make_spec(), home / "wt", home / "s.json", python=sys.executable, platform="linux",
                        environ={**ENGINE, "PRAETORIUM_VAULT": str(vault)})
    deny = s["permissions"]["deny"]
    assert "mcp__vault" in deny
    from wire_legion.guardrails import abs_rule_path
    assert {f"Read({abs_rule_path(vault)}/**)", f"Edit({abs_rule_path(vault)}/**)"} <= set(deny)
    [entry] = [h for h in s["hooks"]["PreToolUse"] if h["matcher"] == VAULT_HOOK_MATCHER]
    command_line = entry["hooks"][0]["command"]
    # The rendered command is the one Claude Code runs: it must deny a read of the vault and allow prae.
    argv = shlex.split(command_line, posix=os.name != "nt")
    argv = [a.strip('"') for a in argv]
    assert run_hook(argv, bash(f"cat {vault}/Home.md", home / "wt"))["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert run_hook(argv, bash("prae read Home", home / "wt")) is None


def test_rendered_settings_without_a_vault_still_deny_the_mcp_server(home):
    s = render_settings(make_spec(), home / "wt", home / "s.json", python="python3", platform="linux", environ={})
    assert "mcp__vault" in s["permissions"]["deny"]
    [entry] = [h for h in s["hooks"]["PreToolUse"] if h["matcher"] == VAULT_HOOK_MATCHER]
    assert entry["hooks"][0]["command"].endswith('vault_access.py"')
    assert "mcp__vault__.*" in VAULT_HOOK_MATCHER and "Read" in VAULT_HOOK_MATCHER.split("|")


def test_launch_needs_the_engine_for_the_vault_loop_and_a_worktree_outside_the_vault(home):
    vault = home / "Notes" / "DevVault"
    assert "PRAETORIUM_URL" in launch_problem(make_spec("vault"), home / "wt", {})
    assert launch_problem(make_spec("vault"), home / "wt", ENGINE) is None
    assert launch_problem(make_spec("build"), home / "wt", {}) is None  # code loops don't need the engine
    assert "PRAETORIUM_TOKEN" in launch_problem(make_spec("build"), home / "wt", {"PRAETORIUM_URL": "http://x"})
    environ = {**ENGINE, "PRAETORIUM_VAULT": str(vault)}
    assert "overlaps the knowledge vault" in launch_problem(make_spec("vault"), vault / "wt", environ)
    assert "overlaps the knowledge vault" in launch_problem(make_spec("build"), home, environ)  # vault inside it
    assert launch_problem(make_spec("vault"), home / "wt", environ) is None


def test_spawn_refuses_a_vault_loop_without_the_engine(home, monkeypatch, capsys):
    for name in ("PRAETORIUM_URL", "PRAETORIUM_TOKEN", "PRAETORIUM_VAULT"):
        monkeypatch.delenv(name, raising=False)
    task = home / "task"
    task.mkdir()
    (task / "spec.json").write_text(json.dumps(make_spec("vault").to_dict()), encoding="utf-8")
    (home / "wt" / ".git").mkdir()
    spec = make_spec("vault")
    spec.platform = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    (task / "spec.json").write_text(json.dumps(spec.to_dict()), encoding="utf-8")
    assert legion(["--config", str(home / "cfg"), "spawn", str(task), "--worktree", str(home / "wt")]) == 1
    assert "PRAETORIUM_URL" in capsys.readouterr().out


def test_the_settings_file_holds_the_token_so_it_stays_out_of_git(home):
    path = home / "cfg" / "tasks" / "demo-1" / "settings.json"
    for _ in range(2):
        write_settings(make_spec(), home / "wt", path, python="python3", platform="linux",
                       environ={**ENGINE, "PRAETORIUM_VAULT": str(home / "Notes" / "DevVault")})
    assert json.loads(path.read_text(encoding="utf-8"))["env"]["PRAETORIUM_TOKEN"] == "t0ken"
    assert (path.parent / ".gitignore").read_text(encoding="utf-8").splitlines() == ["settings.json", "mcp.json"]
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    mcp = (path.parent / "mcp.json").read_text(encoding="utf-8")
    assert "t0ken" not in mcp and "${PRAETORIUM_TOKEN}" in mcp


# --- Praetorium's MCP tools (Task 2f gate, G6) ----------------------------------------------------------------------
def test_the_mcp_config_reaches_the_engine_with_headers_filled_from_the_settings_env():
    config = render_mcp_config({**ENGINE, "PRAETORIUM_URL": "http://hub:7341/"})
    server = config["mcpServers"]["praetorium"]
    assert server["type"] == "http" and server["url"] == "http://hub:7341/mcp"
    assert server["headers"] == {
        "Authorization": "Bearer ${PRAETORIUM_TOKEN}",
        "X-Praetorium-Agent": "${PRAETORIUM_AGENT}",
        "X-Praetorium-Role": "${PRAETORIUM_ROLE:-}",
        "X-Praetorium-Session": "${PRAETORIUM_SESSION:-}",
    }
    assert "t0ken" not in json.dumps(config)
    assert render_mcp_config({}) == {"mcpServers": {}}  # no engine on this host: no MCP servers at all


def test_agents_cannot_edit_their_mcp_config(home):
    settings = render_settings(make_spec(), home / "wt", home / "task" / "settings.json", python="python3",
                               platform="linux", environ=ENGINE)
    assert f"Edit({abs_rule_path(home / 'task' / 'mcp.json')})" in settings["permissions"]["deny"]


def test_every_launch_uses_only_the_tasks_mcp_servers(tmp_path):
    args = claude_launch_args(tmp_path / "settings.json")
    assert args == ["--settings", str(tmp_path / "settings.json"), "--mcp-config", str(tmp_path / "mcp.json"),
                    "--strict-mcp-config"]


@pytest.mark.parametrize("loop", ["build", "test", "research", "retro", "vault"])
def test_each_loop_gets_its_praetorium_tools_and_every_other_one_is_denied(home, loop):
    settings = render_settings(make_spec(loop), home / "wt", home / "s.json", python="python3", platform="linux",
                               environ=ENGINE)
    allowed = {r.removeprefix("mcp__praetorium__") for r in settings["permissions"]["allow"]
               if r.startswith("mcp__praetorium__")}
    denied = {r.removeprefix("mcp__praetorium__") for r in settings["permissions"]["deny"]
              if r.startswith("mcp__praetorium__")}
    expected = set(PRAETORIUM_MCP_READS) | (set(PRAETORIUM_MCP_WRITES) if loop == "vault" else set())
    assert allowed == expected
    assert denied == set(PRAETORIUM_MCP_TOOLS) - expected and not allowed & denied
    assert {"write", "rename", "set-props", "lease"} <= denied  # nobody rewrites sections or moves notes


def test_the_tool_list_matches_praetoriums_commands():
    """Praetorium's 17 tools as of Task 2f, one per `prae` command. A tool missing here would be neither allowed nor
    denied: it would wait for a permission answer no legionnaire can give."""
    assert len(PRAETORIUM_MCP_TOOLS) == len(set(PRAETORIUM_MCP_TOOLS)) == 17


def test_doctor_says_how_agents_reach_the_vault():
    assert [line.split()[0] for line in vault_status({})] == ["WARNING", "note"]
    lines = vault_status({**ENGINE, "PRAETORIUM_VAULT": "/srv/vault"})
    assert lines[0].startswith("ok") and "t0ken" not in lines[0]
    assert lines[1] == "ok       vault guardrail: agents reach /srv/vault only through Praetorium"
    assert "PRAETORIUM_TOKEN isn't" in vault_status({"PRAETORIUM_URL": "http://x"})[0]
