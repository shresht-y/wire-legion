"""`legion onboard` against a fake `gh` that keeps a small repo's state."""

import base64
import json
import re
import subprocess
import sys
import textwrap
import tomllib

import pytest

from wire_legion import onboard
from wire_legion.cli import main
from wire_legion.onboard import (GUARD_PATH, GUARD_PATHS_SCRIPT, GUARD_PUSH_SCRIPT, Gh, OnboardError, RepoFacts,
                                 apply_plan, build_plan, detect, guard_workflow, render_entry, render_plan)

SLUG = "someone/widget"
CARGO_WS = '[workspace]\nmembers = ["crates/*"]\n'


def b64(text):
    return base64.b64encode(text.encode()).decode()


class FakeGh:
    """Answers the gh commands onboard uses; mutations change the state, so a re-run sees them."""

    def __init__(self, files=None, protection=403, project_scope=False, admin=True, issues=None, workflows=None,
                 extra_branches=()):
        self.files = files if files is not None else {"Cargo.toml": CARGO_WS, "Cargo.lock": "", "clippy.toml": ""}
        self.dirs = {"crates"}
        self.workflows = workflows or []
        self.protection = protection
        self.project_scope = project_scope
        self.admin = admin
        self.labels = {"bug": ("d73a4a", "Something isn't working")}
        self.issues = issues or {}
        self.pulls = []
        self.branches = {"main": "abc1234def", **{b: "fed4321cba" for b in extra_branches}}
        self.protected = {}
        self.projects = []
        self.fields = []
        self.items = []
        self.calls = []

    def mutations(self):
        return [c for c, _ in self.calls if ("-X" in c) or c[1:3] in (["label", "create"],)
                or c[1:3] in (["project", "create"], ["project", "item-add"], ["project", "field-create"])]

    @staticmethod
    def missing():
        return 1, '{"message":"Not Found"}', "gh: Not Found (HTTP 404)"

    def __call__(self, cmd, stdin=None):
        self.calls.append((cmd, stdin))
        args = cmd[1:]
        if args[0] == "api":
            rest = args[1:]
            method = "GET"
            if rest[0] == "-X":
                method, rest = rest[1], rest[2:]
            return self.api(method, rest[0], json.loads(stdin) if stdin else None)
        if args[:2] == ["label", "list"]:
            return 0, json.dumps([{"name": n, "color": c.upper(), "description": d} for n, (c, d) in self.labels.items()]), ""
        if args[:2] == ["label", "create"]:
            self.labels[args[2]] = (args[args.index("--color") + 1].lower(), args[args.index("--description") + 1])
            return 0, "", ""
        if args[:2] == ["issue", "list"]:
            return 0, json.dumps([{"url": u} for u in self.issues.get(args[args.index("--label") + 1], [])]), ""
        if args[0] == "project":
            if not self.project_scope:
                return 1, "", "error: your authentication token is missing required scopes [read:project]"
            sub = args[1]
            if sub == "list":
                return 0, json.dumps({"projects": self.projects}), ""
            if sub == "create":
                self.projects.append({"number": 7, "title": args[args.index("--title") + 1]})
                return 0, json.dumps({"number": 7}), ""
            if sub == "field-list":
                return 0, json.dumps({"fields": self.fields}), ""
            if sub == "field-create":
                self.fields.append({"name": args[args.index("--name") + 1]})
                return 0, "{}", ""
            if sub == "item-list":
                return 0, json.dumps({"items": [{"content": {"url": u}} for u in self.items]}), ""
            if sub == "item-add":
                self.items.append(args[args.index("--url") + 1])
                return 0, "{}", ""
        raise AssertionError(f"unexpected gh call: {cmd}")

    def api(self, method, path, body):
        base = f"repos/{SLUG}"
        if method == "GET":
            if path == base:
                return 0, json.dumps({"default_branch": "main", "private": True, "archived": False,
                                      "permissions": {"admin": self.admin}}), ""
            if path == f"{base}/branches?per_page=100":
                return 0, json.dumps([{"name": b} for b in self.branches]), ""
            ref = re.search(r"\?ref=([\w./-]+)$", path)
            if ref and ref.group(1) not in self.branches:
                return self.missing()
            path = re.sub(r"\?ref=[\w./-]+$", "?ref=main", path)  # every branch has the same files here
            if path == f"{base}/contents?ref=main":
                if not self.files:
                    return 1, '{"message":"This repository is empty."}', "gh: This repository is empty. (HTTP 404)"
                return 0, json.dumps([{"type": "file", "name": n} for n in self.files if "/" not in n]
                                     + [{"type": "dir", "name": d} for d in sorted(self.dirs)]), ""
            if path == f"{base}/contents/.github/workflows?ref=main":
                names = self.workflows + (["legion-guard.yml"] if GUARD_PATH in self.files else [])
                return (0, json.dumps([{"name": n} for n in names]), "") if names else self.missing()
            m = re.fullmatch(re.escape(base) + r"/contents/(.+)\?ref=main", path)
            if m:
                if m.group(1) not in self.files:
                    return self.missing()
                return 0, json.dumps({"content": b64(self.files[m.group(1)]), "sha": "blob1"}), ""
            if path.startswith(f"{base}/pulls?"):
                return 0, json.dumps(self.pulls), ""
            m = re.fullmatch(re.escape(base) + r"/branches/(.+)/protection", path)
            if m:
                if self.protection == 403:
                    return 1, "{}", "gh: Upgrade to GitHub Pro or make this repository public. (HTTP 403)"
                return (0, "{}", "") if self.protection == 200 or m.group(1) in self.protected else self.missing()
            if re.match(re.escape(base) + r"/commits/[\w./-]+/check-runs", path):
                return 0, json.dumps({"check_runs": [{"name": "test"}, {"name": "lint"}]}), ""
            m = re.fullmatch(re.escape(base) + r"/git/ref/heads/(.+)", path)
            if m:
                return 0, json.dumps({"object": {"sha": self.branches[m.group(1)]}}), ""
        if method == "POST" and path == f"{base}/git/refs":
            self.branches[body["ref"].removeprefix("refs/heads/")] = body["sha"]
            return 0, "{}", ""
        if method == "PUT" and path == f"{base}/contents/{GUARD_PATH}":
            assert body["branch"] in self.branches
            self.pending_guard = base64.b64decode(body["content"]).decode()
            return 0, "{}", ""
        if method == "POST" and path == f"{base}/pulls":
            self.pulls.append({"head": {"ref": body["head"]}, "base": {"ref": body["base"]},
                               "html_url": "https://github.com/x/pull/1"})
            return 0, json.dumps({"html_url": "https://github.com/x/pull/1"}), ""
        m = re.fullmatch(re.escape(base) + r"/branches/(.+)/protection", path)
        if method == "PUT" and m:
            self.protection_body = body
            self.protected[m.group(1)] = body
            return 0, "{}", ""
        raise AssertionError(f"unexpected api call: {method} {path}")

    def merge_onboarding_pr(self):
        self.files[GUARD_PATH] = self.pending_guard
        self.pulls = []


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "projects.toml").write_text("# projects\n", encoding="utf-8")
    return tmp_path


def facts(**files):
    f = RepoFacts(slug=SLUG, default_branch="main")
    f.files = set(files)
    f.texts = {k: v for k, v in files.items() if v}
    return f


# ------------------------------------------------------------------ detection

def test_detect_rust_workspace_matches_the_hand_written_entry():
    d = detect(facts(**{"Cargo.toml": CARGO_WS, "Cargo.lock": "", "rust-toolchain.toml": "", "clippy.toml": "",
                        "rustfmt.toml": ""}))
    assert d.checks == ["cargo fmt --all -- --check",
                        "cargo clippy --workspace --all-targets --locked -- -D warnings",
                        "cargo test --workspace --locked"]
    assert d.protected_paths == [".github/**", "**/tests/**", "Cargo.lock", "rust-toolchain.toml", "clippy.toml",
                                 "rustfmt.toml"]


def test_detect_python_uv_with_ruff():
    f = facts(**{"pyproject.toml": "[dependency-groups]\ndev = ['pytest', 'ruff']\n", "uv.lock": ""})
    f.dirs = {"tests"}
    d = detect(f)
    assert d.stacks == ["Python"]
    assert d.checks == ["uv run pytest", "uv run ruff check ."]
    assert "tests/**" in d.protected_paths and "uv.lock" in d.protected_paths
    no_lock = facts(**{"pyproject.toml": "[dependency-groups]\ndev = ['pytest']\n"})
    assert detect(no_lock).checks == ["uv run pytest"]
    plain = facts(**{"pyproject.toml": "[project]\nname = 'x'\n[tool.pytest.ini_options]\n"})
    assert detect(plain).checks == ["python -m pytest"]


def test_detect_node_uses_the_lockfile_and_skips_the_placeholder_test():
    pkg = json.dumps({"scripts": {"test": "vitest run", "lint": "eslint .", "typecheck": "tsc --noEmit"}})
    d = detect(facts(**{"package.json": pkg, "pnpm-lock.yaml": ""}))
    assert d.checks == ["pnpm test", "pnpm run lint", "pnpm run typecheck"]
    placeholder = json.dumps({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}})
    assert detect(facts(**{"package.json": placeholder})).checks == []


def test_detect_go_and_mixed_stacks():
    d = detect(facts(**{"go.mod": "", "package.json": json.dumps({"scripts": {"lint": "x"}})}))
    assert d.stacks == ["Node", "Go"]
    assert d.checks == ["npm run lint", "go vet ./...", "go test ./..."]


def test_detect_unknown_or_empty_asks_for_checks():
    assert any("--check" in n for n in detect(facts(**{"Makefile": ""})).notes)
    empty = RepoFacts(slug=SLUG, default_branch="main", empty=True)
    assert any("empty" in n for n in detect(empty).notes)


def test_rendered_entry_is_valid_toml():
    entry = {"repo": SLUG, "default_branch": "main", "checks": ['echo "hi"'], "protected_paths": [],
             "vault_hub": "Projects/widget.md"}
    parsed = tomllib.loads(render_entry("my.widget", entry))
    assert parsed["projects"]["my.widget"] == entry


# ------------------------------------------------------------------ the guard workflow

def run_paths_check(tmp_path, protected, changed):
    script = tmp_path / "check.py"
    script.write_text(GUARD_PATHS_SCRIPT, encoding="utf-8")
    listing = tmp_path / "changed.txt"
    listing.write_text("\n".join(changed) + "\n", encoding="utf-8")
    return subprocess.run([sys.executable, str(script), str(listing)], capture_output=True, text=True,
                          env={"PROTECTED": json.dumps(protected), "SYSTEMROOT": "C:\\Windows"})


@pytest.mark.parametrize("path,hit", [
    ("tests/a.rs", True), ("crates/core/tests/b.rs", True), (".github/workflows/ci.yml", True),
    ("Cargo.lock", True), ("crates/core/Cargo.lock", False), ("src/lib.rs", False), ("contests/x.rs", False),
])
def test_guard_paths_script_matches_like_the_spec(tmp_path, path, hit):
    proc = run_paths_check(tmp_path, [".github/**", "**/tests/**", "Cargo.lock"], ["README.md", path])
    assert proc.returncode == (1 if hit else 0), proc.stdout + proc.stderr
    assert (f"protected: {path}" in proc.stdout) == hit


def test_guard_workflow_embeds_the_scripts_and_paths():
    text = guard_workflow(["trunk"], ["it's/**"])
    assert "branches: [trunk]" in text
    assert "branches: [develop, main]" in guard_workflow(["develop", "main"], [])
    assert "branches: [main]" in guard_workflow(["main", "main"], [])
    assert "PROTECTED: '[\"it''s/**\"]'" in text  # YAML single-quote escaping
    heredocs = re.findall(r"<<'PY'\n(.*?)\n {10}PY\n", text, re.S)
    assert [textwrap.dedent(h) for h in heredocs] == [GUARD_PATHS_SCRIPT, GUARD_PUSH_SCRIPT]
    for script in (GUARD_PATHS_SCRIPT, GUARD_PUSH_SCRIPT):
        compile(script, "<guard>", "exec")
    assert "pull_request_target" in text and "actions/checkout" not in text  # never runs the PR's code


# ------------------------------------------------------------------ plan and apply

def test_dry_run_changes_nothing(cfg):
    gh = FakeGh()
    plan = build_plan(Gh(gh), cfg, SLUG)
    out = render_plan(plan, SLUG)
    assert gh.mutations() == []
    assert (cfg / "projects.toml").read_text(encoding="utf-8") == "# projects\n"
    assert "do   add [projects.widget]" in out
    assert "do   create label legion:ready" in out
    assert f"do   add {GUARD_PATH}" in out
    assert "GitHub Free doesn't offer it" in out
    assert "gh auth refresh -s project" in out
    assert "you  add CI" in out
    assert "--apply" in out and plan.blocked is None
    assert "--apply" not in render_plan(plan, SLUG, applying=True)


def test_apply_then_rerun_is_idempotent(cfg):
    gh = FakeGh(project_scope=True, issues={"legion:ready": ["https://github.com/someone/widget/issues/3"]},
                workflows=["ci.yml"])
    done = apply_plan(build_plan(Gh(gh), cfg, SLUG))
    assert any("opened https://github.com/x/pull/1" in d for d in done)
    entry = tomllib.loads((cfg / "projects.toml").read_text(encoding="utf-8"))["projects"]["widget"]
    assert entry["repo"] == SLUG and entry["checks"][0] == "cargo fmt --all -- --check"
    assert set(onboard.load_labels(cfg)) <= set(gh.labels)
    assert gh.items == ["https://github.com/someone/widget/issues/3"]
    assert gh.fields == [{"name": "Stage"}]
    assert "legion/" not in [b for b in gh.branches if b != "main"][0]  # the guard's own PR isn't path-checked

    rerun = build_plan(Gh(gh), cfg, SLUG)
    assert "merge or close the open onboarding PR" in render_plan(rerun, SLUG)
    gh.merge_onboarding_pr()
    mutations_before = len(gh.mutations())
    final = build_plan(Gh(gh), cfg, SLUG)
    assert [s.text for s in final.steps if s.status == "do"] == []
    assert apply_plan(final) == []
    assert len(gh.mutations()) == mutations_before


def test_existing_entry_wins_and_its_paths_drive_the_guard(cfg):
    (cfg / "projects.toml").write_text(
        '[projects.Widget]\nrepo = "someone/widget"\ndefault_branch = "main"\nchecks = ["make test"]\n'
        'protected_paths = ["spec/**"]\n', encoding="utf-8")
    plan = build_plan(Gh(FakeGh()), cfg, SLUG)
    assert plan.name == "Widget" and not plan.new_entry
    assert "Draft projects.toml entry" not in render_plan(plan, SLUG)
    gh = FakeGh()
    apply_plan(build_plan(Gh(gh), cfg, SLUG))
    assert "PROTECTED: '[\"spec/**\"]'" in gh.pending_guard


def test_no_checks_blocks_apply_unless_given(cfg):
    gh = FakeGh(files={"Makefile": "test:\n\ttrue\n"})
    plan = build_plan(Gh(gh), cfg, SLUG)
    assert plan.blocked and "--check" in plan.blocked
    with pytest.raises(OnboardError):
        apply_plan(plan)
    assert gh.mutations() == []
    plan = build_plan(Gh(FakeGh(files={"Makefile": ""})), cfg, SLUG, checks_override=["make test"])
    assert plan.blocked is None and plan.entry["checks"] == ["make test"]


def test_protection_applied_where_github_offers_it(cfg):
    gh = FakeGh(protection=404)
    plan = build_plan(Gh(gh), cfg, SLUG)
    assert "requiring lint, test" in render_plan(plan, SLUG)
    apply_plan(plan)
    body = gh.protection_body
    assert body["enforce_admins"] is True and body["allow_force_pushes"] is False
    assert body["required_status_checks"]["contexts"] == ["lint", "test"]


def test_needs_admin(cfg):
    plan = build_plan(Gh(FakeGh(admin=False)), cfg, SLUG)
    assert plan.blocked and "admin" in plan.blocked


def test_empty_repo_skips_the_workflow(cfg):
    plan = build_plan(Gh(FakeGh(files={})), cfg, SLUG, checks_override=["make test"])
    text = render_plan(plan, SLUG)
    assert "the repo is empty" in text and f"add {GUARD_PATH}" not in text


def test_cli_onboard_needs_a_config(tmp_path, capsys):
    assert main(["--config", str(tmp_path / "nope"), "onboard", SLUG]) == 1
    assert "init-config" in capsys.readouterr().out


def test_bad_slug(cfg):
    with pytest.raises(OnboardError):
        build_plan(Gh(FakeGh()), cfg, "not-a-slug")


# ------------------------------------------------------------------ base branch (develop) vs release branch (main)

def test_a_development_branch_becomes_the_base(cfg):
    gh = FakeGh(extra_branches=["develop", "feature-x"], workflows=["ci.yml"])
    plan = build_plan(Gh(gh), cfg, SLUG)
    out = render_plan(plan, SLUG)
    assert plan.entry["base_branch"] == "develop" and plan.entry["default_branch"] == "main"
    assert "main is the release branch" in out
    assert f"add {GUARD_PATH} on develop" in out
    assert "CI workflows on develop" in out
    apply_plan(plan)
    assert gh.pulls[0]["base"]["ref"] == "develop"
    assert "branches: [develop, main]" in gh.pending_guard
    onboarding = [b for b in gh.branches if b.startswith("onboard/")]
    assert onboarding == ["onboard/legion-guard-fed4321"]  # cut from develop, not main
    entry = tomllib.loads((cfg / "projects.toml").read_text(encoding="utf-8"))["projects"]["widget"]
    assert entry["base_branch"] == "develop"


def test_base_can_be_given_and_must_exist(cfg):
    gh = FakeGh(extra_branches=["develop", "next"])
    assert build_plan(Gh(gh), cfg, SLUG, base_override="next").entry["base_branch"] == "next"
    with pytest.raises(OnboardError, match="no branch 'nope'"):
        build_plan(Gh(gh), cfg, SLUG, base_override="nope")
    assert build_plan(Gh(FakeGh()), cfg, SLUG).entry["base_branch"] == "main"  # no dev branch: the default


def test_an_older_entry_without_base_branch_keeps_working_on_its_default(cfg):
    (cfg / "projects.toml").write_text(
        '[projects.Widget]\nrepo = "someone/widget"\ndefault_branch = "main"\nchecks = ["make test"]\n'
        'protected_paths = []\n', encoding="utf-8")
    out = render_plan(build_plan(Gh(FakeGh(extra_branches=["develop"])), cfg, SLUG), SLUG)
    assert f"add {GUARD_PATH} on main" in out
    assert 'add base_branch = "develop"' in out


def test_protection_covers_base_and_release_where_offered(cfg):
    gh = FakeGh(protection=404, extra_branches=["develop"])
    apply_plan(build_plan(Gh(gh), cfg, SLUG))
    assert set(gh.protected) == {"develop", "main"}


def test_platform_goes_into_a_new_entry(cfg):
    plan = build_plan(Gh(FakeGh()), cfg, SLUG, platform_override="windows")
    assert plan.entry["platform"] == "windows"
    out = render_plan(plan, SLUG)
    assert "runs on a windows worker" in out or "run on a windows worker" in out
    assert "on each windows worker: gh repo clone" in out
    assert "on each windows worker: run claude once in ~/legion/repos/" in out and "trust this folder" in out
    assert build_plan(Gh(FakeGh()), cfg, SLUG).entry["platform"] == "linux"
    with pytest.raises(OnboardError, match="--platform"):
        build_plan(Gh(FakeGh()), cfg, SLUG, platform_override="beos")
