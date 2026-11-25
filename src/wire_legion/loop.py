"""The loop driver: runs one Ralph loop for one task spec.

Control flow lives here, in code, never in the model. Each iteration is a fresh Claude Code
process; state carries over only through files in <worktree>/.legion/ (synced to the task dir).
The driver decides continue / done / stuck / paused, runs the checks itself, and trips the
circuit breaker when iterations stop making progress.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Callable

from wire_legion.backends import AgentBackend, WaitResult
from wire_legion.breaker import BreakerConfig, CircuitBreaker, IterationResult
from wire_legion.checks import exclude_from_git, git_common_dir, git_head, run_checks
from wire_legion.guardrails import CONTROL_DIR, PRAETORIUM_LOOPS, write_settings
from wire_legion.paths import loops_dir
from wire_legion.spec import TaskSpec

PROGRESS_TAIL_LINES = 200
VALID_STATES = ("continue", "done", "stuck")
COMMITTING_LOOPS = ("build", "test", "vault", "retro")
LIVE_FILE = "live.json"  # <task_dir>/live.json: what a running loop is doing now; removed when it finishes


class Outcome(str, Enum):
    DONE = "done"
    STUCK = "stuck"
    BLOCKED = "blocked"
    PAUSED = "paused"
    CAP_REACHED = "cap_reached"


@dataclass
class LoopReport:
    outcome: Outcome
    reason: str
    iterations: int
    tokens: int
    started: str
    ended: str = ""
    status: dict = field(default_factory=dict)


@dataclass
class LoopDriver:
    spec: TaskSpec
    task_dir: Path
    worktree: Path
    backend: AgentBackend
    breaker_config: BreakerConfig | None = None
    is_paused: Callable[[], bool] = lambda: False
    checks_runner: Callable[..., list[str]] = run_checks
    head_commit: Callable[[Path], str | None] = git_head
    sleep: Callable[[float], None] = time.sleep
    usage_limit_wait_s: int = 3600  # when the reset time is unknown
    max_usage_waits: int = 6  # limit hits in a row, without a finished iteration in between, before pausing
    max_usage_wait_s: int = 8 * 24 * 3600  # longest single wait; long enough for the weekly limit
    usage_reset_margin_s: int = 120  # start again this long after the reset
    five_hour_start_limit: float = 95.0  # don't start an iteration with the 5-hour window this full (percent)
    clock: Callable[[], float] = time.time
    tool_cap: int = 150
    linux_sandbox: bool | None = None

    @property
    def control(self) -> Path:
        return self.worktree / CONTROL_DIR

    # ---------- setup ----------

    def prepare(self) -> Path:
        self.task_dir.mkdir(parents=True, exist_ok=True)
        self.control.mkdir(parents=True, exist_ok=True)
        exclude_from_git(self.worktree, f"/{CONTROL_DIR}/")
        if self.spec.loop in PRAETORIUM_LOOPS:
            exclude_from_git(self.worktree, "/.praetorium/")  # Praetorium's lock and event log in the vault
        (self.control / "spec.json").write_text(json.dumps(self.spec.to_dict(), indent=2), encoding="utf-8")
        saved_progress = self.task_dir / "progress.md"
        progress = self.control / "progress.md"
        if saved_progress.exists():  # resuming, possibly on another machine
            shutil.copyfile(saved_progress, progress)
        elif not progress.exists():
            progress.write_text(f"# Progress: {self.spec.project} #{self.spec.issue} ({self.spec.loop})\n", encoding="utf-8")
        git_dir = git_common_dir(self.worktree)
        settings = write_settings(
            self.spec, self.worktree, self.task_dir / "settings.json",
            linux_sandbox=self.linux_sandbox, tool_cap=self.tool_cap,
            extra_write=[git_dir] if git_dir else None,
        )
        self._write_prompt()
        return settings

    def _write_prompt(self) -> None:
        shared = (loops_dir() / "_shared.md").read_text(encoding="utf-8")
        template = (loops_dir() / f"{self.spec.loop}.md").read_text(encoding="utf-8")
        progress_lines = (self.control / "progress.md").read_text(encoding="utf-8").splitlines()
        tail = "\n".join(progress_lines[-PROGRESS_TAIL_LINES:])
        checks_log = self.control / "checks.log"
        prompt = "\n\n".join([
            shared,
            template,
            "## Your task spec\n```json\n" + json.dumps(self.spec.to_dict(), indent=2) + "\n```",
            "## Progress so far (from .legion/progress.md)\n" + tail,
            ("## Last check results (from .legion/checks.log)\n" + checks_log.read_text(encoding="utf-8")[-4000:])
            if checks_log.exists() else "",
        ])
        (self.control / "prompt.md").write_text(prompt, encoding="utf-8")

    # ---------- the loop ----------

    def run(self) -> LoopReport:
        settings = self.prepare()
        config = self.breaker_config or BreakerConfig(token_budget=self.spec.token_budget)
        if self.spec.loop not in COMMITTING_LOOPS:
            config.no_progress_threshold = 10**9  # verify/plan/research don't commit, so commits can't measure progress
        breaker = CircuitBreaker(config, start_commit=self.head_commit(self.worktree))
        report = LoopReport(Outcome.CAP_REACHED, "max_iterations reached", 0, 0, _now())
        self._run_started = self.clock()
        self._live("starting", 0, breaker)
        usage_waits = 0
        i = 0
        while i < self.spec.max_iterations:
            if self.is_paused():
                return self._finish(report, Outcome.PAUSED, "pause requested", breaker)
            ahead = self._usage_wait_before_start()
            if ahead is not None:
                wait_s, resets_at, window = ahead
                self._log({"iteration": i + 1, "event": "usage_wait", "window": window, "wait_s": wait_s,
                           "resets_at": resets_at})
                self._live("usage_wait", i + 1, breaker, window=window, wait_until=self.clock() + wait_s)
                if not self._wait(wait_s):
                    return self._finish(report, Outcome.PAUSED, "pause requested", breaker)
            i += 1
            self._live("running", i, breaker, iteration_started=self.clock())
            self._reset_iteration_files()
            self._write_prompt()
            agent = self.backend.start(
                name_hint=f"{self.spec.loop}-{self.spec.project}-{self.spec.issue or 'x'}-{i}",
                workdir=self.worktree,
                prompt=(
                    f"You are a Wire Legion {self.spec.loop} agent, iteration {i} of {self.spec.max_iterations}. "
                    f"Read {CONTROL_DIR}/prompt.md and follow it exactly."
                ),
                settings_path=settings,
            )
            try:
                waited = self.backend.wait(agent, self.spec.iteration_timeout_min * 60)
            finally:
                self.backend.stop(agent)
            # After stop: Claude Code writes its full usage totals (side calls and subagents included) on exit.
            tokens = self.backend.tokens(agent)

            if waited == WaitResult.USAGE_LIMIT:
                usage_waits += 1
                i -= 1  # the plan's usage limit isn't the task's fault; retry this iteration after the reset
                wait_s, resets_at = self._usage_limit_wait()
                self._log({"iteration": i + 1, "event": "usage_limit", "wait_s": wait_s, "resets_at": resets_at})
                self._live("usage_wait", i + 1, breaker, window="usage_limit", wait_until=self.clock() + wait_s)
                if usage_waits > self.max_usage_waits:
                    return self._finish(report, Outcome.PAUSED, "usage limit still hit after waiting", breaker)
                if not self._wait(wait_s):
                    return self._finish(report, Outcome.PAUSED, "pause requested", breaker)
                continue
            usage_waits = 0
            if waited == WaitResult.BLOCKED:
                report.iterations = i
                return self._finish(report, Outcome.BLOCKED, "agent is waiting on a prompt", breaker)

            status = self._read_status()
            failed = self.checks_runner(self.spec.checks, self.worktree, log_path=self.control / "checks.log")
            head = self.head_commit(self.worktree)
            trip = breaker.record(IterationResult(head, failed, tokens, timed_out=waited == WaitResult.TIMEOUT))
            self._merge_acceptance(status)
            report.iterations, report.status = i, status
            self._log({"iteration": i, "wait": waited.value, "state": status["state"], "summary": status.get("summary", ""),
                       "failed_checks": failed, "head": head, "tokens": tokens, "trip": trip})

            if status["state"] == "stuck":
                return self._finish(report, Outcome.STUCK, status.get("summary") or "agent reported stuck", breaker)
            if status["state"] == "done":
                if not failed and self.spec.all_acceptance_pass():
                    return self._finish(report, Outcome.DONE, status.get("summary", "done"), breaker)
                self._driver_note(failed)
            if trip:
                return self._finish(report, Outcome.STUCK, f"circuit breaker: {trip}", breaker)
        return self._finish(report, Outcome.CAP_REACHED, "max_iterations reached", breaker)

    # ---------- helpers ----------

    def _reset_iteration_files(self) -> None:
        for name in ("status.json", "toolcount"):
            (self.control / name).unlink(missing_ok=True)

    # ---------- the Claude plan's usage limits ----------
    # The status-line command (guardrails/hooks/rate_limits.py) saves the plan's windows to .legion/ratelimits.json:
    # {"seen_at": ..., "five_hour": {"used_percentage": 0-100, "resets_at": epoch s}, "seven_day": {...}}.

    def _rate_limits(self) -> dict:
        try:
            data = json.loads((self.control / "ratelimits.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        windows = {}
        for name in ("five_hour", "seven_day"):
            window = data.get(name) if isinstance(data, dict) else None
            if (isinstance(window, dict) and isinstance(window.get("resets_at"), (int, float))
                    and window["resets_at"] > self.clock()):  # a window whose reset has passed tells us nothing
                used = window.get("used_percentage")
                windows[name] = (float(used) if isinstance(used, (int, float)) else 0.0, float(window["resets_at"]))
        return windows

    def _until(self, resets_at: float) -> int:
        wait = resets_at + self.usage_reset_margin_s - self.clock()
        return int(min(max(wait, 60), self.max_usage_wait_s))

    def _usage_limit_wait(self) -> tuple[int, float | None]:
        """How long to wait after the agent hit a usage limit: until the full window resets."""
        windows = self._rate_limits()
        full = [resets for used, resets in windows.values() if used >= 99]
        if full:
            resets_at = max(full)  # if both are full, the later reset is the one that matters
        elif "five_hour" in windows:
            resets_at = windows["five_hour"][1]  # the last reading predates the final request; assume the 5-hour one
        else:
            return self.usage_limit_wait_s, None
        return self._until(resets_at), resets_at

    def _usage_wait_before_start(self) -> tuple[int, float, str] | None:
        """Don't start an iteration that would run straight into a limit."""
        windows = self._rate_limits()
        for name, threshold in (("seven_day", 100.0), ("five_hour", self.five_hour_start_limit)):
            if name in windows and windows[name][0] >= threshold:
                return self._until(windows[name][1]), windows[name][1], name
        return None

    def _wait(self, seconds: float) -> bool:
        """Sleep in short steps so `legion pause` still works during a long wait. False if paused."""
        remaining = seconds
        while remaining > 0:
            step = min(remaining, 60)
            self.sleep(step)
            remaining -= step
            if remaining > 0 and self.is_paused():
                return False
        return True

    def _read_status(self) -> dict:
        path = self.control / "status.json"
        try:
            status = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"state": "continue", "summary": "no valid status.json written"}
        if not isinstance(status, dict) or status.get("state") not in VALID_STATES:
            return {"state": "continue", "summary": f"invalid status.json: {str(status)[:200]}"}
        return status

    def _merge_acceptance(self, status: dict) -> None:
        reported = {a.get("name"): a.get("passes") for a in status.get("acceptance", []) if isinstance(a, dict)}
        for item in self.spec.acceptance:
            if isinstance(reported.get(item["name"]), bool):
                item["passes"] = reported[item["name"]]

    def _driver_note(self, failed: list[str]) -> None:
        missing = [a["name"] for a in self.spec.acceptance if not a.get("passes")]
        lines = ["", f"### Driver note ({_now()})", "You reported done, but the driver did not accept it:"]
        if failed:
            lines.append(f"- failing checks: {', '.join(failed)} (see .legion/checks.log)")
        if missing:
            lines.append(f"- acceptance not passing: {', '.join(missing)}")
        with (self.control / "progress.md").open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")

    def _live(self, state: str, iteration: int, breaker: CircuitBreaker, **extra) -> None:
        """Record what this loop is doing right now, for `legion status`. Never stops the loop if it fails."""
        record = {
            "pid": os.getpid(), "host": socket.gethostname(), "worktree": str(self.worktree),
            "loop": self.spec.loop, "state": state, "iteration": iteration,
            "max_iterations": self.spec.max_iterations, "run_started": self._run_started,
            "tokens": breaker.tokens_used, "token_budget": breaker.config.token_budget,
            "updated_at": self.clock(), **extra,
        }
        tmp = self.task_dir / (LIVE_FILE + ".tmp")
        try:
            tmp.write_text(json.dumps(record), encoding="utf-8")
            os.replace(tmp, self.task_dir / LIVE_FILE)
        except OSError:
            pass

    def _log(self, entry: dict) -> None:
        entry = {"at": _now(), **entry}
        with (self.task_dir / "iterations.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    def _finish(self, report: LoopReport, outcome: Outcome, reason: str, breaker: CircuitBreaker) -> LoopReport:
        report.outcome, report.reason, report.tokens, report.ended = outcome, reason, breaker.tokens_used, _now()
        for name in ("progress.md", "status.json", "checks.log"):
            src = self.control / name
            if src.exists():
                shutil.copyfile(src, self.task_dir / name)
        (self.task_dir / "spec.json").write_text(json.dumps(self.spec.to_dict(), indent=2), encoding="utf-8")
        (self.task_dir / "report.json").write_text(
            json.dumps({**report.__dict__, "outcome": outcome.value, "worktree": str(self.worktree)}, indent=2),
            encoding="utf-8")
        (self.task_dir / LIVE_FILE).unlink(missing_ok=True)
        return report


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
