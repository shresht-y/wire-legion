"""hcom backend: hcom launches each iteration's Claude into a herdr pane and reports exact, hook-based idle events.

Command and output shapes were confirmed on a WSL2 host with hcom 0.7.31 (see docs/phase0-findings.md).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable

from wire_legion.backends import AgentHandle, WaitResult
from wire_legion.backends._proc import USAGE_LIMIT_PATTERN, BackendError, parse_json, run

# Everything that counts against the Claude plan's 5-hour and weekly limits is counted against the budget.
# Thinking is not added separately: it is already part of output (`thinkingTokens` is a subset of `outputTokens`).
# From Claude Code's `cost-state` record, per model:
COST_STATE_FIELDS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
# Fallback, from each exchange's `usage` in `hcom transcript --detailed --json` (main conversation only):
USAGE_FIELDS = ("input", "output", "cache_read", "cache_write")


class HcomBackend:
    def __init__(self, terminal: str = "herdr", tag: str = "legion", claude_args: list[str] | None = None,
                 claude_dir: Path | None = None, cost_state_wait_s: float = 15.0,
                 sleep: Callable[[float], None] = time.sleep):
        self.terminal = terminal
        self.tag = tag
        self.claude_args = claude_args or ["--permission-mode", "acceptEdits"]
        self.claude_dir = claude_dir or Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        self.cost_state_wait_s = cost_state_wait_s
        self.sleep = sleep

    def start(self, *, name_hint: str, workdir: Path, prompt: str, settings_path: Path) -> AgentHandle:
        # Event history outlives agents and names can be reused, so remember where this launch starts.
        after_id = self._latest_event_id()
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
        # {"launched": 1, "failed": 0, "errors": [], "names": ["hana"], "batch_id": ..., "tag": ..., ...}
        names = data.get("names") if isinstance(data, dict) else None
        if not names or not isinstance(names[0], str) or not names[0]:
            raise BackendError(f"hcom launch returned no agent name: {data}")
        return AgentHandle(name=names[0], extra={"hint": name_hint, "after_id": after_id})

    def wait(self, agent: AgentHandle, timeout_s: int) -> WaitResult:
        # `--idle` matches history, including the `listening` event with context "start" that every agent
        # emits right after launch, before it has read its prompt. Only a later `listening` means it finished.
        after_id = int((agent.extra or {}).get("after_id", 0))
        where = f"id > {after_id} AND json_extract(data, '$.context') != 'start'"
        proc = run(
            ["hcom", "events", "--idle", agent.name, "--sql", where, "--wait", str(timeout_s)],
            timeout=timeout_s + 30,
            check=False,
        )
        event = _first_json_line(proc.stdout)
        if isinstance(event, dict) and event.get("timed_out"):
            return WaitResult.TIMEOUT
        if proc.returncode != 0 or not isinstance(event, dict):
            raise BackendError(f"hcom events failed for {agent.name} ({proc.returncode}): "
                               f"{(proc.stderr or proc.stdout).strip()[:300]}")
        if USAGE_LIMIT_PATTERN.search(self._screen(agent)):
            return WaitResult.USAGE_LIMIT
        return WaitResult.IDLE

    def tokens(self, agent: AgentHandle) -> int:
        """Tokens the agent used against the plan's limits. Call after `stop`.

        Claude Code's `cost-state` record covers every API call in the session: the main conversation,
        subagents, and side calls such as session titles. It is written when Claude Code exits.
        hcom's transcript only covers the main conversation, so it is the fallback (a lower bound)
        for a session that ended without writing one.
        """
        sessions = self._sessions(agent)
        total, missing = 0, []
        for session in sessions:
            counted = self._cost_state_tokens(session)
            if counted is None:
                missing.append(session)
            else:
                total += counted
        if missing or not sessions:
            total += self._transcript_tokens(agent)
        return total

    def _sessions(self, agent: AgentHandle) -> list[str]:
        after_id = int((agent.extra or {}).get("after_id", 0))
        proc = run(["hcom", "events", "--agent", agent.name, "--type", "status", "--sql", f"id > {after_id}",
                    "--last", "1000"], check=False)
        sessions: list[str] = []
        for event in _json_lines(proc.stdout):
            session = (event.get("data") or {}).get("session") if isinstance(event, dict) else None
            if isinstance(session, str) and session and session not in sessions:
                sessions.append(session)
        return sessions

    def _cost_state_tokens(self, session: str) -> int | None:
        # Claude Code writes the record as the process exits, so give a just-stopped agent a moment.
        deadline = time.monotonic() + self.cost_state_wait_s
        while True:
            record = _last_cost_state(self.claude_dir / "projects", session)
            if record is not None:
                return sum_cost_state(record)
            if time.monotonic() >= deadline:
                return None
            self.sleep(0.5)

    def _transcript_tokens(self, agent: AgentHandle) -> int:
        # `1-` is every exchange; without a range hcom shows only the last 10.
        proc = run(["hcom", "transcript", agent.name, "1-", "--detailed", "--json"], check=False)
        if proc.returncode != 0:
            return 0
        try:
            return sum_usage(json.loads(proc.stdout))
        except ValueError:
            return 0

    def stop(self, agent: AgentHandle) -> None:
        run(["hcom", "kill", agent.name], check=False)

    def _latest_event_id(self) -> int:
        proc = run(["hcom", "events", "--all", "--last", "1"], check=False)
        ids = [e["id"] for e in _json_lines(proc.stdout) if isinstance(e, dict) and isinstance(e.get("id"), int)]
        return max(ids, default=0)

    def _screen(self, agent: AgentHandle) -> str:
        proc = run(["hcom", "term", agent.name], check=False)
        return proc.stdout if proc.returncode == 0 else ""


def sum_cost_state(record: Any) -> int:
    """Total tokens over every model in a Claude Code `cost-state` record."""
    models = record.get("modelUsage") if isinstance(record, dict) else None
    if not isinstance(models, dict):
        return 0
    return sum(
        v for usage in models.values() if isinstance(usage, dict)
        for k, v in usage.items() if k in COST_STATE_FIELDS and isinstance(v, int)
    )


def _last_cost_state(projects: Path, session: str) -> dict | None:
    record = None
    for path in projects.glob(f"*/{session}.jsonl"):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if '"cost-state"' not in line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and entry.get("type") == "cost-state":
                record = entry  # the last one is the running total
    return record


def sum_usage(exchanges: Any) -> int:
    """Total tokens over a `hcom transcript --detailed --json` array of exchanges."""
    if not isinstance(exchanges, list):
        return 0
    total = 0
    for exchange in exchanges:
        usage = exchange.get("usage") if isinstance(exchange, dict) else None
        if isinstance(usage, dict):
            total += sum(v for k, v in usage.items() if k in USAGE_FIELDS and isinstance(v, int))
    return total


def _json_lines(text: str) -> list[Any]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def _first_json_line(text: str) -> Any:
    lines = _json_lines(text)
    return lines[0] if lines else None
