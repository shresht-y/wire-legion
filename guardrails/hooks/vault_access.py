"""PreToolUse hook: legionnaires reach the knowledge vault only through Praetorium (`prae`).

Praetorium checks each write against the vault's rules, takes leases and records who changed what; a direct file
edit skips all of that, and a direct read misses what the engine knows. So, for every legionnaire, this denies:
- the file tools (Read, Edit, Write, MultiEdit, NotebookEdit, Glob, Grep, LS) on a path inside a vault;
- the Obsidian MCP server's tools (`mcp__vault__*`);
- a shell command (Bash or PowerShell) that names a path inside a vault in any spelling (either slash style,
  Git Bash's /c/..., WSL's /mnt/c/..., from ~ or $HOME), names the `PRAETORIUM_VAULT` variable, or runs with its
  working folder inside a vault.
A shell command that runs `prae` or `praetorium` is allowed: it goes through the engine.

Usage: vault_access.py <vault path>...   (with no paths, only the MCP rule applies)
Reads the hook JSON on stdin; prints a deny decision on stdout, or nothing to fall through to the permission rules.
If the check itself fails, it denies: a guardrail that crashes must not let the call through.
Standard library only, so it runs under any Python 3.11+.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_command import split_commands  # noqa: E402  (a sibling hook; standard library only)

FILE_TOOLS = {"Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Glob", "Grep", "LS"}
PATH_FIELDS = ("file_path", "notebook_path", "path")
SEARCH_TOOLS = {"Glob", "Grep", "LS"}  # without a path, these search the working folder
SHELL_TOOLS = {"Bash", "PowerShell"}
MCP_PREFIXES = ("mcp__vault__",)  # the Obsidian vault's MCP server (MCPVault), which edits files directly
PRAETORIUM = {"prae", "praetorium"}
VARIABLE = "praetorium_vault"
HOME_PREFIXES = ("~", "$home", "${home}", "%userprofile%", "$env:userprofile")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
SEPARATORS = re.compile(r"&&|\|\||[;|&\n]")
HELP = ("The knowledge vault is read and written only through Praetorium: `prae search \"<words>\"` finds bullets "
        "and `prae read \"<note>\"` reads a note or a section (the vault loop also has `prae append` and "
        "`prae supersede`)")


def fold(text: str) -> str:
    """A path as text, comparable across spellings: forward slashes, no repeats, no trailing slash, case folded."""
    return re.sub(r"/+", "/", text.replace("\\", "/")).casefold().rstrip("/")


def spellings(vault: Path, home: Path) -> set[str]:
    """Every way a command line is likely to write the vault's path, folded."""
    out = {fold(str(vault))}
    win = PureWindowsPath(str(vault))
    if len(win.drive) == 2:  # C:
        rest = "/".join(win.parts[1:])
        drive = win.drive[0]
        out |= {fold(f"/{drive}/{rest}"), fold(f"/mnt/{drive}/{rest}")}
    if fold(str(vault)).startswith(fold(str(home)) + "/"):
        rel = fold(str(vault))[len(fold(str(home))) + 1:]
        out |= {f"{prefix}/{rel}" for prefix in HOME_PREFIXES}
    return out


class Fence:
    def __init__(self, vaults: list[Path], home: Path) -> None:
        self.vaults: list[str] = []
        names: set[str] = set()
        for vault in vaults:
            for form in {vault, vault.resolve()}:
                self.vaults.append(fold(str(form)))
                names |= spellings(form, home)
        # A spelling counts where it ends: `.../DevVault` and `.../DevVault/x` are the vault, `.../DevVault2` isn't.
        self.pattern = (re.compile("|".join(re.escape(n) + r"(?![\w.-])" for n in sorted(names, key=len, reverse=True)))
                        if names else None)
        self.home = home

    def contains(self, path: Path) -> bool:
        text = fold(str(path))
        return any(text == v or text.startswith(v + "/") for v in self.vaults)

    def resolves_inside(self, token: str, cwd: Path) -> bool:
        """The token, read as a path from the working folder (`../vault/x.md`), lands inside a vault."""
        token = token.strip("'\"")
        if not token or token.startswith("-") or "\x00" in token:
            return False
        if token.startswith("~"):
            token = str(self.home) + token[1:]
        try:
            return self.contains((cwd / token).resolve())
        except (OSError, ValueError, RuntimeError):
            return False

    def names(self, text: str) -> bool:
        return bool(self.pattern and self.pattern.search(fold(text)))

    def token_problem(self, token: str, cwd: Path) -> str | None:
        if VARIABLE in token.casefold():
            return "it uses the PRAETORIUM_VAULT variable"
        for part in (token, *token.split("=", 1)[1:]):  # --file=../vault/x
            if self.names(part) or self.resolves_inside(part, cwd):
                return f"it names a path inside the vault ({token})"
        return None


def program(tokens: list[str]) -> str:
    while tokens and ASSIGNMENT.match(tokens[0]):  # FOO=1 prae …
        tokens = tokens[1:]
    if not tokens:
        return ""
    name = re.split(r"[\\/]", tokens[0])[-1].casefold()
    return name.removesuffix(".exe")


def shell_problem(command: str, cwd: Path, fence: Fence) -> str | None:
    # The raw text first, split roughly at command separators: the parsed tokens below follow bash's quoting, where
    # an unquoted backslash is an escape, so `C:\Users\…` only shows as written here (and PowerShell keeps it).
    for segment in SEPARATORS.split(command):
        if program(segment.split()) not in PRAETORIUM and fence.names(segment):
            return "it names a path inside the vault"
    commands = split_commands(command)
    if commands is None:  # unparseable: check the raw text, with no exemption for prae
        if VARIABLE in command.casefold():
            return "it uses the PRAETORIUM_VAULT variable"
        return "it names a path inside the vault" if fence.names(command) else None
    for tokens in commands:
        through_praetorium = program(tokens) in PRAETORIUM
        if not through_praetorium and fence.contains(cwd):
            return "it runs inside the vault"
        for token in tokens:
            # A prae command's own arguments are fine; text it would run first ($(…), `…`) is not.
            if through_praetorium and "$(" not in token and "`" not in token:
                continue
            problem = fence.token_problem(token, cwd)
            if problem:
                return problem
    return None


def problem(payload: dict, fence: Fence) -> str | None:
    """Why this tool call must not run, or None."""
    tool = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    cwd = Path(str(payload.get("cwd") or "."))
    if tool.startswith(MCP_PREFIXES):
        return f"{tool} edits the vault's files directly"
    if tool in SHELL_TOOLS:
        reason = shell_problem(str(tool_input.get("command", "")), cwd, fence)
        return f"this command is denied: {reason}" if reason else None
    if tool in FILE_TOOLS:
        fields = (*PATH_FIELDS, "pattern") if tool == "Glob" else PATH_FIELDS  # a Glob pattern may be absolute
        paths = [str(tool_input[f]) for f in fields if isinstance(tool_input.get(f), str) and tool_input[f]]
        if tool in SEARCH_TOOLS and not tool_input.get("path"):
            paths.append(str(cwd))
        for path in paths:
            if fence.names(path) or fence.resolves_inside(path, cwd):
                return f"{tool} on {path} is denied: it is inside the vault"
    return None


def deny(reason: str) -> None:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"Wire Legion guardrail: {reason}. {HELP}. If you need "
                                        "something they can't do, write status.json with state \"stuck\" and "
                                        "explain why.",
        }
    }))
    sys.exit(0)


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    try:
        fence = Fence([Path(a).expanduser() for a in sys.argv[1:] if a.strip()], Path.home())
        reason = problem(payload, fence)
    except Exception as exc:  # fail closed
        reason = f"the vault guardrail could not check this call ({type(exc).__name__}: {exc})"
    if reason:
        deny(reason)


if __name__ == "__main__":
    main()
