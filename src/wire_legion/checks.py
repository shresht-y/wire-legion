"""Backpressure: the driver runs a spec's checks itself, so "done" can't be faked by the agent."""

from __future__ import annotations

import subprocess
from pathlib import Path

LOG_TAIL = 4000


def run_checks(commands: list[str], worktree: Path, timeout_s: int = 1800, log_path: Path | None = None) -> list[str]:
    """Run each check in the worktree. Returns the commands that failed; writes output tails to log_path."""
    failed: list[str] = []
    log: list[str] = []
    for command in commands:
        try:
            proc = subprocess.run(command, shell=True, cwd=worktree, capture_output=True, text=True, timeout=timeout_s)
            ok = proc.returncode == 0
            output = (proc.stdout + proc.stderr)[-LOG_TAIL:]
        except subprocess.TimeoutExpired:
            ok, output = False, f"timed out after {timeout_s}s"
        if not ok:
            failed.append(command)
        log.append(f"## {'PASS' if ok else 'FAIL'}: {command}\n```\n{output}\n```\n")
    if log_path is not None:
        log_path.write_text("\n".join(log), encoding="utf-8")
    return failed


def git_head(worktree: Path) -> str | None:
    proc = subprocess.run(["git", "rev-parse", "HEAD"], cwd=worktree, capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else None


def git_common_dir(worktree: Path) -> Path | None:
    """The .git directory commits are written to; for a linked worktree it is the main repo's, outside the worktree."""
    try:
        proc = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=worktree, capture_output=True, text=True)
    except OSError:  # no such directory, or no git
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    path = Path(proc.stdout.strip())
    return (path if path.is_absolute() else worktree / path).resolve()


def exclude_from_git(worktree: Path, entry: str) -> None:
    """Add an entry to the worktree's info/exclude (works for linked worktrees too)."""
    proc = subprocess.run(["git", "rev-parse", "--git-path", "info/exclude"], cwd=worktree, capture_output=True, text=True)
    if proc.returncode != 0:
        return
    exclude = Path(proc.stdout.strip())
    if not exclude.is_absolute():
        exclude = worktree / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if entry not in existing.splitlines():
        exclude.write_text(existing + ("" if existing.endswith("\n") or not existing else "\n") + entry + "\n", encoding="utf-8")
