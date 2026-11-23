from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any

# Claude Code's own wording (2.1.330): "You've hit your <limit name> · resets <time>", "You're out of usage …".
USAGE_LIMIT_PATTERN = re.compile(
    r"hit your [^\n]{0,40}limit|out of usage|usage limit|limit reached|limit will reset|resets at \d",
    re.IGNORECASE,
)


class BackendError(RuntimeError):
    pass


def run(cmd: list[str], timeout: float | None = 120, check: bool = True,
        env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Run a command; `env` adds to (doesn't replace) the current environment."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, **env} if env else None)
    except FileNotFoundError as exc:
        raise BackendError(f"{cmd[0]} is not installed or not on PATH") from exc
    if check and proc.returncode != 0:
        raise BackendError(f"{' '.join(cmd[:3])} … failed ({proc.returncode}): {proc.stderr.strip()[:500]}")
    return proc


def parse_json(text: str) -> Any:
    """Parse JSON output, tolerating log lines before the JSON object."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        if start == -1:
            raise BackendError(f"expected JSON output, got: {text[:200]}")
        return json.loads(text[start:])

