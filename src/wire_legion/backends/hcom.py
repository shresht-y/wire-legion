"""hcom backend: hcom launches each iteration's Claude into a herdr pane and reports exact, hook-based idle events.

Command shapes follow the hcom 0.7.31 README. `legion doctor` checks them against the installed hcom;
anything marked PHASE0 must be confirmed on the VM before the pilot.
"""

from __future__ import annotations

import time
from pathlib import Path

from wire_legion.backends import AgentHandle, WaitResult
from wire_legion.backends._proc import USAGE_LIMIT_PATTERN, BackendError, parse_json, run, sum_token_fields


class HcomBackend:
    def __init__(self, terminal: str = "herdr", tag: str = "legion", claude_args: list[str] | None = None):
        self.terminal = terminal
        self.tag = tag
        self.claude_args = claude_args or ["--permission-mode", "acceptEdits"]

    def start(self, *, name_hint: str, workdir: Path, prompt: str, settings_path: Path) -> AgentHandle:
        cmd = [
            "hcom", "claude",
            "--tag", self.tag,
            "--terminal", self.terminal,
            "--dir", str(workdir),
            "--json",
            "--hcom-prompt", prompt,
            "--settings", str(settings_path),
            *self.claude_args,
        ]
        data = parse_json(run(cmd).stdout)
        # PHASE0: confirm the --json launch schema; accept the likely shapes.
        name = data.get("name") or data.get("agent")
        if not name and isinstance(data.get("launched"), list) and data["launched"]:
            first = data["launched"][0]
            name = first.get("name") if isinstance(first, dict) else first
        if not name:
            raise BackendError(f"hcom launch returned no agent name: {data}")
        return AgentHandle(name=name, extra={"hint": name_hint})

    def wait(self, agent: AgentHandle, timeout_s: int) -> WaitResult:
        started = time.monotonic()
        proc = run(["hcom", "events", "--idle", agent.name, "--wait", str(timeout_s)], timeout=timeout_s + 30, check=False)
        if proc.returncode != 0 and time.monotonic() - started >= timeout_s - 1:
            return WaitResult.TIMEOUT
        if proc.returncode != 0:
            raise BackendError(f"hcom events failed for {agent.name}: {proc.stderr.strip()[:300]}")
        if USAGE_LIMIT_PATTERN.search(self._screen(agent)):
            return WaitResult.USAGE_LIMIT
        return WaitResult.IDLE

    def tokens(self, agent: AgentHandle) -> int:
        # PHASE0: confirm `hcom transcript <name> --detailed --json` output; this sums any *_tokens fields.
        proc = run(["hcom", "transcript", agent.name, "--detailed", "--json"], check=False)
        if proc.returncode != 0:
            return 0
        try:
            return sum_token_fields(parse_json(proc.stdout))
        except (BackendError, ValueError):
            return 0

    def stop(self, agent: AgentHandle) -> None:
        run(["hcom", "kill", agent.name], check=False)

    def _screen(self, agent: AgentHandle) -> str:
        proc = run(["hcom", "term", agent.name], check=False)
        return proc.stdout if proc.returncode == 0 else ""
