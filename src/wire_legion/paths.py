"""Where Wire Legion finds its bundled data (loops, templates, guardrails) and the user's config."""

from __future__ import annotations

import os
from pathlib import Path

_PKG = Path(__file__).resolve().parent


def data_dir() -> Path:
    """Bundled data: `wire_legion/_data` in an installed wheel, the repo root when run from source."""
    installed = _PKG / "_data"
    if installed.is_dir():
        return installed
    return _PKG.parents[1]


def loops_dir() -> Path:
    return data_dir() / "loops"


def templates_dir() -> Path:
    return data_dir() / "templates"


def guardrails_dir() -> Path:
    return data_dir() / "guardrails"


def config_dir(explicit: str | os.PathLike | None = None) -> Path:
    """The private wire-legion-config checkout: --config, then $LEGION_CONFIG, then ~/wire-legion-config."""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("LEGION_CONFIG")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / "wire-legion-config").resolve()
