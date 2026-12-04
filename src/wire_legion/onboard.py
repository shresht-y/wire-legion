"""`legion onboard <owner/repo>`: set up any GitHub repo for the legion, the same way every time.

It reads the repo through `gh` (no clone needed), drafts its `projects.toml` entry from what it finds
(the stack's checks and test paths), then plans the generic setup:

- the `projects.toml` entry (an existing entry is kept as is; edit it by hand and re-run),
- the labels in `labels.toml`,
- the `legion-guard` workflow on the base branch, through a pull request the owner merges,
- branch protection on the base and release branches where GitHub allows it (public repos, or GitHub Pro),
- the repo's legion issues on the shared Projects board,
- and the steps only the owner can take.

The base branch is where legion branches start and where their PRs go. It is the default branch unless the
project has a separate development branch (`develop`, `dev`, `development`): that becomes the base, and the
default branch is the release branch, which the legion never targets.

Nothing changes without `--apply`. Re-running it is safe: finished steps show as `ok`.
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
import textwrap
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from wire_legion.paths import data_dir
from wire_legion.platforms import PLATFORMS

GUARD_PATH = ".github/workflows/legion-guard.yml"
GUARD_BRANCH_PREFIX = "onboard/"  # not legion/: the guard's own path check skips it
APPROVAL_LABEL = "human-approved-guardrails"
LEGION_GIT_AUTHOR = "Wire Legion"  # the agents' git user.name (docs/host-setup.md)
BOARD_TITLE = "Wire Legion"
BOARD_FIELD = "Stage"
BOARD_STAGES = ("Spec review", "Ready", "In progress", "Review", "Needs human", "Done")
DEV_BRANCHES = ("develop", "dev", "development")  # a project with one of these works there, not on its default

# runner(cmd, stdin) -> (returncode, stdout, stderr)
Runner = Callable[[list[str], "str | None"], "tuple[int, str, str]"]


class OnboardError(RuntimeError):
    pass


def subprocess_runner(cmd: list[str], stdin: str | None = None) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=120)
    except FileNotFoundError as exc:
        raise OnboardError(f"{cmd[0]} is not installed or not on PATH") from exc
    return proc.returncode, proc.stdout, proc.stderr


class Gh:
    """Thin wrapper over the `gh` CLI; tests pass a fake runner."""

    def __init__(self, runner: Runner = subprocess_runner):
        self.runner = runner

    def run(self, *args: str, stdin: str | None = None) -> tuple[int, str, str]:
        return self.runner(["gh", *args], stdin)

    def ok(self, *args: str, stdin: str | None = None) -> str:
        code, out, err = self.run(*args, stdin=stdin)
        if code != 0:
            raise OnboardError(f"gh {' '.join(args[:3])} … failed: {(err or out).strip()[:300]}")
        return out

    def api(self, path: str, method: str = "GET", body: dict | None = None) -> tuple[int, object]:
        """(HTTP status, parsed JSON or None). 200 on success; the status from gh's error otherwise."""
        args = ["api", path] if method == "GET" else ["api", "-X", method, path]
        if body is not None:
            args += ["--input", "-"]
        code, out, err = self.run(*args, stdin=json.dumps(body) if body is not None else None)
        try:
            data = json.loads(out) if out.strip() else None
        except ValueError:
            data = None
        if code == 0:
            return 200, data
        match = re.search(r"HTTP (\d{3})", err)
        return (int(match.group(1)) if match else 0), data


# ---------------------------------------------------------------- what the repo looks like


@dataclass
class RepoFacts:
    slug: str
    default_branch: str  # GitHub's default: the release branch when the project has a separate base
    base_branch: str = ""  # where legion branches start and their PRs go
    branches: list[str] = field(default_factory=list)
    private: bool = True
    archived: bool = False
    can_admin: bool = False
    empty: bool = False
    files: set[str] = field(default_factory=set)  # root files
    dirs: set[str] = field(default_factory=set)  # root folders
    texts: dict[str, str] = field(default_factory=dict)  # contents of manifests we read
    workflows: list[str] = field(default_factory=list)
    guard: tuple[str, str] | None = None  # (content, blob sha) of an existing legion-guard workflow
    open_onboard_pr: str | None = None
    protection: dict[str, str] = field(default_factory=dict)  # branch -> on | off | unavailable | unknown
    check_runs: list[str] = field(default_factory=list)
    labels: dict[str, tuple[str, str]] = field(default_factory=dict)  # name -> (colour, description)


MANIFESTS = ("Cargo.toml", "package.json", "pyproject.toml")


def _decode(blob: dict) -> str:
    return base64.b64decode(blob.get("content", "")).decode("utf-8", errors="replace")


def guess_base(default_branch: str, branches: list[str]) -> str:
    return next((b for b in DEV_BRANCHES if b in branches and b != default_branch), default_branch)


def gather(gh: Gh, slug: str, base: str | None = None) -> RepoFacts:
    """What onboard needs to know about the repo. `base`: the base branch if known; guessed otherwise."""
    status, meta = gh.api(f"repos/{slug}")
    if status != 200 or not isinstance(meta, dict):
        raise OnboardError(f"can't read {slug} with gh (HTTP {status}); check the name and `gh auth status`")
    perms = meta.get("permissions") or {}
    facts = RepoFacts(slug=slug, default_branch=meta.get("default_branch") or "main",
                      private=bool(meta.get("private")), archived=bool(meta.get("archived")),
                      can_admin=bool(perms.get("admin")))
    status, branches = gh.api(f"repos/{slug}/branches?per_page=100")
    facts.branches = [b["name"] for b in branches] if status == 200 and isinstance(branches, list) else []
    facts.base_branch = base or guess_base(facts.default_branch, facts.branches)
    if facts.branches and facts.base_branch not in facts.branches:
        raise OnboardError(f"{slug} has no branch {facts.base_branch!r} (branches: {', '.join(facts.branches)})")
    ref = f"?ref={facts.base_branch}"
    status, listing = gh.api(f"repos/{slug}/contents{ref}")
    if status != 200 or not isinstance(listing, list):
        facts.empty = True
        return facts
    for item in listing:
        (facts.dirs if item.get("type") == "dir" else facts.files).add(item["name"])
    for name in MANIFESTS:
        if name in facts.files:
            status, blob = gh.api(f"repos/{slug}/contents/{name}{ref}")
            if status == 200 and isinstance(blob, dict):
                facts.texts[name] = _decode(blob)
    status, wf = gh.api(f"repos/{slug}/contents/.github/workflows{ref}")
    if status == 200 and isinstance(wf, list):
        facts.workflows = sorted(item["name"] for item in wf)
    status, blob = gh.api(f"repos/{slug}/contents/{GUARD_PATH}{ref}")
    if status == 200 and isinstance(blob, dict):
        facts.guard = (_decode(blob), blob.get("sha", ""))
    status, pulls = gh.api(f"repos/{slug}/pulls?state=open&per_page=100")
    for pr in pulls if isinstance(pulls, list) else []:
        if ((pr.get("head") or {}).get("ref", "").startswith(GUARD_BRANCH_PREFIX)
                and (pr.get("base") or {}).get("ref") == facts.base_branch):
            facts.open_onboard_pr = pr.get("html_url")
    for branch in dict.fromkeys((facts.base_branch, facts.default_branch)):
        status, _ = gh.api(f"repos/{slug}/branches/{branch}/protection")
        facts.protection[branch] = {200: "on", 404: "off", 403: "unavailable"}.get(status, "unknown")
    if "off" in facts.protection.values():
        status, runs = gh.api(f"repos/{slug}/commits/{facts.base_branch}/check-runs?per_page=100")
        if status == 200 and isinstance(runs, dict):
            facts.check_runs = sorted({run["name"] for run in runs.get("check_runs", [])})
    code, out, _ = gh.run("label", "list", "-R", slug, "--limit", "1000", "--json", "name,color,description")
    if code == 0:
        facts.labels = {lab["name"]: (lab["color"].lower(), lab.get("description") or "") for lab in json.loads(out)}
    return facts


# ---------------------------------------------------------------- the draft projects.toml entry


@dataclass
class Detected:
    stacks: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    protected_paths: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _present(facts: RepoFacts, *names: str) -> list[str]:
    return [n for n in names if n in facts.files]


def detect(facts: RepoFacts) -> Detected:
    """Checks and protected paths from the repo's root manifests. A starting point for the owner to review."""
    d = Detected(protected_paths=[".github/**"])
    if "Cargo.toml" in facts.files:
        d.stacks.append("Rust")
        ws = " --workspace" if re.search(r"(?m)^\[workspace\]", facts.texts.get("Cargo.toml", "")) else ""
        locked = " --locked" if "Cargo.lock" in facts.files else ""
        d.checks += ["cargo fmt --all -- --check",
                     f"cargo clippy{ws} --all-targets{locked} -- -D warnings",
                     f"cargo test{ws}{locked}"]
        d.protected_paths += ["**/tests/**", *_present(facts, "Cargo.lock", "rust-toolchain.toml", "rust-toolchain",
                                                       "clippy.toml", ".clippy.toml", "rustfmt.toml", ".rustfmt.toml")]
        d.notes.append("Rust: inline #[cfg(test)] modules can't be path-protected; the verify loop flags test changes")
    if "pyproject.toml" in facts.files or "requirements.txt" in facts.files or "setup.py" in facts.files:
        d.stacks.append("Python")
        text = facts.texts.get("pyproject.toml", "")
        uv = "uv.lock" in facts.files or bool(re.search(r"(?m)^\[(tool\.uv|dependency-groups)\]", text))
        if "pytest" in text or "tests" in facts.dirs or _present(facts, "pytest.ini", "conftest.py"):
            d.checks.append("uv run pytest" if uv else "python -m pytest")
        if "ruff" in text or _present(facts, "ruff.toml", ".ruff.toml"):
            d.checks.append("uv run ruff check ." if uv else "ruff check .")
        if "tests" in facts.dirs:
            d.protected_paths.append("tests/**")
        d.protected_paths += ["**/conftest.py", *_present(facts, "uv.lock", "poetry.lock")]
    if "package.json" in facts.files:
        d.stacks.append("Node")
        try:
            scripts = json.loads(facts.texts.get("package.json", "{}")).get("scripts") or {}
        except ValueError:
            scripts = {}
            d.notes.append("package.json didn't parse; no Node checks drafted")
        lock_pm = {"pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "bun.lockb": "bun", "bun.lock": "bun",
                   "package-lock.json": "npm"}
        pm = next((lock_pm[f] for f in lock_pm if f in facts.files), "npm")
        test = scripts.get("test", "")
        if test and "no test specified" not in test:
            d.checks.append("bun run test" if pm == "bun" else f"{pm} test")
        d.checks += [f"{pm} run {s}" for s in ("lint", "typecheck", "type-check", "check-types") if s in scripts]
        d.protected_paths += ["**/*.test.*", "**/*.spec.*", "**/__tests__/**", *_present(facts, *lock_pm)]
    if "go.mod" in facts.files:
        d.stacks.append("Go")
        d.checks += ["go vet ./...", "go test ./..."]
        d.protected_paths += ["**/*_test.go", *_present(facts, "go.sum")]
    if facts.empty:
        d.notes.append("the repo is empty; add code, or pass --check, then re-run")
    elif not d.stacks:
        d.notes.append("no Rust, Python, Node or Go manifest at the repo root")
    if not d.checks:
        d.notes.append("no checks found: pass them with --check \"<command>\" (repeatable)")
    d.protected_paths = list(dict.fromkeys(d.protected_paths))
    return d


def project_key(slug: str) -> str:
    return slug.split("/", 1)[1]


def draft_entry(facts: RepoFacts, detected: Detected, checks_override: list[str] | None = None,
                platform: str = "linux") -> dict:
    name = project_key(facts.slug)
    return {"repo": facts.slug, "platform": platform,
            "default_branch": facts.default_branch, "base_branch": facts.base_branch,
            "checks": list(checks_override) if checks_override else detected.checks,
            "protected_paths": detected.protected_paths, "vault_hub": f"Projects/{name}.md"}


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # TOML basic strings take JSON's escapes


def render_entry(name: str, entry: dict, detected: Detected | None = None) -> str:
    key = name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else _toml_str(name)
    lines = [f"[projects.{key}]"]
    if detected and detected.stacks:
        lines.insert(0, f"# Drafted by `legion onboard` ({', '.join(detected.stacks)}); review the checks and paths.")
    for k, v in entry.items():
        if isinstance(v, list):
            items = "".join(f"  {_toml_str(x)},\n" for x in v)
            lines.append(f"{k} = [\n{items}]" if v else f"{k} = []")
        else:
            lines.append(f"{k} = {_toml_str(str(v))}")
    return "\n".join(lines) + "\n"


def load_projects(cfg: Path) -> dict:
    path = cfg / "projects.toml"
    if not path.exists():
        return {}
    return tomllib.loads(path.read_text(encoding="utf-8")).get("projects", {})


def find_project(projects: dict, slug: str) -> tuple[str, dict] | None:
    for name, entry in projects.items():
        if str(entry.get("repo", "")).lower() == slug.lower():
            return name, entry
    return None


def load_labels(cfg: Path) -> dict[str, dict]:
    """labels.toml from the config repo; the bundled example otherwise."""
    for path in (cfg / "labels.toml", data_dir() / "examples" / "wire-legion-config" / "labels.toml"):
        if path.exists():
            return tomllib.loads(path.read_text(encoding="utf-8")).get("labels", {})
    raise OnboardError("no labels.toml in the config repo or the bundled example")


# ---------------------------------------------------------------- the guard workflow

# Runs on the GitHub runner (python3, standard library). Reads the changed files from argv[1].
GUARD_PATHS_SCRIPT = r'''
import json, os, re, sys

def glob_re(pattern):
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")

patterns = [glob_re(p) for p in json.loads(os.environ["PROTECTED"])]
with open(sys.argv[1], encoding="utf-8") as fh:
    changed = [line.strip() for line in fh if line.strip()]
hits = [path for path in changed if any(p.match(path) for p in patterns)]
for path in hits:
    print(f"protected: {path}")
if hits:
    print("::error::This legion PR changes protected paths. The owner must review it and add the "
          "'human-approved-guardrails' label for it to pass.")
    sys.exit(1)
print(f"ok: {len(changed)} changed files, none protected")
'''.strip("\n")

# Flags commits by the legion's git identity that reached the default branch without a merged PR.
GUARD_PUSH_SCRIPT = r'''
import json, os, subprocess, sys, time

repo, author, branch = os.environ["REPO"], os.environ["LEGION_AUTHOR"], os.environ["BRANCH"]
commits = json.loads(os.environ.get("COMMITS") or "[]")

def merged_prs(sha):
    out = subprocess.run(["gh", "api", f"repos/{repo}/commits/{sha}/pulls",
                          "--jq", "[.[] | select(.merged_at != null)] | length"],
                         capture_output=True, text=True, check=True).stdout.strip()
    return int(out or 0)

bad = []
for c in commits:
    if author not in (c["author"]["name"], c["committer"]["name"]):
        continue
    for attempt in range(3):  # GitHub links a merge's commits to its PR a few seconds late
        if merged_prs(c["id"]):
            break
        time.sleep(20)
    else:
        bad.append(c)
if not bad:
    print("ok: no legion commits outside a merged PR")
    sys.exit(0)
body = f"Commits by the legion reached {branch} without a merged pull request:\n\n" + "\n".join(
    f"- {c['id'][:12]} {c['message'].splitlines()[0]}" for c in bad)
subprocess.run(["gh", "issue", "create", "-R", repo, "--title", f"Legion commits pushed straight to {branch}",
                "--label", "legion:needs-human", "--body", body], check=False)
print("::error::" + body.replace("\n", " "))
sys.exit(1)
'''.strip("\n")

GUARD_TEMPLATE = """\
# Managed by `legion onboard` (Wire Legion). Re-run it to update this file; edits here are overwritten.
# GitHub Free has no branch protection or CODEOWNERS on private repos, so this workflow is the server-side check.
name: legion-guard
on:
  pull_request_target:
    types: [opened, synchronize, reopened, labeled, unlabeled]
  push:
    branches: [@BRANCHES@]
permissions:
  contents: read
  pull-requests: read
  issues: write
jobs:
  protected-paths:
    # Legion PRs (legion/* branches) may not change protected paths unless the owner adds the
    # human-approved-guardrails label. pull_request_target runs this file from the base branch, so a PR
    # can't edit the check it is judged by; it never checks out the PR's code, only lists its files.
    if: >-
      github.event_name == 'pull_request_target' &&
      startsWith(github.head_ref, 'legion/') &&
      !contains(github.event.pull_request.labels.*.name, 'human-approved-guardrails')
    runs-on: ubuntu-latest
    steps:
      - name: Fail if protected paths changed
        env:
          GH_TOKEN: ${{ github.token }}
          REPO: ${{ github.repository }}
          PR: ${{ github.event.pull_request.number }}
          PROTECTED: '@PROTECTED@'
        run: |
          gh api "repos/$REPO/pulls/$PR/files" --paginate --jq '.[].filename' > "$RUNNER_TEMP/changed.txt"
          python3 - "$RUNNER_TEMP/changed.txt" <<'PY'
@PATHS_SCRIPT@
          PY
  direct-push:
    # The legion commits as "Wire Legion"; those commits may reach @BRANCHES@ only through merged PRs.
    if: github.event_name == 'push'
    runs-on: ubuntu-latest
    steps:
      - name: Flag legion commits pushed straight to ${{ github.ref_name }}
        env:
          GH_TOKEN: ${{ github.token }}
          REPO: ${{ github.repository }}
          BRANCH: ${{ github.ref_name }}
          COMMITS: ${{ toJSON(github.event.commits) }}
          LEGION_AUTHOR: @AUTHOR@
        run: |
          python3 - <<'PY'
@PUSH_SCRIPT@
          PY
"""


def guard_workflow(branches: list[str], protected_paths: list[str]) -> str:
    """The workflow for a repo whose legion work lands on `branches` (the base, then the release branch).
    Every branch gets the same file, so a release merge carries it over unchanged."""
    protected = json.dumps(protected_paths).replace("'", "''")  # YAML single-quoted string
    return (GUARD_TEMPLATE.replace("@BRANCHES@", ", ".join(dict.fromkeys(branches)))
            .replace("@PROTECTED@", protected)
            .replace("@AUTHOR@", LEGION_GIT_AUTHOR)
            .replace("@PATHS_SCRIPT@", textwrap.indent(GUARD_PATHS_SCRIPT, " " * 10))
            .replace("@PUSH_SCRIPT@", textwrap.indent(GUARD_PUSH_SCRIPT, " " * 10)))


def protection_body(check_runs: list[str]) -> dict:
    # enforce_admins: the legion's token acts as the owner's account, so an admin bypass would be its bypass too.
    return {"required_status_checks": {"strict": False, "contexts": check_runs} if check_runs else None,
            "enforce_admins": True,
            "required_pull_request_reviews": {"required_approving_review_count": 0},
            "restrictions": None, "allow_force_pushes": False, "allow_deletions": False}


# ---------------------------------------------------------------- the board


@dataclass
class BoardFacts:
    scope_missing: bool = False
    number: int | None = None
    has_field: bool = False
    on_board: set[str] = field(default_factory=set)  # issue URLs already on the board
    to_add: list[str] = field(default_factory=list)


def gather_board(gh: Gh, slug: str, labels: dict[str, dict], title: str = BOARD_TITLE) -> BoardFacts:
    b = BoardFacts()
    code, out, err = gh.run("project", "list", "--owner", "@me", "--format", "json", "--limit", "200")
    if code != 0:
        if "scope" in (err + out):
            b.scope_missing = True
            return b
        raise OnboardError(f"gh project list failed: {err.strip()[:300]}")
    project = next((p for p in json.loads(out).get("projects", []) if p.get("title") == title), None)
    if project:
        b.number = project["number"]
        fields_ = json.loads(gh.ok("project", "field-list", str(b.number), "--owner", "@me", "--format", "json",
                                   "--limit", "100"))
        b.has_field = any(f.get("name") == BOARD_FIELD for f in fields_.get("fields", []))
        items = json.loads(gh.ok("project", "item-list", str(b.number), "--owner", "@me", "--format", "json",
                                 "--limit", "1000"))
        b.on_board = {(i.get("content") or {}).get("url", "") for i in items.get("items", [])}
    urls: list[str] = []
    for name in labels:
        if not name.startswith("legion:") or name == "legion:pause-all":
            continue
        out = gh.ok("issue", "list", "-R", slug, "--label", name, "--state", "open", "--json", "url", "--limit", "500")
        urls += [i["url"] for i in json.loads(out)]
    b.to_add = [u for u in dict.fromkeys(urls) if u not in b.on_board]
    return b


# ---------------------------------------------------------------- the plan


@dataclass
class Step:
    status: str  # ok: already done | do: --apply does it | you: only the owner can | info
    text: str
    action: Callable[[], str | None] | None = None


@dataclass
class Plan:
    name: str
    entry: dict
    entry_text: str
    new_entry: bool
    steps: list[Step]
    blocked: str | None = None  # why --apply must not run


def build_plan(gh: Gh, cfg: Path, slug: str, checks_override: list[str] | None = None,
               board_title: str = BOARD_TITLE, base_override: str | None = None,
               platform_override: str | None = None) -> Plan:
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", slug):
        raise OnboardError(f"expected owner/repo, got {slug!r}")
    if platform_override and platform_override not in PLATFORMS:
        raise OnboardError(f"--platform must be one of {', '.join(PLATFORMS)}, got {platform_override!r}")
    existing = find_project(load_projects(cfg), slug)
    if existing:  # the entry wins: its base_branch, or its default_branch for entries written before base_branch
        facts = gather(gh, slug, existing[1].get("base_branch") or existing[1].get("default_branch"))
    else:
        facts = gather(gh, slug, base_override)
    detected = detect(facts)
    if existing:
        name, entry = existing
        entry_text = render_entry(name, entry)
    else:
        name = project_key(slug)
        entry = draft_entry(facts, detected, checks_override, platform_override or "linux")
        entry_text = render_entry(name, entry, detected)
    platform = entry.get("platform", "linux")
    branch = facts.base_branch
    release = entry.get("default_branch") or facts.default_branch
    protected = list(entry.get("protected_paths", []))
    steps: list[Step] = []
    blocked = None
    if facts.archived:
        blocked = f"{slug} is archived"
    elif not facts.can_admin:
        blocked = f"you need admin access to {slug} to set up labels and protection"

    # 1. projects.toml
    steps.append(Step("info", f"its loops run on a {platform} worker, where its code can be built, tested and run"
                              + ("" if "platform" in entry else " (no platform in the entry: linux)")))
    if branch != release:
        steps.append(Step("info", f"legion branches start from {branch} and their PRs go to {branch}; "
                                  f"{release} is the release branch, which the legion never targets"))
    if existing:
        steps.append(Step("ok", f"projects.toml has [projects.{name}]; edit it there to change checks or paths"))
        dev = guess_base(release, facts.branches)
        if "base_branch" not in entry and dev != release:
            steps.append(Step("info", f"the entry has no base_branch, so the legion works on {release}; if {dev} is "
                                      f"the development branch, add base_branch = \"{dev}\" and re-run"))
    elif not entry["checks"]:
        blocked = blocked or "no checks: pass --check \"<command>\" (repeatable)"
        steps.append(Step("do", f"add [projects.{name}] to projects.toml (needs checks first)"))
    else:
        def write_entry() -> str:
            path = cfg / "projects.toml"
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            sep = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
            path.write_text(text + sep + entry_text, encoding="utf-8")
            return f"wrote [projects.{name}] to {path}"
        steps.append(Step("do", f"add [projects.{name}] to projects.toml (draft below)", write_entry))
    for note in ([] if existing else detected.notes):
        steps.append(Step("info", note))

    # 2. labels
    labels = load_labels(cfg)
    for label, spec in labels.items():
        want = (str(spec["color"]).lower(), spec.get("description", ""))
        have = facts.labels.get(label)
        if have == want:
            continue
        verb = "create" if have is None else "update"

        def make_label(label=label, spec=spec) -> str:
            gh.ok("label", "create", label, "-R", slug, "--color", str(spec["color"]),
                  "--description", spec.get("description", ""), "--force")
            return f"label {label}"
        steps.append(Step("do", f"{verb} label {label}", make_label))
    if all(facts.labels.get(lab) == (str(s["color"]).lower(), s.get("description", "")) for lab, s in labels.items()):
        steps.append(Step("ok", f"all {len(labels)} legion labels present"))

    # 3. guard workflow, by pull request
    guard = guard_workflow([branch, release], protected)
    if facts.empty:
        steps.append(Step("info", "the repo is empty: the guard workflow is added once it has a first commit"))
    elif facts.guard and facts.guard[0] == guard:
        steps.append(Step("ok", f"{GUARD_PATH} is up to date"))
    elif facts.open_onboard_pr:
        steps.append(Step("you", f"merge or close the open onboarding PR first: {facts.open_onboard_pr}"))
    else:
        verb = "update" if facts.guard else "add"

        def open_guard_pr() -> str:
            status, ref = gh.api(f"repos/{slug}/git/ref/heads/{branch}")
            if status != 200 or not isinstance(ref, dict):
                raise OnboardError(f"can't read {branch} of {slug} (HTTP {status})")
            head = f"{GUARD_BRANCH_PREFIX}legion-guard-{ref['object']['sha'][:7]}"
            status, _ = gh.api(f"repos/{slug}/git/refs", "POST",
                               {"ref": f"refs/heads/{head}", "sha": ref["object"]["sha"]})
            if status not in (200, 201):
                raise OnboardError(f"can't create branch {head} (HTTP {status})")
            body = {"message": f"legion-guard: {verb} the Wire Legion guard workflow", "branch": head,
                    "content": base64.b64encode(guard.encode("utf-8")).decode("ascii")}
            if facts.guard:
                body["sha"] = facts.guard[1]
            status, _ = gh.api(f"repos/{slug}/contents/{GUARD_PATH}", "PUT", body)
            if status not in (200, 201):
                raise OnboardError(f"can't write {GUARD_PATH} on {head} (HTTP {status})")
            status, pr = gh.api(f"repos/{slug}/pulls", "POST", {
                "title": "Add the Wire Legion guard workflow" if verb == "add" else "Update the Wire Legion guard workflow",
                "head": head, "base": branch, "body": PR_BODY})
            if status not in (200, 201) or not isinstance(pr, dict):
                raise OnboardError(f"can't open the pull request (HTTP {status})")
            return f"opened {pr.get('html_url')}; merge it to turn the guard on"
        steps.append(Step("do", f"{verb} {GUARD_PATH} on {branch} through a pull request you merge", open_guard_pr))
    if branch != release and not facts.empty:
        steps.append(Step("info", f"the guard reaches {release} with your next release merge from {branch}"))

    # 4. branch protection where GitHub allows it: the base branch and the release branch
    for target, state in facts.protection.items():
        if state == "on":
            steps.append(Step("ok", f"{target} already has branch protection (left as it is)"))
        elif state == "off":
            checks_note = (f"requiring {', '.join(facts.check_runs)}" if facts.check_runs
                           else "no CI checks to require yet")

            def protect(target=target) -> str:
                status, _ = gh.api(f"repos/{slug}/branches/{target}/protection", "PUT",
                                   protection_body(facts.check_runs))
                if status != 200:
                    raise OnboardError(f"branch protection on {target} failed (HTTP {status})")
                return f"protected {target}"
            steps.append(Step("do", f"protect {target}: PRs only, no force-push or deletion, admins included; "
                                    f"{checks_note}", protect))
    if "unavailable" in facts.protection.values():
        steps.append(Step("info", "no branch protection: GitHub Free doesn't offer it on private repos. "
                                  "The guard workflow and the agents' deny rules stand in for it"))

    # 5. CI
    others = [w for w in facts.workflows if w != Path(GUARD_PATH).name]
    if not facts.empty:
        if others:
            steps.append(Step("ok", f"CI workflows on {branch}: {', '.join(others)}"))
        else:
            steps.append(Step("you", f"add CI on {branch} that runs the project's checks; legion PRs go there, "
                                     "and CI is one of the four review signals"))

    # 6. the board
    board = gather_board(gh, slug, labels, board_title)
    if board.scope_missing:
        steps.append(Step("you", "let gh manage Projects: `gh auth refresh -s project`, then re-run"))
    else:
        number = board.number
        if number is None:
            def create_board() -> str:
                nonlocal number
                out = gh.ok("project", "create", "--owner", "@me", "--title", board_title, "--format", "json")
                number = json.loads(out)["number"]
                return f"created board {board_title!r} (#{number})"
            steps.append(Step("do", f"create the Projects board {board_title!r}", create_board))
        else:
            steps.append(Step("ok", f"board {board_title!r} exists (#{number})"))
        if not board.has_field:
            def add_field() -> str:
                gh.ok("project", "field-create", str(number), "--owner", "@me", "--name", BOARD_FIELD,
                      "--data-type", "SINGLE_SELECT", "--single-select-options", ",".join(BOARD_STAGES))
                return f"added the {BOARD_FIELD} field"
            steps.append(Step("do", f"add a {BOARD_FIELD} field ({' > '.join(BOARD_STAGES)})", add_field))
            steps.append(Step("you", f"on the board, group the view by {BOARD_FIELD} (once)"))
        if board.to_add:
            def add_items() -> str:
                for url in board.to_add:
                    gh.ok("project", "item-add", str(number), "--owner", "@me", "--url", url)
                return f"added {len(board.to_add)} issues to the board"
            steps.append(Step("do", f"add {len(board.to_add)} legion-labelled issues to the board", add_items))

    # 7. what only the owner can do (gh can't check these)
    steps += [
        Step("you", f"give the legion's fine-grained token access to {slug} "
                    "(GitHub > Settings > Developer settings > Fine-grained tokens)"),
        Step("you", f"add {slug} to the PR review bot (Greptile: app.greptile.com > Repositories), "
                    "unless it already covers all repos"),
        Step("you", f"on each {platform} worker: gh repo clone {slug} ~/legion/repos/{name}"),
        # Claude Code asks once per repository whether to trust it; a loop's worktree inherits its clone's answer,
        # but an agent can't answer the prompt itself, and the launch is blocked (Task 2f gate, G5).
        Step("you", f"on each {platform} worker: run claude once in ~/legion/repos/{name}, choose "
                    "\"Yes, I trust this folder\", then exit"),
    ]
    return Plan(name=name, entry=entry, entry_text=entry_text, new_entry=not existing, steps=steps, blocked=blocked)


PR_BODY = """\
Adds the Wire Legion guard workflow, set up by `legion onboard`.

- **protected-paths:** a PR from a `legion/*` branch fails if it changes this project's protected paths
  (tests, CI, lockfiles and toolchain files, as listed in the legion's `projects.toml`), until the owner
  reviews it and adds the `human-approved-guardrails` label. It runs from the base branch
  (`pull_request_target`) and never checks out the PR's code.
- **direct-push:** a push to a branch the legion's work lands on that carries commits by the legion's git
  identity ("Wire Legion") without a merged PR fails and opens a `legion:needs-human` issue.

This stands in for branch protection and CODEOWNERS, which GitHub Free doesn't offer on private repos.
"""


def render_plan(plan: Plan, slug: str, applying: bool = False) -> str:
    marks = {"ok": "  ok   ", "do": "  do   ", "you": "  you  ", "info": "  note "}
    lines = [f"legion onboard {slug}  (project: {plan.name})", ""]
    lines += [marks[s.status] + s.text for s in plan.steps]
    if plan.new_entry:
        lines += ["", "Draft projects.toml entry:", "", textwrap.indent(plan.entry_text.rstrip(), "    ")]
    lines.append("")
    if plan.blocked:
        lines.append(f"Can't apply: {plan.blocked}.")
    elif any(s.status == "do" for s in plan.steps):
        if not applying:
            lines.append("Nothing changed. Review the plan, then run again with --apply.")
    else:
        lines.append("Nothing to do: the automatic setup is complete. The `you` steps are listed above.")
    return "\n".join(lines)


def apply_plan(plan: Plan) -> list[str]:
    """Runs the `do` steps in order; stops at the first failure (re-running picks up where it stopped)."""
    if plan.blocked:
        raise OnboardError(plan.blocked)
    done = []
    for step in plan.steps:
        if step.status == "do" and step.action:
            done.append(step.action() or step.text)
    return done
