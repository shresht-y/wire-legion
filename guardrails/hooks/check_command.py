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

# `git push` is checked on the parsed command (see push_problem), not with regexes over the raw text, so a push
# mentioned inside a quoted message is not mistaken for one.
RULES: list[tuple[str, str]] = [
    (r"--no-verify\b", "skipping git hooks (--no-verify) is not allowed"),
    (r"\bgh\s+pr\s+merge\b", "only the human merges pull requests"),
    (r"\bgh\s+(repo\s+(delete|edit|archive)|release|api|auth|secret|ssh-key)\b", "that gh command is outside a legionnaire's job"),
    (r"\bgit\s+config\s+--(global|system)\b", "changing global git config is not allowed"),
    (r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba|z)?sh\b", "piping downloads into a shell is not allowed"),
    (r"\brm\s+-[a-zA-Z]*[rR][a-zA-Z]*\s+(/|~|\$HOME|\.\.)(\s|/?$)", "recursive delete outside the worktree is not allowed"),
    (r"\bsudo\b", "sudo is not allowed"),
    (r"\bchmod\s+-R\s+777\b", "chmod -R 777 is not allowed"),
]

PUSH_TEXT = re.compile(r"\bgit\b.*\bpush\b", re.S)  # also `git -C dir push`
PUSH_OPTS_WITH_VALUE = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
GIT_OPTS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
FORCE_OPTS = ("--force", "--force-with-lease", "--force-if-includes")
# Commands that run another command from their arguments. A push through one of them is refused: the hook can't
# see its real arguments, and the sandbox gives network only to a `git push` that is the whole command.
RUNNERS = {"bash", "sh", "zsh", "dash", "fish", "eval", "xargs", "env", "timeout", "nohup", "nice", "command",
           "exec", "time", "stdbuf", "watch", "su", "script"}
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
PUSH_ALONE = ("run `git push -u origin legion/<issue>` as a command of its own: chained with other commands "
              "(&&, ;, |) or run through another command, it runs inside the sandbox, which has no network")


def split_commands(command: str) -> list[list[str]] | None:
    """The simple commands in a shell command line, as token lists, with redirections dropped.

    Quoted text stays one token, so `hcom send -- 'git push failed'` is one `hcom` command. None if unparseable.
    """
    lexer = shlex.shlex(command, posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    commands: list[list[str]] = [[]]
    skip_next = False
    for token in tokens:
        if skip_next:
            skip_next = False
            continue
        if token and set(token) <= set("();|&\n"):  # &&, ||, ;, |, &, ( and ): a new command starts
            commands.append([])
            continue
        if token and set(token) <= set("<>&"):  # a redirection: drop it, its target, and a file descriptor before it
            if commands[-1] and commands[-1][-1].isdigit():
                commands[-1].pop()
            skip_next = True
            continue
        if token.startswith("`"):  # command substitution with backticks
            commands.append([])
            token = token[1:]
        closes = token.endswith("`")
        token = token.rstrip("`")
        if token:
            commands[-1].append(token)
        if closes:
            commands.append([])
    return [c for c in commands if c]


def push_args(tokens: list[str]) -> list[str] | None:
    """The arguments after `push` if this simple command is `git … push …`, else None."""
    while tokens and ASSIGNMENT.match(tokens[0]):  # FOO=1 git push
        tokens = tokens[1:]
    if not tokens or tokens[0] != "git":
        return None
    i = 1
    while i < len(tokens) and tokens[i].startswith("-"):
        i += 2 if tokens[i] in GIT_OPTS_WITH_VALUE else 1
    if i < len(tokens) and tokens[i] == "push":
        return tokens[i + 1:]
    return None


def push_outside_legion(args: list[str]) -> str | None:
    """Agents push only legion/* branches. Returns the first push target that isn't one.

    Catches what permission globs can't: `legion/1-x:develop`, `HEAD:release`, `--all`, deleting another branch.
    A bare `git push` or `git push origin HEAD` pushes the worktree's own legion/<issue> branch.
    """
    positional, skip = [], False
    for token in args:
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


def is_force(args: list[str]) -> bool:
    for token in args:
        if token.startswith(FORCE_OPTS):
            return True
        if token.startswith("-") and not token.startswith("--") and "f" in token[1:]:  # -f, -uf
            return True
        if token.startswith("+"):  # +refspec forces that ref
            return True
    return False


def push_problem(command: str) -> str | None:
    """Why this command's `git push` must not run, or None (also when it has no push)."""
    if not PUSH_TEXT.search(command):
        return None
    commands = split_commands(command)
    if commands is None:
        return PUSH_ALONE
    pushes = [args for args in map(push_args, commands) if args is not None]
    for tokens in commands:
        if tokens[0] in RUNNERS and any(PUSH_TEXT.search(t) or t == "push" for t in tokens[1:]):
            return PUSH_ALONE
    if not pushes:
        return None  # `git push` only appears inside quoted text, e.g. a message
    for args in pushes:
        if is_force(args):
            return "force-push is not allowed"
        target = push_outside_legion(args)
        if target:
            return f"pushing {target} is not allowed; push only your legion/<issue> branch"
    if len(commands) > 1:
        return PUSH_ALONE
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
    problem = push_problem(command)
    if problem:
        deny(problem)
    hit = touches_protected(command, protected_patterns(payload.get("cwd", ".")))
    if hit:
        deny(f"{hit} is a protected path for this task (tests and config belong to the test loop or the human)")


if __name__ == "__main__":
    main()
