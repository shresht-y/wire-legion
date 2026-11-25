# Phase 1 findings: repo setup (2026-11-23)

Phase 1 was planned as hand setup of the pilot repo. It became a command instead: the legion must work on any repo,
so every per-repo step is now `legion onboard <owner/repo>` (see the README, *Adding a project*). The pilot repo is
its first user, not a special case.

## What GitHub allows on a free personal account
| Feature | Private repo, GitHub Free | What onboard does |
|---|---|---|
| Branch protection, rulesets | **No** (`403 Upgrade to GitHub Pro or make this repository public`) | Turns it on where offered (public repos, Pro); otherwise relies on the guard workflow |
| CODEOWNERS | **No** (Pro and up for private repos) | Not used; the guard's `protected-paths` job replaces it |
| Actions | Yes (2,000 min/month) | The guard workflow |
| Projects (v2) | Yes | One user-level board for every repo |

So on a free private repo nothing on GitHub's side stops a push to the default branch by a token with write access.
The layers that do:
1. The agents' settings: deny rules and the `check_command` hook block `git push` to main/master, force-push and
   `gh pr merge`; protected paths are denied per task.
2. The guard workflow (`.github/workflows/legion-guard.yml`, managed by onboard):
   - `protected-paths`: a PR from a `legion/*` branch fails if it changes a protected path, until the owner adds
     the `human-approved-guardrails` label. It runs on `pull_request_target`, so the workflow comes from the base
     branch and a PR can't edit the check it is judged by; it never checks out the PR's code.
   - `direct-push`: commits by the agents' git identity (`Wire Legion`, set in host setup) that reach the default
     branch without a merged PR fail the run and open a `legion:needs-human` issue. The owner's own pushes are
     not flagged.
3. Where protection is available, onboard sets: PRs required, no approvals needed (a solo owner can't approve their
   own PR), the repo's current check runs required, no force-push or deletion, and **admins included**: the legion's
   token acts as the owner's account, so an admin bypass would be the legion's bypass too.

## Pilot repo results
- Labels: the six `legion:*` labels created by hand first, then `human-approved-guardrails` via onboard's plan.
  The list lives in the config repo's `labels.toml`.
- Drafted entry: identical to the hand-written one (same checks; same protected paths, different order).
- No CI workflow at all: listed as an owner step. Required before the pilot, since CI is one of the four review
  signals.
- `gh`'s token lacked the `project` scope: `gh auth refresh -s project` (owner, browser) before the board step.
  Then onboard created the user-level "Wire Legion" board with its `Stage` field; a re-run shows every step `ok`.
- Guard, tested live: merging the guard PR ran `direct-push`, which passed (the owner's merge isn't flagged). A
  throwaway `legion/*` PR adding a file under `tests/` failed `protected-paths`, naming the file; with
  `human-approved-guardrails` added the job was skipped, which GitHub counts as passing. The PR was closed unmerged.
  `direct-push`'s alarm path (a "Wire Legion" commit on main) was not exercised, to keep the pilot's main clean.
- Base branch (2026-11-24): the pilot releases from `main` and develops on `develop`, so legion work targets
  `develop` (`base_branch`). The guard PR went to `develop`; its merge ran `direct-push` and CI, both green. CI
  (`ci.yml`, Windows runner) is on `develop`; its first run passed.
- Greptile reviewed both test PRs within a few minutes; the legion's token can read its comments.

## Can the main host run the pilot's checks? (2026-11-24)
The legion runs checks inside the Linux `legion` distro; the pilot targets Windows only. Tried on the laptop with
`develop` (Rust workspace only; the Tauri app isn't on `develop` yet), rustup installed per user (no sudo needed),
toolchain 1.94.1 from `rust-toolchain.toml`:
- `cargo fmt --all -- --check`: passes.
- `cargo clippy --workspace --all-targets --locked -- -D warnings`: fails. A field only read on Windows is dead
  code on Linux (the platform crate), and the VST3 bindings' enum constants are `u32` on Linux but `i32` on
  Windows (the plugin crate, 2 type errors), so that crate doesn't compile on Linux at all.
- `cargo test --workspace --locked --no-fail-fast`, without the plugin crate: 601 pass, 37 fail. The failures are
  Windows behaviour the tests rely on: the agent's named events and pipes, file-watcher event order, the home
  folder from `LOCALAPPDATA`, the DAW's open-file check.
So on this host the driver can't use the pilot's full checks as backpressure. Choice pending (owner).

## Owner steps that `gh` can't do or check
- Give the legion's fine-grained token access to each new repo (repository access is chosen per token).
- Add the repo to the PR review bot, unless it covers all repos. Gemini Code Assist on GitHub turned out to be
  enterprise-only, so the bot is Greptile (free Starter tier) on trial; it can be swapped if its reviews aren't
  useful.
- Group the board's view by its `Stage` field (once).
- Clone the repo on the main host under `~/legion/repos/<name>`.

## Vault repo
The knowledge vault is now a private git repo (`.obsidian/workspace*.json`, `graph.json` and caches ignored;
`* text=auto eol=lf`). The `vault` loop works on a branch and opens PRs; the owner merges. How the owner's own
edits on Windows get committed is still open (Obsidian Git plugin, a scheduled task, or by hand). Obsidian Sync is
enabled as a core plugin; if it is in use, git and Sync must not both write the same files.

## First vault run through Praetorium (2026-11-24, laptop hub)
A `vault` task filed two lessons with `prae append`; the vault's `.praetorium/events.jsonl` recorded them as
`append` events with `agent`/`role` `vault`. So the settings' `env` reaches the agent's shell commands, and
`PRAETORIUM_VAULT` pointed at the task's worktree.
- **Folder trust, per repo:** the first two launches sat at Claude Code's trust prompt for the new worktree until the
  iteration timed out. Trusting the parent `~/legion/worktrees` folder did not help. Running `claude` once inside the
  worktree and accepting saved the trust under the main clone (`~/legion/repos/<name>`), and the next launch went
  straight through. So each repo needs trusting once on each host, not each worktree.
- **A chained push has no network:** the agent ran `git commit … && git push -u origin legion/…`. The sandbox's
  `excludedCommands` match the whole command, so the push ran sandboxed and was refused `github.com:443`.
  The command hook now refuses a `git push` that is chained or run through another command, saying why, and
  `_shared.md` tells agents to push on their own.
- **The hook misread pushes:** its regex took `2>&1` after `git push` for a branch, and a `git push` mentioned
  inside an `hcom send` message for a real push. It now parses the command line (quotes, operators, redirections)
  before checking pushes.
- Commands that expand shell variables (`echo $?`) are refused in unattended runs; agents should run plain commands.

## Still open
- The board's `Stage` field is created, but moving cards as labels change is Phase 2's board adapter.
- Fine-grained tokens can't access Projects owned by a user account (a gap GitHub documents), so the agents' token
  can't move cards. Options for the board adapter: a classic token with only the `project` scope, held by the
  driver and never given to agents (whether that is enough to add private-repo issues needs checking, or it also
  needs `repo`); or an organisation-owned board, which fine-grained tokens can reach. Decide in Phase 2.
- `direct-push` relies on the agents' commit identity; a commit made with another name is not flagged.
- Decisions reaching the owner (decision parking in the driver, the foreman's decision rules, a decision log):
  Phase 2, with the Telegram channel.
