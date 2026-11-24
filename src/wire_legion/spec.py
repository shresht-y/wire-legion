"""Task specs: what a supervisor hands a loop agent."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from wire_legion.platforms import PLATFORMS

LOOP_TYPES = ("build", "test", "verify", "plan", "research", "vault", "retro")


class SpecError(ValueError):
    """A spec.json that a loop must not run."""


@dataclass
class TaskSpec:
    loop: str
    project: str
    goal: str
    issue: int | None = None
    # Where the task's legion/<issue> branch starts and where its PR goes: projects.toml's base_branch
    # (or default_branch). Never the release branch of a project that has a separate development branch.
    base_branch: str = "main"
    # The OS the project's code builds, tests and runs on; only a worker on that platform runs the task.
    platform: str = "linux"
    acceptance: list[dict] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    protected_paths: list[str] = field(default_factory=list)
    context: list[str] = field(default_factory=list)
    max_iterations: int = 8
    iteration_timeout_min: int = 25
    # Per loop, counting every token that uses the Claude plan's limits (cache reads included; they are ~99%).
    # A full 25-minute iteration is ~30M; 150M is ~5 of them. See guardrails/caps.toml.
    token_budget: int = 150_000_000

    @classmethod
    def from_dict(cls, data: dict) -> "TaskSpec":
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise SpecError(f"unknown spec fields: {', '.join(unknown)}")
        missing = [name for name in ("loop", "project", "goal") if not data.get(name)]
        if missing:
            raise SpecError(f"missing required spec fields: {', '.join(missing)}")
        spec = cls(**data)
        spec.validate()
        return spec

    @classmethod
    def load(cls, path: str | Path) -> "TaskSpec":
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise SpecError(f"{path}: not valid JSON ({exc})") from exc
        if not isinstance(data, dict):
            raise SpecError(f"{path}: spec must be a JSON object")
        return cls.from_dict(data)

    def validate(self) -> None:
        errors: list[str] = []
        if self.loop not in LOOP_TYPES:
            errors.append(f"loop must be one of {', '.join(LOOP_TYPES)}, got {self.loop!r}")
        if not re.fullmatch(r"[A-Za-z0-9._/-]+", self.base_branch or "") or self.base_branch.startswith("legion/"):
            errors.append(f"base_branch must be a branch name outside legion/, got {self.base_branch!r}")
        if self.platform not in PLATFORMS:
            errors.append(f"platform must be one of {', '.join(PLATFORMS)}, got {self.platform!r}")
        for i, item in enumerate(self.acceptance):
            if not isinstance(item, dict) or not item.get("name"):
                errors.append(f"acceptance[{i}] needs a name")
            elif not isinstance(item.get("passes", False), bool):
                errors.append(f"acceptance[{i}].passes must be true or false")
        if self.loop in ("build", "test") and not self.checks:
            errors.append(f"a {self.loop} loop needs at least one check command (backpressure)")
        if self.loop == "build" and not self.acceptance:
            errors.append("a build loop needs acceptance criteria")
        for name in ("max_iterations", "iteration_timeout_min", "token_budget"):
            if getattr(self, name) <= 0:
                errors.append(f"{name} must be positive")
        if errors:
            raise SpecError("; ".join(errors))

    def to_dict(self) -> dict:
        return asdict(self)

    def all_acceptance_pass(self) -> bool:
        return all(item.get("passes") is True for item in self.acceptance)
