import json

from wire_legion.cli import backend_options, main
from wire_legion.platforms import default_terminal, host_platform, wrong_host


def test_host_platform_and_terminals():
    assert host_platform("win32") == "windows"
    assert host_platform("linux") == "linux"
    assert host_platform("darwin") == "macos"
    assert default_terminal("linux") == "herdr"
    assert default_terminal("windows") == "zellij"  # herdr has no Windows build


def test_a_host_refuses_tasks_for_another_platform():
    assert wrong_host("windows", "windows") is None
    assert "windows worker" in wrong_host("windows", "linux")
    assert "linux worker" in wrong_host("linux", "windows")


def test_backend_options_pick_the_hosts_terminal():
    assert backend_options("hcom", None) == {"terminal": default_terminal()}
    assert backend_options("hcom", "wezterm-tab") == {"terminal": "wezterm-tab"}
    assert backend_options("herdr", None) == {}


def test_spawn_refuses_a_task_for_another_platform(tmp_path, capsys):
    other = "linux" if host_platform() != "linux" else "windows"
    task = tmp_path / "task"
    task.mkdir()
    (task / "spec.json").write_text(json.dumps({"loop": "research", "project": "p", "goal": "g",
                                                "platform": other}), encoding="utf-8")
    worktree = tmp_path / "wt"
    (worktree / ".git").mkdir(parents=True)
    assert main(["--config", str(tmp_path / "cfg"), "spawn", str(task), "--worktree", str(worktree)]) == 1
    assert f"for a {other} worker" in capsys.readouterr().out


HCOM_TERMINALS_ON_WINDOWS = """Terminal: default [toml]

Available presets:
  kitty (unavailable on this platform)
  wezterm
  zellij
  windows-terminal
  herdr (unavailable on this platform)
"""


def test_doctor_checks_the_terminal_this_host_launches_into():
    from wire_legion.cli import host_tools, terminal_problem

    assert terminal_problem(HCOM_TERMINALS_ON_WINDOWS, "zellij") is None
    assert "unavailable" in terminal_problem(HCOM_TERMINALS_ON_WINDOWS, "herdr")
    assert "no 'tmux'" in terminal_problem(HCOM_TERMINALS_ON_WINDOWS, "tmux")
    assert "zellij" in host_tools("windows") and "herdr" not in host_tools("windows")
    assert "herdr" in host_tools("linux")


def test_git_bash_is_found_next_to_git_not_on_path(tmp_path):
    from wire_legion.cli import git_bash

    git_root = tmp_path / "Git"
    (git_root / "cmd").mkdir(parents=True)
    (git_root / "bin").mkdir()
    (git_root / "cmd" / "git.exe").write_text("")
    (git_root / "bin" / "bash.exe").write_text("")
    found = git_bash(environ={}, which=lambda name: str(git_root / "cmd" / "git.exe"))
    assert found == (git_root / "bin" / "bash.exe").resolve()
    assert git_bash(environ={}, which=lambda name: None) is None
    assert git_bash(environ={"CLAUDE_CODE_GIT_BASH_PATH": str(tmp_path / "nope.exe")}, which=lambda n: None) is None


def test_doctor_reports_praetorium():
    from types import SimpleNamespace

    from wire_legion.cli import praetorium_status
    assert praetorium_status(which=lambda _: None).startswith("WARNING  praetorium")
    ok = praetorium_status(which=lambda _: "/bin/prae",
                           runner=lambda *a, **k: SimpleNamespace(stdout="praetorium 0.0.1\n", stderr=""))
    assert ok == "ok       praetorium: praetorium 0.0.1"
