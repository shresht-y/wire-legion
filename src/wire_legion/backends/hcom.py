"""hcom backend: hcom launches each iteration's Claude into a herdr pane and reports exact, hook-based idle events.

Command and output shapes were confirmed on a WSL2 host with hcom 0.7.31 (see docs/phase0-findings.md in the config repo).
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Callable

from wire_legion.backends import AgentHandle, WaitResult
from wire_legion.guardrails import claude_launch_args
from wire_legion.backends._proc import USAGE_LIMIT_PATTERN, BackendError, parse_json, run
from wire_legion.backends.herdr import DEFAULT_SESSION, ensure_workspace, herdr_env

# The Claude Code version whose session-log format (background tasks, `cost-state`) this backend was checked against.
# `legion doctor` warns when the installed version differs; rerun the checks in the config repo's docs/phase0-findings.md then.
VERIFIED_CLAUDE_VERSION = "2.1.330"
TASK_ID = re.compile(r"<task-id>\s*([^<\s]+)\s*</task-id>")

# Everything that counts against the Claude plan's 5-hour and weekly limits is counted against the budget.
# Thinking is not added separately: it is already part of output (`thinkingTokens` is a subset of `outputTokens`).
# From Claude Code's `cost-state` record, per model:
COST_STATE_FIELDS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
# Fallback, from each exchange's `usage` in `hcom transcript --detailed --json` (main conversation only):
USAGE_FIELDS = ("input", "output", "cache_read", "cache_write")


class HcomBackend:
    def __init__(self, terminal: str = "herdr", tag: str = "legion", claude_args: list[str] | None = None,
                 claude_dir: Path | None = None, cost_state_wait_s: float = 15.0, shell_task_grace_s: float = 600.0,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 herdr_session: str | None = DEFAULT_SESSION):
        self.terminal = terminal
        # hcom opens panes through the herdr CLI, which reaches the legion's server only with HERDR_SESSION set.
        self.herdr_session = herdr_session if terminal == "herdr" else None
        self.env = herdr_env(self.herdr_session)
        self.tag = tag
        self.claude_args = claude_args or ["--permission-mode", "acceptEdits"]
        self.claude_dir = claude_dir or Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        self.cost_state_wait_s = cost_state_wait_s
        self.shell_task_grace_s = shell_task_grace_s
        self.sleep = sleep
        self.clock = clock

    def start(self, *, name_hint: str, workdir: Path, prompt: str, settings_path: Path) -> AgentHandle:
        if self.terminal == "herdr":
            ensure_workspace(self.herdr_session, workdir)
        # Event history outlives agents and names can be reused, so remember where this launch starts.
        after_id = self._latest_event_id()
        cmd = [
            "hcom", "claude",
            "--tag", self.tag,
            "--terminal", self.terminal,
            "--dir", str(workdir),
            "--json",
            "--hcom-prompt", prompt,
            *claude_launch_args(settings_path),
            *self.claude_args,
        ]
        data = parse_json(run(cmd, env=self.env).stdout)
        # {"launched": 1, "failed": 0, "errors": [], "names": ["hana"], "batch_id": ..., "tag": ..., ...}
        names = data.get("names") if isinstance(data, dict) else None
        if not names or not isinstance(names[0], str) or not names[0]:
            raise BackendError(f"hcom launch returned no agent name: {data}")
        return AgentHandle(name=names[0], extra={"hint": name_hint, "after_id": after_id})

    def wait(self, agent: AgentHandle, timeout_s: int) -> WaitResult:
        """Wait until the agent has finished its work, not just its turn.

        An agent that starts background work (a subagent, or a shell command with run_in_background) ends its
        turn to wait for it, and hcom reports it idle. Claude Code wakes it when the work finishes. So an idle
        agent with background work still running is not done: keep waiting for its next idle.
        Subagents always finish, so they are waited for until the timeout. A background shell command may never
        finish (a dev server, a watcher), so once only those are left the agent gets `shell_task_grace_s`.
        """
        deadline = self.clock() + timeout_s
        after_id = int((agent.extra or {}).get("after_id", 0))
        shell_only_since: float | None = None
        while True:
            now = self.clock()
            if now >= deadline:
                return WaitResult.TIMEOUT
            limit = deadline - now
            if shell_only_since is not None:
                limit = min(limit, shell_only_since + self.shell_task_grace_s - now)
            event = self._next_idle(agent, after_id, max(1, math.ceil(limit)))
            if event is not None and event.get("type") == "life":
                return WaitResult.BLOCKED  # the launch never got going (a trust prompt, say): no idle will come
            if event is None:
                if shell_only_since is not None and self.clock() < deadline:
                    return self._idle(agent)  # the grace ran out; only background shell commands are left
                return WaitResult.TIMEOUT
            pending = self._pending_background((event.get("data") or {}).get("session"))
            if not pending:
                return self._idle(agent)
            if "agent" in pending.values():
                shell_only_since = None
            else:
                shell_only_since = shell_only_since if shell_only_since is not None else self.clock()
                if self.clock() - shell_only_since >= self.shell_task_grace_s:
                    return self._idle(agent)
            after_id = max(after_id, int(event.get("id", after_id)))

    def _next_idle(self, agent: AgentHandle, after_id: int, wait_s: int) -> dict | None:
        """The agent's next idle (`listening`) event, or its `launch_blocked` life event: hcom reports that within
        seconds when Claude Code stops at a prompt before the agent connects (folder trust, say), and no idle would
        ever follow (Task 2f gate, G4). `listening` matches history too, including the one with context "start"
        that every agent emits right after launch, before it has read its prompt. Only a later one counts."""
        where = (f"id > {after_id} AND ((type = 'status' AND json_extract(data, '$.status') = 'listening' "
                 "AND json_extract(data, '$.context') != 'start') "
                 "OR (type = 'life' AND json_extract(data, '$.action') = 'launch_blocked'))")
        proc = run(["hcom", "events", "--agent", agent.name, "--sql", where, "--wait", str(wait_s)],
                   timeout=wait_s + 30, check=False, env=self.env)
        event = _first_json_line(proc.stdout)
        if isinstance(event, dict) and event.get("timed_out"):
            return None
        if proc.returncode != 0 or not isinstance(event, dict):
            raise BackendError(f"hcom events failed for {agent.name} ({proc.returncode}): "
                               f"{(proc.stderr or proc.stdout).strip()[:300]}")
        return event

    def _idle(self, agent: AgentHandle) -> WaitResult:
        if USAGE_LIMIT_PATTERN.search(self._screen(agent)):
            return WaitResult.USAGE_LIMIT
        return WaitResult.IDLE

    def _pending_background(self, session: Any) -> dict[str, str]:
        if not isinstance(session, str) or not session:
            return {}
        pending: dict[str, str] = {}
        for path in (self.claude_dir / "projects").glob(f"*/{session}.jsonl"):
            pending.update(pending_background(_read_jsonl(path), path.with_suffix("") / "subagents"))
        return pending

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
                    "--last", "1000"], check=False, env=self.env)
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
        proc = run(["hcom", "transcript", agent.name, "1-", "--detailed", "--json"], check=False, env=self.env)
        if proc.returncode != 0:
            return 0
        try:
            return sum_usage(json.loads(proc.stdout))
        except ValueError:
            return 0

    def stop(self, agent: AgentHandle) -> None:
        run(["hcom", "kill", agent.name], check=False, env=self.env)

    def _latest_event_id(self) -> int:
        proc = run(["hcom", "events", "--all", "--last", "1"], check=False, env=self.env)
        ids = [e["id"] for e in _json_lines(proc.stdout) if isinstance(e, dict) and isinstance(e.get("id"), int)]
        return max(ids, default=0)

    def _screen(self, agent: AgentHandle) -> str:
        proc = run(["hcom", "term", agent.name], check=False, env=self.env)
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


def pending_background(entries: list[dict], subagents_dir: Path | None = None) -> dict[str, str]:
    """Background work a Claude Code session started and hasn't finished: {task id: "agent" | "shell"}.

    Started: a tool result whose `toolUseResult` has `status: "async_launched"` and an `agentId` (a subagent),
    or a `backgroundTaskId` (a shell command run with run_in_background).
    Finished: an entry with `origin.kind == "task-notification"` naming `<task-id>…</task-id>`, or, for a
    subagent, `"finished": true` in its `subagents/agent-<id>.meta.json`.
    """
    started: dict[str, str] = {}
    finished: set[str] = set()
    for entry in entries:
        result = entry.get("toolUseResult")
        if isinstance(result, dict):
            if result.get("status") == "async_launched" and isinstance(result.get("agentId"), str):
                started[result["agentId"]] = "agent"
            if isinstance(result.get("backgroundTaskId"), str) and result["backgroundTaskId"]:
                started[result["backgroundTaskId"]] = "shell"
        origin = entry.get("origin")
        if isinstance(origin, dict) and origin.get("kind") == "task-notification":
            finished.update(TASK_ID.findall(json.dumps(entry.get("message", ""), ensure_ascii=False)))
    pending = {task: kind for task, kind in started.items() if task not in finished}
    if subagents_dir is not None:
        for task, kind in list(pending.items()):
            meta = subagents_dir / f"agent-{task}.meta.json"
            if kind == "agent" and meta.is_file():
                try:
                    if json.loads(meta.read_text(encoding="utf-8")).get("finished") is True:
                        del pending[task]
                except (OSError, ValueError, AttributeError):
                    pass
    return pending


def claude_version_warning(version_text: str) -> str | None:
    """A warning when the installed Claude Code isn't the version this backend's log parsing was checked on."""
    match = re.search(r"\d+\.\d+\.\d+", version_text or "")
    if match and match.group(0) == VERIFIED_CLAUDE_VERSION:
        return None
    found = match.group(0) if match else "unknown"
    return (f"Claude Code {found} differs from {VERIFIED_CLAUDE_VERSION}, the version the hcom backend's session-log "
            "parsing (background tasks, token totals) was checked on; rerun those checks before relying on it")


def _read_jsonl(path: Path) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue  # a line still being written
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def _last_cost_state(projects: Path, session: str) -> dict | None:
    record = None
    for path in projects.glob(f"*/{session}.jsonl"):
        for entry in _read_jsonl(path):
            if entry.get("type") == "cost-state":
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
