"""Agent backends: how a loop starts, waits for, measures and stops one Claude Code process."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol


class WaitResult(str, Enum):
    IDLE = "idle"  # the agent finished its turn
    BLOCKED = "blocked"  # the agent is waiting on a permission or question prompt
    TIMEOUT = "timeout"  # the iteration ran past its time limit
    USAGE_LIMIT = "usage_limit"  # the Claude plan's usage limit was hit


@dataclass
class AgentHandle:
    name: str
    extra: dict | None = None


class AgentBackend(Protocol):
    def start(self, *, name_hint: str, workdir: Path, prompt: str, settings_path: Path) -> AgentHandle: ...

    def wait(self, agent: AgentHandle, timeout_s: int) -> WaitResult: ...

    def tokens(self, agent: AgentHandle) -> int: ...

    def stop(self, agent: AgentHandle) -> None: ...


def get_backend(name: str, **options) -> AgentBackend:
    if name == "hcom":
        from wire_legion.backends.hcom import HcomBackend

        return HcomBackend(**options)
    if name == "herdr":
        from wire_legion.backends.herdr import HerdrBackend

        return HerdrBackend(**options)
    raise ValueError(f"unknown backend {name!r} (expected hcom or herdr)")
