"""PreToolUse hook (Bash): blocks commands that permission-rule globs can't reliably catch.

Reads the hook JSON on stdin; prints a deny decision on stdout, or nothing to fall through
to the normal permission rules. Standard library only, so it runs under any Python 3.11+.
"""

from __future__ import annotations

import fnmatch
import json
import re
import shlex
import sys
from pathlib import Path

RULES: list[tuple[str, str]] = [
    (r"\bgit\s+push\b[^|;&]*\b(main|master)\b", "pushing to main/master is not allowed; push your legion/<issue> branch"),
    (r"\bgit\s+push\b[^|;&]*(\s--force\b|\s-f\b|\s--force-with-lease\b)", "force-push is not allowed"),
    (r"--no-verify\b", "skipping git hooks (--no-verify) is not allowed"),
    (r"\bgh\s+pr\s+merge\b", "only the human merges pull requests"),
    (r"\bgh\s+(repo\s+(delete|edit|archive)|release|api|auth|secret|ssh-key)\b", "that gh command is outside a legionnaire's job"),
    (r"\bgit\s+config\s+--(global|system)\b", "changing global git config is not allowed"),
    (r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba|z)?sh\b", "piping downloads into a shell is not allowed"),
    (r"\brm\s+-[a-zA-Z]*[rR][a-zA-Z]*\s+(/|~|\$HOME|\.\.)(\s|/?$)", "recursive delete outside the worktree is not allowed"),
    (r"\bsudo\b", "sudo is not allowed"),
    (r"\bchmod\s+-R\s+777\b", "chmod -R 777 is not allowed"),
]

PUSH = re.compile(r"\bgit\s+push\b([^|;&]*)")
PUSH_OPTS_WITH_VALUE = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}


def push_outside_legion(command: str) -> str | None:
    """Agents push only legion/* branches. Returns the first push target that isn't one.

    Catches what permission globs can't: `legion/1-x:develop`, `HEAD:release`, `--all`, deleting another branch.
    A bare `git push` or `git push origin HEAD` pushes the worktree's own legion/<issue> branch.
    """
    for match in PUSH.finditer(command):
        try:
            tokens = shlex.split(match.group(1), posix=True)
        except ValueError:
            tokens = match.group(1).split()
        positional, skip = [], False
        for token in tokens:
            if skip:
                skip = False
            elif token in ("--all", "--mirror", "--branches"):
                return token
            elif token in PUSH_OPTS_WITH_VALUE:
                skip = True
            elif not token.startswith("-"):
                positional.append(token)
        for refspec in positional[1:]:  # the first is the remote
            target = refspec.lstrip("+").split(":", 1)[-1].removeprefix("refs/heads/")
            if target != "HEAD" and not target.startswith("legion/"):
                return refspec
    return None


# Redirects (>) and tee into protected paths are already covered by Claude Code's Edit deny rules.
MUTATING = re.compile(r"\b(sed\s+-i|perl\s+-[a-z]*i|rm|mv|cp|truncate|git\s+rm|git\s+mv|git\s+checkout\s+--|git\s+restore)\b")


def deny(reason: str) -> None:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"Wire Legion guardrail: {reason}. If you need this, write status.json with state \"stuck\" and explain why.",
        }
    }))
    sys.exit(0)


def protected_patterns(cwd: str) -> list[str]:
    spec = Path(cwd) / ".legion" / "spec.json"
    try:
        return list(json.loads(spec.read_text(encoding="utf-8")).get("protected_paths", []))
    except (OSError, ValueError):
        return []


def touches_protected(command: str, patterns: list[str]) -> str | None:
    if not patterns or not MUTATING.search(command):
        return None
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        tokens = command.split()
    for token in tokens:
        candidate = token.lstrip("./").strip("'\"")
        for pattern in patterns:
            prefix = pattern.split("*")[0].rstrip("/")
            if fnmatch.fnmatch(candidate, pattern) or (prefix and (candidate == prefix or candidate.startswith(prefix + "/"))):
                return token
    return None


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    if payload.get("tool_name") not in ("Bash", "PowerShell"):
        return
    command = str(payload.get("tool_input", {}).get("command", ""))
    for pattern, reason in RULES:
        if re.search(pattern, command):
            deny(reason)
    target = push_outside_legion(command)
    if target:
        deny(f"pushing {target} is not allowed; push only your legion/<issue> branch")
    hit = touches_protected(command, protected_patterns(payload.get("cwd", ".")))
    if hit:
        deny(f"{hit} is a protected path for this task (tests and config belong to the test loop or the human)")


if __name__ == "__main__":
    main()
