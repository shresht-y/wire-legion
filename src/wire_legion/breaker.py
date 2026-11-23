"""Circuit breaker: stop a loop that is burning iterations without getting anywhere.

Thresholds follow frankbria/ralph-claude-code (no progress 3x, same error 5x), plus a token budget.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class IterationResult:
    head_commit: str | None
    failed_checks: list[str] = field(default_factory=list)
    tokens: int = 0
    timed_out: bool = False


@dataclass
class BreakerConfig:
    no_progress_threshold: int = 3
    same_error_threshold: int = 5
    token_budget: int = 150_000_000


class CircuitBreaker:
    def __init__(self, config: BreakerConfig, start_commit: str | None = None):
        self.config = config
        self._last_commit = start_commit
        self._no_progress = 0
        self._last_error: tuple[str, ...] | None = None
        self._same_error = 0
        self.tokens_used = 0

    def record(self, result: IterationResult) -> str | None:
        """Record one finished iteration. Returns why the breaker tripped, or None to keep going."""
        self.tokens_used += max(result.tokens, 0)

        if result.timed_out or result.head_commit is None or result.head_commit == self._last_commit:
            self._no_progress += 1
        else:
            self._no_progress = 0
        self._last_commit = result.head_commit or self._last_commit

        signature = tuple(sorted(result.failed_checks))
        if signature and signature == self._last_error:
            self._same_error += 1
        else:
            self._same_error = 1 if signature else 0
        self._last_error = signature or None

        if self.tokens_used > self.config.token_budget:
            return f"token budget exceeded ({self.tokens_used} > {self.config.token_budget})"
        if self._no_progress >= self.config.no_progress_threshold:
            return f"no new commit in {self._no_progress} iterations"
        if self._same_error >= self.config.same_error_threshold:
            return f"same failing checks {self._same_error} times: {', '.join(signature)}"
        return None
