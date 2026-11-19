from __future__ import annotations

import json
import re
import subprocess
from typing import Any

USAGE_LIMIT_PATTERN = re.compile(r"usage limit|limit reached|limit will reset|resets at \d", re.IGNORECASE)


class BackendError(RuntimeError):
    pass


def run(cmd: list[str], timeout: float | None = 120, check: bool = True) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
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


def sum_token_fields(data: Any) -> int:
    """Best-effort token count: sums input/output/cache token fields anywhere in a JSON tree."""
    total = 0
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, int) and key.endswith("tokens") and key != "total_tokens":
                total += value
            elif isinstance(value, (dict, list)):
                total += sum_token_fields(value)
    elif isinstance(data, list):
        for item in data:
            total += sum_token_fields(item)
    return total
