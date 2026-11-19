"""herdr-only backend: the fallback if hcom is dropped. Uses herdr's CLI (0.9.5 docs).

herdr's Claude state is screen-detected, so idle is less exact than hcom's hook events,
and it has no token accounting (tokens() returns 0; the token budget then can't trip).
"""

from __future__ import annotations

from pathlib import Path

from wire_legion.backends import AgentHandle, WaitResult
from wire_legion.backends._proc import USAGE_LIMIT_PATTERN, BackendError, parse_json, run


class HerdrBackend:
    def __init__(self, workspace: str | None = None, claude_args: list[str] | None = None):
        self.workspace = workspace
        self.claude_args = claude_args or ["--permission-mode", "acceptEdits"]

    def start(self, *, name_hint: str, workdir: Path, prompt: str, settings_path: Path) -> AgentHandle:
        name = _agent_name(name_hint)
        tab_cmd = ["herdr", "tab", "create", "--cwd", str(workdir), "--label", name, "--no-focus"]
        if self.workspace:
            tab_cmd[3:3] = ["--workspace", self.workspace]
        tab = parse_json(run(tab_cmd).stdout)
        try:
            pane = tab["result"]["root_pane"]["pane_id"]
        except (KeyError, TypeError) as exc:
            raise BackendError(f"herdr tab create returned no pane: {tab}") from exc
        run(["herdr", "agent", "start", name, "--kind", "claude", "--pane", pane, "--",
             "--settings", str(settings_path), *self.claude_args])
        run(["herdr", "agent", "prompt", name, prompt])
        return AgentHandle(name=name, extra={"pane": pane})

    def wait(self, agent: AgentHandle, timeout_s: int) -> WaitResult:
        proc = run(["herdr", "agent", "wait", agent.name, "--until", "idle", "--until", "done",
                    "--until", "blocked", "--timeout", str(timeout_s * 1000)], timeout=timeout_s + 30, check=False)
        if proc.returncode != 0:
            return WaitResult.TIMEOUT
        state = run(["herdr", "agent", "get", agent.name], check=False).stdout.lower()
        if "blocked" in state:
            return WaitResult.BLOCKED
        screen = run(["herdr", "agent", "read", agent.name, "--lines", "40"], check=False).stdout
        if USAGE_LIMIT_PATTERN.search(screen):
            return WaitResult.USAGE_LIMIT
        return WaitResult.IDLE

    def tokens(self, agent: AgentHandle) -> int:
        return 0

    def stop(self, agent: AgentHandle) -> None:
        pane = (agent.extra or {}).get("pane")
        if pane:
            run(["herdr", "pane", "close", pane], check=False)


def _agent_name(hint: str) -> str:
    """herdr agent names must match [a-z][a-z0-9_-]{0,31}."""
    cleaned = "".join(c if c.isalnum() or c in "-_" else "-" for c in hint.lower()).strip("-_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = "l-" + cleaned
    return cleaned[:32]
