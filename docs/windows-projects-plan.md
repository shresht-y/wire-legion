# Plan: platform workers, so the legion can work on any project (proposal, rev 3, 2026-11-24)

Status: **adopted 2026-11-24** as plan rev 9 (`PLAN.md` in the config repo). Phase 2a (the Windows worker) has
started.
- Rev 1 proposed Linux agents plus a Windows check runner.
- Rev 2 proposed a Windows worker for Windows projects.
- Rev 3 generalises that: each project names its platform, and a worker on that platform runs its loops.

The owner's goal: the legion should work on any project, whatever it targets.

## Why this came up
The legion runs in a Linux WSL2 distro, and the pilot is a Windows desktop app.
- On Linux, `cargo fmt` passes, clippy fails, and one crate doesn't compile at all.
- `cargo test`, leaving that crate out: 601 pass, 37 fail, all on Windows behaviour.
- Linux also can't run the app, its PowerShell tools, or the DAW.

Details are in `phase1-findings.md`.

## Q1. Are there Windows alternatives to the Linux-only tools?
hcom 0.7.31 on native Windows offers these terminal presets: `wezterm` (window, tab, split), `alacritty`, `zellij`,
`windows-terminal`, `wttab`, `mintty`. Only `herdr`, `tmux` and the macOS and Linux terminals are unavailable.

| Linux piece | Windows alternative | How good |
|---|---|---|
| Claude Code's OS sandbox (bubblewrap) | Anthropic's **sandbox-runtime** has a Windows backend (see below). Or do it by hand, the way Codex does. Or a Hyper-V VM | **The real gap.** See below |
| herdr (agent panes, attach from anywhere) | **zellij**, native on Windows since 0.44 (March 2026), with an hcom preset. It has remote attach over HTTPS, a browser client, read-only watch links, and scripting (`zellij run --blocking`, `list-panes`, `dump-screen`, `subscribe`). 0.46 adds an "attention inbox" for AI agents. **WezTerm** is the other option, with multiplexing and SSH domains | Good. Arguably better for a phone: a browser instead of SSH and mosh |
| hcom with its herdr preset | hcom with the `zellij` or `wezterm-tab` preset. The hcom backend already takes any terminal preset | Good. To verify: hcom's hooks and idle events on native Windows (the Phase 0 checks, rerun) |
| systemd timers and services | Task Scheduler; NSSM or WinSW for services | Fine |
| Docker for the Grafana stack | Docker Desktop (which itself runs a WSL2 VM), or native Windows builds of Grafana, Prometheus, Loki and the OTel Collector | Fine |
| SSH and mosh from the phone | OpenSSH Server and Tailscale on Windows. No mosh. The zellij web client, or Claude's Remote Control | Fine |
| bash scripts (`deploy-remote.sh`, `autodeploy.sh`) | PowerShell versions | Small rewrite |
| The `legion` driver | Already portable: standard-library Python, no POSIX-only calls. The only Linux tie is herdr as the default terminal | Small |

The sandbox, in detail:
- **Anthropic's sandbox-runtime (`srt`) Windows backend** is marked **alpha**, and the project as a whole is a beta
  research preview.
  - **How it works:** a dedicated `srt-sandbox` local account; a write-restricted token; explicit permissions on the
    working tree; and a Windows Filtering Platform egress fence keyed on that account. Network goes only through its
    proxy.
  - **Setup:** one elevated install, `npx @anthropic-ai/sandbox-runtime windows-install`.
  - **Known limits:**
    - programs that use Windows' own TLS stack (`curl.exe`, `Invoke-WebRequest`, .NET `HttpClient`, `winget`) don't
      work inside it, with no workaround;
    - local servers are blocked unless installed with `--allow-loopback`;
    - its README says to treat the network filter as stopping commands that connect directly, "not code written to
      defeat it".
  - **Not built into Claude Code:** Claude Code's built-in sandbox still says native Windows is unsupported. Whether
    `srt` can wrap a whole Claude Code process on Windows isn't documented. *Worth a trial.*
- **By hand, as Codex does:** a separate standard account, file permissions, and per-user outbound firewall rules.
  This is what `srt` automates.
- **A Hyper-V VM** is the strongest boundary. It needs Windows Pro and a Windows licence for the guest.
- **Windows 11's agent workspace** (agent accounts) is an Insider preview for Copilot, not something to build on.
- **NVIDIA OpenShell** (looked at 2026-12-02, v0.1.x) doesn't fill the Windows gap. It runs agents in containers or
  microVMs with policy enforced outside the agent:
  - Landlock for files;
  - a proxy that blocks all network by default and allows it per program;
  - credentials kept out of the sandbox (the agent gets placeholders, and the real values are added to requests the
    policy allows);
  - blocked requests turned into proposed rules that a person approves or rejects.

  It runs on Linux, and on macOS through Docker. On Windows, running through WSL is experimental, and native support
  is on a separate branch. On Linux it mostly duplicates Claude Code's sandbox, but two parts are stronger than what
  the Linux worker has:
  - **credential placeholders:** an agent that can run `gh` can use the legion's GitHub token today;
  - **per-program network rules:** they would end the "a chained push has no network" problem (Phase 1 findings).

  *A trial on the Linux worker in Phase 3* (owner's decision, 2026-12-02). Questions for the trial:
  - Does it run Claude Code with hcom, `gh` and `git push` working?
  - How does the worktree get into the sandbox, and how do commits get out?
  - What does Docker or Podman cost in the WSL memory cap?
  - Do subagents stay inside the same policy?

## Q2. What would a Windows-only setup lose?
- **The OS sandbox, for every project,** until `srt`'s Windows backend matures or proves itself in a trial.
  Unattended overnight runs rested on it.
- **Projects that target Linux:** servers, Docker images, Linux CLIs. They have to be built and tested on Linux, the
  mirror image of the pilot's problem. "Windows only" would still need a Linux box, which is what WSL already is.
- **Apple projects** (macOS or iOS apps) need a Mac whatever we choose.
- **The Phase 0 work:** herdr, the systemd units and the backend checks were tested on Linux and would have to be
  redone for Windows.

Everything else in the plan works on Windows: the coordinator, foreman, board adapter, checkpointing, Telegram and
Remote Control, Grafana, the retro and vault loops, Playwright, and the laptop-to-desktop takeover (both are Windows
machines).

## Q3. A Windows hub with Linux workers, or any mix?
Yes, and it's the right general shape. Platform choice per job is how CI already works: GitHub Actions jobs pick
`ubuntu`, `windows` or `macos` runners, and GitHub's Copilot coding agent picks a Windows runner for Windows repos.
For the legion that means **platform workers**:
- `projects.toml` gains `platform`: `linux` (the default), `windows`, or later `macos`.
- The coordinator gives a task only to a worker on that platform. This is the `require` routing already planned for
  Phase 3 workers.
- **Workers we have today:**
  - the laptop's WSL distro (Linux, with the OS sandbox);
  - the laptop's Windows (new, under a separate standard account);
  - the desktop, as a spare for both.
- **Later:** a Mac, if an Apple project ever comes up, or a cloud Linux box for capacity.

Where the hub runs then matters much less: the coordinator, foreman, graphs and timers never run project code.
- **Arguments for keeping it in WSL:**
  - It's built and tested there.
  - The foreman reads untrusted text (issues, PR comments), so the sandbox is worth having for it.
  - systemd and Docker are native there.
- **Arguments for Windows:**
  - It's the machine's real OS, with no keepalive needed.
  - It's one less layer.

Recommendation: **keep the hub where it is for now.** Moving it later is cheap, because it's the same code.

## Recommended design
1. **Platform workers.** Each project has a `platform`, and each worker advertises its platform. A loop runs where
   its code can be built, tested and run.
2. **A Windows worker on the laptop**, running the same driver with:
   - Claude Code native;
   - hcom with the `zellij` preset;
   - a separate standard account `legion`, with its own Claude sign-in and fine-grained token;
   - the project's toolchain: rustup with MSVC, Node and pnpm, Edge WebDriver for UI tests.
3. **Its guardrails:**
   - the same per-task permission rules and hooks (deny-instead-of-prompt);
   - the separate account, kept off personal drives;
   - **a trial of `srt`'s Windows backend** around the agent. If it works with Claude Code and the project's tools,
     it becomes the Windows OS sandbox. If not, the fallback is account isolation plus per-user firewall rules.
4. **Live checks are driven by agents on the Windows worker, as they are today** (see the next section). The owner
   reviews the report, not the steps.
5. **The Linux worker stays the default** for everything that runs on Linux, keeping the sandbox.

## Live checks driven by agents (the pilot's current flow, kept)
**How it works today:**
- Claude Code (CLI, native Windows) on the laptop drives the DAW and the app through the pilot's own
  `computer-control` skill. Its helper `ui.ps1` takes screenshots, clicks, sends keys and focuses windows.
- It follows the task's live-check steps, records evidence, and writes a report to `local/taskNNN/report/`. The
  owner reviews the report.
- The skill's rules:
  - **Test material only**, on the test stick. Never the real music drive (D: on the laptop).
  - **Stop and ask** at anything unexpected; **undo** accidents.
  - **Look before every click.**

It needs no Anthropic computer-use feature, so the CLI on Windows is enough.

**What the Windows worker needs to keep this flow:**
- **A live desktop.** GUI driving needs the worker account's interactive session on the console:
  - the laptop signs in to the `legion` account automatically;
  - the screen never locks and the machine never sleeps (a lock stopped a past run);
  - one live check at a time per machine, because there is one desktop. The coordinator treats "the desktop" as an
    exclusive resource; background build and test loops can run alongside.
- **The DAW under that account.** Installed for all users and signed in there, assuming the licence
  allows another Windows account on the same machine; *to check*.
- **The test stick** attached to that machine.
- **Plugin install without admin.** The dev plugin installs into `C:\Program Files\Common Files\VST3`, which needs
  admin; today it takes one UAC prompt. Give the account write access to just the plugin's `.vst3` bundle folder,
  a one-time owner step, instead of admin rights.
- **The real music drive out of reach.**
  - If D: is NTFS, deny the account access to it.
  - If it's exFAT (no permissions), the worker can't be stopped by rules alone: unplug it while the worker runs live
    checks, or keep the music on another machine. This matters more than ever now that nobody watches each step.
- **The go-ahead comes from the foreman, not a per-step prompt** (owner's decision, 2026-11-24). The skill's "ask
  first" becomes a foreman decision under its written rules:
  - The foreman approves a live check that the spec already lists, on test material, when the desktop is free.
  - It escalates to the owner anything outside that: an unexpected dialog, an accident, a need for other files or
    apps, a repeated failure.
  - The task parks as **waiting for decision**, with the screenshot, until the foreman or the owner answers.
  - Every approval goes into the decision log.
- **The report reaches the owner.** Today it's a local folder on the laptop. The foreman links it in the daily report
  and on the PR. Serve it on the tailnet only (for example `tailscale serve` of the reports folder), since it can
  hold audio.

**Generic, not specific to the pilot:**
- A project can declare a **desktop skill** (for the pilot, `.claude/skills/computer-control`) and which tools it
  may use.
- A task's spec can mark acceptance items as **live**.
- The driver gives live tasks the desktop lock, plus permission to run that skill's helper, and nothing more.

## The agent graph (owner's model, 2026-11-24)
The legion is a **graph of agents with loops**:
- the manager on the hub delegates to workers;
- each worker runs its own looping agents, one per role: build, test, verify and so on;
- each role improves itself over time.

How that maps onto the design:
- **Nodes are roles,** each a loop type: `plan`, `test`, `build`, `verify`, `live` (new: a desktop live check),
  `research`, `vault`, `retro`. A node is its template plus its retro-managed **Learned rules** plus its metrics.
  That is the part that persists and improves.
- **A node runs as a fresh agent per task and iteration** (Ralph loops: fresh context every iteration). It is not a
  long-running agent per worker: a standing agent's context would degrade, while the node's template, rules and
  records carry what it learns.
- **Edges are handoffs, written in code** as a graph per kind of work, not in the foreman's prompt. Control flow
  stays in code. For example, a feature runs:
  1. `plan` (optional);
  2. `test`;
  3. `build`;
  4. `verify`;
  5. `live`, if the spec has live items;
  6. ready for review.

  A failed `verify` sends the task back to `build` once, then on to the owner. Each edge carries its artifacts
  (spec, progress, verdict, evidence). The coordinator walks the graph; the foreman writes specs and makes or
  escalates decisions, but doesn't route.
- **Landing and releasing: the owner is the release gate** (owner's decision, 2026-12-02).
  - Work that clears the graph lands on the project's base branch (`develop`).
  - The foreman then tells the owner what landed and how to try it.
  - The owner tests `develop`. When it works, the owner approves a release: a pull request from `develop` into the
    release branch (`main`), tagged once merged.
  - `main` is what users clone, so it only gets what the owner has tested. The legion never targets it without that
    approval. Code already enforces that: legion branches and PRs go only to the base branch, the command hook
    refuses pushes to other branches, and branch protection and the guard workflow catch anything that slips
    through.
  - Today the owner merges legion PRs into `develop` too. Later the legion merges its own PR into `develop` once
    `verify` passes, CI is green and no guardrail label is pending. That rule lives in the driver, with a test.
- **Placement:** each node instance runs on a worker that matches the project's platform, and `live` also needs the
  desktop lock. So for the pilot, the manager on WSL hands a pilot task to the Windows worker, which runs its
  `test`, `build`, `verify` and `live` agents. Other projects' nodes run on the Linux worker.
- **Workers are code, not agents:** a small daemon that takes assignments and runs loops within its caps. The only
  manager agent is the foreman on the hub, which keeps cost and decision-making in one place. A manager agent per
  worker can be added later if a worker ever needs local judgement.
- **Self-improvement, per node and per edge:**
  - the nightly `retro` reads each node's run records and proposes rule changes for that node;
  - rules can be scoped by tag (`[windows]`, `[rust]`, `[project:<name>]`), so a lesson from Windows builds doesn't
    mislead Linux ones;
  - edge metrics show how the graph itself is doing: the verify→build rework rate, escalations per edge, and the
    headline first-pass verify rate.
- **"Graphs" means two things:** this agent graph, and the Grafana dashboards. The self-improvement dashboard can
  draw the graph itself, with each node's and edge's numbers over time.

## The whole setup, once built
| Where | What runs there |
|---|---|
| Laptop, WSL distro (**hub**) | The coordinator: tasks, assignments, heartbeats, global caps, the desktop lock. The foreman: a Claude session with Remote Control and Telegram, which decides routine things and escalates the rest. The board adapter, timers, Grafana and auto-deploy |
| Laptop, WSL distro (**Linux worker**) | Loops for `platform = "linux"` projects, inside the OS sandbox |
| Laptop, Windows, the `legion` account (**Windows worker**) | Loops for `platform = "windows"` projects: build, test, verify. Live checks on the desktop. The `srt` sandbox if its trial passes |
| Desktop | Your daily machine. Later a spare worker for both platforms |
| GitHub | Issues and the board, legion PRs to the base branch, the guard, CI, Greptile |
| You | Answers to escalated decisions (Telegram or the Claude app). Review of live-check reports and PRs. Testing what lands on `develop`, and approving each release to `main` |

## Build list
**Done:**
- the loop driver, guardrails and hooks;
- `legion onboard`, base branches, labels, guard, board, Greptile;
- scheduled deploy to the laptop.

**Phase 2a: the Windows worker**
- **Owner steps on the laptop (admin):**
  - Create the `legion` standard account, with automatic sign-in, no lock and no sleep.
  - Install the VS Build Tools (MSVC) and Git for Windows.
  - the DAW for that account.
  - Write access to the plugin's VST3 folder.
  - Protect or unplug D:.
  - Lower the WSL memory cap.
  - OpenSSH Server, so the hub can manage the worker.
- **Setup script, as the `legion` account:**
  - rustup, Node and pnpm, `uv`, `gh`, Claude Code (pinned), hcom, zellij;
  - the legion itself (`uv tool install`), and its config clone;
  - the account's own Claude sign-in and fine-grained token.
- **Code:**
  - `platform` in `projects.toml` and the spec;
  - default terminal per platform (zellij on Windows);
  - settings without the sandbox block on Windows;
  - the command hook on Claude Code's **PowerShell** tool as well as Bash;
  - `legion doctor` for Windows;
  - a Windows auto-deploy (Task Scheduler and PowerShell).
- **Checks:**
  - rerun the Phase 0 backend checks on Windows (launch, idle, tokens, stop, background work);
  - run the pilot's checks natively;
  - the `srt` trial.

**Phase 2: pilot**
- **Already planned:**
  - the board adapter;
  - checkpointing and pause/resume;
  - the coordinator;
  - the foreman with Remote Control and Telegram;
  - OTel and Grafana;
  - `bootstrap`;
  - `build` → `verify` on 3–5 pilot specs;
  - the power-off and takeover rehearsals.
- **Decision routing:**
  - a waiting-for-decision state in the driver;
  - the foreman's written decision rules, including live-check approvals;
  - the decision log.
- **The release gate:**
  - the foreman's "ready to test on `develop`" message, listing what landed and how to try it;
  - a release step that opens the `develop` → `main` pull request only after the owner approves it;
  - later, the legion merging its own verified PRs into `develop`, gated in the driver.
- **The agent graph in code:** a graph definition per kind of work, walked by the coordinator; the foreman's
  routing rules move out of its prompt; a `live` loop template.
- **New for platforms:**
  - platform routing in the coordinator;
  - the desktop lock;
  - live acceptance items in specs;
  - a project's desktop skill in `projects.toml`;
  - live-check reports served on the tailnet.
- **The pilot project, before the pilot:**
  - fix the timing-dependent engine test;
  - limit CI's `push:` trigger;
  - the legion's checks for the pilot match CI.

**Phase 3:**
- the desktop as a spare worker;
- UI tests in the `test` loop;
- a self-hosted broker for hcom chat;
- the scheduled loops (retro, vault, metrics) and the dashboards, including per-node and per-edge numbers, a drawn
  graph, and tag-scoped learned rules;
- judging the reviewer;
- the OpenShell trial on the Linux worker (see Q1). If it passes, it replaces Claude Code's sandbox there, and the
  legion's GitHub token moves out of the agents' reach.

## Phasing
| When | What |
|---|---|
| Phase 2a, before the pilot | **Windows worker groundwork:** the `legion` account and its toolchain; hcom with zellij on native Windows; Claude Code and gh. Rerun the Phase 0 backend checks there (launch, idle event, token count, stop). The `srt` trial. `platform` in `projects.toml`. Driver tweaks: default terminal per platform, no sandbox settings on Windows |
| Phase 2, pilot | Pilot tasks run on the Windows worker, started by hand. First, tasks with no live check. Then **one agent-driven live check** end to end: auto sign-in, no lock, the plugin installed without admin, the music drive out of reach, the report served to the owner |
| Phase 3 | The coordinator routes by platform to any worker. The desktop joins as a spare. UI tests in the `test` loop. The OpenShell trial on the Linux worker |
| Later | A Mac or cloud workers if needed. A Hyper-V VM worker, or Claude Code's own Windows sandbox when it ships. A self-hosted CI runner |

## Owner decisions needed
1. Adopt platform workers (each project runs where it can be tested), with the hub left in WSL for now?
2. Add a Windows worker on the laptop, under a separate standard `legion` account?
3. Trial `srt`'s Windows backend as the sandbox, and accept account isolation plus rules if the trial fails?
4. Rebalance the laptop's memory: WSL takes about 12 of its 16 GB, and Windows builds need room too.
5. The laptop's real music drive (D:): is it NTFS or exFAT? Can it be unplugged, or moved off the laptop, while the
   worker runs live checks?
6. Let the laptop sign in to the `legion` account automatically with no screen lock, so live checks can run
   unattended?
- Decided 2026-11-24: live checks need no per-check prompt to the owner; the foreman approves them under its rules
  and escalates the rest.

## Sources
- hcom presets: `hcom config terminal` on this PC (hcom 0.7.31); https://github.com/aannoo/hcom
- Zellij on Windows, remote sessions, scripting: https://zellij.dev/news/remote-sessions-windows-cli/,
  https://alternativeto.net/news/2026/11/zellij-0-46-brings-built-in-terminal-attention-inbox-for-ai-agents-and-session-previews/
- WezTerm multiplexing: https://wezterm.org/multiplexing.html
- Anthropic sandbox-runtime, Windows backend: https://github.com/anthropic-experimental/sandbox-runtime
- Claude Code sandboxing and environments: https://code.claude.com/docs/en/sandboxing,
  https://code.claude.com/docs/en/sandbox-environments
- Codex's Windows sandbox: https://jonny-johnson.medium.com/a-deep-dive-into-codex-windows-sandbox-a2489bf4ae91
- NVIDIA OpenShell: https://docs.nvidia.com/openshell/latest/about/overview, and its support matrix and policy pages
  under https://docs.nvidia.com/openshell/latest/
- Copilot coding agent on Windows: https://github.blog/changelog/2026-02-18-use-copilot-coding-agent-with-windows-projects/
- Windows 11 agent workspace: https://support.microsoft.com/en-us/windows/ai/ai-features/experimental-agentic-features
- Windows container isolation modes: https://learn.microsoft.com/virtualization/windowscontainers/manage-containers/hyperv-container
