"""Platform workers: a project's loops run on a worker whose OS matches the project's `platform`.

A Windows desktop app can't be built or tested on Linux (and the reverse), so each project names its platform
in `projects.toml`, each task spec carries it, and a host refuses tasks for another platform.
"""

from __future__ import annotations

import sys

PLATFORMS = ("linux", "windows", "macos")

# The terminal hcom launches agents into. herdr has no Windows build; zellij runs natively there (0.44+) and
# hcom has a preset for it.
DEFAULT_TERMINAL = {"linux": "herdr", "windows": "zellij", "macos": "default"}


def host_platform(name: str | None = None) -> str:
    name = name or sys.platform
    if name.startswith("win"):
        return "windows"
    if name == "darwin":
        return "macos"
    return "linux"


def default_terminal(platform: str | None = None) -> str:
    return DEFAULT_TERMINAL[platform or host_platform()]


def wrong_host(task_platform: str, host: str | None = None) -> str | None:
    """Why this host must not run a task for `task_platform`, or None if it may."""
    here = host or host_platform()
    if task_platform != here:
        return (f"this task is for a {task_platform} worker and this host is {here}: "
                f"its code can only be built, tested and run on {task_platform}")
    return None
