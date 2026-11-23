"""The loop driver: runs one Ralph loop for one task spec.

Control flow lives here, in code, never in the model. Each iteration is a fresh Claude Code
process; state carries over only through files in <worktree>/.legion/ (synced to the task dir).
The driver decides continue / done / stuck / paused, runs the checks itself, and trips the
circuit breaker when iterations stop making progress.
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Callable

from wire_legion.backends import AgentBackend, WaitResult
from wire_legion.breaker import BreakerConfig, CircuitBreaker, IterationResult
from wire_legion.checks import exclude_from_git, git_head, run_checks
from wire_legion.guardrails import CONTROL_DIR, write_settings
from wire_legion.paths import loops_dir
from wire_legion.spec import TaskSpec

PROGRESS_TAIL_LINES = 200
VALID_STATES = ("continue", "done", "stuck")
COMMITTING_LOOPS = ("build", "test", "vault", "retro")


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
    usage_limit_wait_s: int = 3600
    max_usage_waits: int = 6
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
        (self.control / "spec.json").write_text(json.dumps(self.spec.to_dict(), indent=2), encoding="utf-8")
        saved_progress = self.task_dir / "progress.md"
        progress = self.control / "progress.md"
        if saved_progress.exists():  # resuming, possibly on another machine
            shutil.copyfile(saved_progress, progress)
        elif not progress.exists():
            progress.write_text(f"# Progress: {self.spec.project} #{self.spec.issue} ({self.spec.loop})\n", encoding="utf-8")
        settings = write_settings(
            self.spec, self.worktree, self.task_dir / "settings.json",
            linux_sandbox=self.linux_sandbox, tool_cap=self.tool_cap,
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
        usage_waits = 0
        i = 0
        while i < self.spec.max_iterations:
            if self.is_paused():
                return self._finish(report, Outcome.PAUSED, "pause requested", breaker)
            i += 1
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
                i -= 1  # the plan's usage limit isn't the task's fault; retry this iteration
                self._log({"iteration": i + 1, "event": "usage_limit", "wait_s": self.usage_limit_wait_s})
                if usage_waits > self.max_usage_waits:
                    return self._finish(report, Outcome.PAUSED, "usage limit still hit after waiting", breaker)
                self.sleep(self.usage_limit_wait_s)
                continue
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
        (self.task_dir / "report.json").write_text(json.dumps({**report.__dict__, "outcome": outcome.value}, indent=2),
                                                   encoding="utf-8")
        return report


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
