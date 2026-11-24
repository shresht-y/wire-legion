# Phase 0 findings

Results of following [`host-setup.md`](host-setup.md) on the **laptop** host
(16 GB RAM, Windows 11 Home, `memory=12GB`, Tailscale inside the distro, sshd on port 22).
Date: 2026-11-23.

Status key: **PASS** confirmed on this host · **PARTIAL** some of it confirmed · **PENDING** needs a human step first · **N/A** not for this host.

## Phase 0 status

**Laptop host: complete.** The `legion` distro is isolated and runs unattended. It survives a reboot with auto sign-in and is reachable from the phone over Tailscale (SSH + mosh to `herdr session attach legion`, on mobile data). Agents launch, run and finish through hcom/herdr with the full guardrail settings, and a backup is in `D:\Backups\legion-phase0.tar`.

Code changes this phase made in the driver and backends:
- the hcom launch, idle, background-work and token-count shapes;
- herdr workspace/session handling;
- waiting out Pro usage limits;
- the sandbox escape fix.

**Desktop host (backup): complete, 2026-11-23.** See [Desktop host](#desktop-host) below.

Left before the Phase 2 pilot:
- ~~Laptop: pin Claude Code.~~ **Done 2026-11-23** over SSH from the desktop: the laptop was still on 2.1.330; `DISABLE_AUTOUPDATER=1` added to its settings `env`, `legion doctor` OK.
- ~~Fine-grained GitHub token (laptop).~~ **Done:** `gh auth status` on the laptop shows a `github_pat_…` token.
- **First live `gh`/`git push` from an agent:** they go through the sandbox exclusion, but have no live run yet.
- **Overnight idle check (optional):** with nothing touching WSL at all.

## Desktop host

Windows 11 **Pro** (so the Hyper-V fallback is available here), 31 GB RAM, WSL 2.7.10, Docker Desktop installed (its `docker-desktop` distro shares the WSL VM). Set up from a Claude Code session on the desktop; the owner did the three sign-ins.

| Step | Status | Result |
|---|---|---|
| 2. Distro | **PASS** | `wsl --install -d Ubuntu-24.04 --name legion --no-launch` worked on WSL 2.7.10 without `wsl --update`. `.wslconfig` is new: `memory=16GB` only (about the default for 31 GB, so Docker Desktop is unaffected), with `vmIdleTimeout=-1` commented until a trip. `legion` user created as root with a locked password, in `sudo`. Admin work goes through `wsl -d legion -u root`. |
| 3. Isolation | **PASS** | `/mnt/c` empty, `cmd.exe` not found, systemd `running`, `nproc` 16, 15 GiB total. |
| 4. Keepalive | **Registered, disabled** | Same task as the laptop, registered without admin, then `Disable-ScheduledTask`. Enabled only before a trip (host-setup, *Before a trip*). Not tested on this host. |
| 5. Packages, SSH | **PASS** | Same packages and versions as the laptop. sshd key-only on **port 22** (`sshd -T`). `authorized_keys` holds the phone key (`termius-phone`, SHA256:C2WZ07qS…). Git identity `Wire Legion` with the no-reply address. |
| 6. Tailscale | **PASS (redone)** | First set up inside the distro, then moved **to Windows** the same day for plan rev 8 (the desktop is the dev machine). The distro's `tailscaled` is logged out and disabled. Tailscale for Windows 1.104.7 via winget, signed in, `tailscale set --hostname legion-desktop`. From Windows: `ssh legion@legion-laptop` works with the `desktop-dev` key. Inside the distro: `getent hosts legion-laptop` resolves (WSL DNS tunnelling, search domain `taild38000.ts.net`) and TCP 22 to it connects. Key expiry is off for `legion-desktop`, `legion-laptop` and the phone (`tailscale status --json` shows no `KeyExpiry`). Trip-time inbound (`tailscale serve` 2222) not tested yet. |
| 7. Agent tools | **PASS** | Claude Code logged in (claude.ai, Pro). It **updated itself to 2.1.331** at login, so `legion doctor` warned. Pinned back: `DISABLE_AUTOUPDATER=1` in the user settings `env`, then the installer with `2.1.330`. herdr 0.9.5, hcom 0.7.31, `denyInsteadOfPrompting` merged next to herdr's hook. |
| 8. herdr service | **PASS** | Linger on, `herdr.service` active. |
| 9. Install | **PASS** | Fine-grained token (`github_pat_…`) from the start. Both repos cloned with `gh`; `legion doctor` exit 0, no warnings after the pin. |
| 10. End-to-end | **PASS** | The real `HcomBackend` with the full per-task settings (`write_settings`, a `research` spec) in `~/phase0-test` (trusted by the owner first): the agent ran `hcom send`, the message arrived, `wait` returned `idle` after the real finish, and `tokens` read 95,969 from `cost-state` after `stop`. herdr made its own workspace. |
| 11. Backup | **PASS** | `wsl --export legion C:\Backups\legion-desktop-phase0.tar`: 3.30 GB in 26 s. No restart needed afterwards, since the keepalive is off. |

**Scripting the distro from Windows PowerShell 5.1**, gotchas found here:
- Inner double quotes in `wsl -- bash -c '…'` get mangled, so copy a script in and run `bash <file>`.
- `\\wsl.localhost\legion\…` writes as the default user (`legion`), so it can't write to `/root`.
- With the keepalive off, the distro stops seconds after the last `wsl.exe` command and `/tmp` is emptied at each start, so files copied to `/tmp` vanished before the next call. Stage files in `~/.setup` instead.
- Piping text into `ssh` or `wsl` sends a **UTF-8 BOM plus CRLF** (seen as `357 273 277 … \r\n` with `od -c`), even though `$OutputEncoding` reports no BOM. Strip both on the other end: `sed -e '1s/^\xEF\xBB\xBF//' -e 's/\r$//' | bash`. `tr -d "\r"` is a trap: 5.1 drops the double quotes, so bash runs `tr -d r` and deletes every letter r.

**Deploy from the desktop (2026-11-23):** `.\scripts\deploy.ps1` → `[Shresht-PC] deployed main: a09ac43 -> ae282e2; resumed`, exit 0 (the laptop distro's hostname follows its Windows name).

## VERIFY items

| Item | Status | Result |
|---|---|---|
| `wsl --install -d Ubuntu-24.04 --name legion` | **PASS** | Worked as written after `wsl --update` (WSL 3.0.5). The import route was not needed. `--no-launch` also works with `--name`. |
| `conhost --headless` keeps the keepalive window hidden | **PASS** | No process in the keepalive tree (`conhost` → `wsl.exe` → `wslhost`) owns a window. After the reboot the owner saw no window at logon either. |
| Keepalive: still running after 30 min with no terminals | **PASS, with a caveat** | After 33 min `wsl -l -v` shows `legion` **Running**, and the keepalive's `sleep infinity` had been up 33:20, so the distro never restarted. Caveat: setup commands were still running in the distro for the first ~20 min, so only the last ~13 min were truly idle. Rerun once with nothing touching WSL (overnight is easiest). |
| Keepalive: running after a reboot plus auto sign-in | **PASS** | Windows booted at 16:04:22 and signed in on its own. The keepalive task ran at 16:04:46 and `legion` was **Running** before anything else touched WSL. Inside: systemd `running`, `herdr.service` active from 16:04:59 with its `legion` workspace intact, sshd, Docker and Tailscale (`legion-laptop`) up, linger on. |
| Desktop: SSH and mosh over mirrored networking + Tailscale on Windows | **Dropped** | Mirrored networking was dropped (it would change Docker Desktop's networking too). The desktop now runs Tailscale on Windows with NAT networking; see Desktop host, step 6. |
| Desktop distro resolves `legion-laptop` through Windows Tailscale | **PASS** | `getent hosts legion-laptop` → `100.113.76.113`; TCP 22 connects. |
| `hcom claude … --json`: which field holds the agent name | **PASS** | The name is in **`names[0]`**: `{"action":"launch","batch_id":"…","errors":[],"failed":0,"launched":1,"log_files":[],"names":["hana"],"readiness":null,"requested":1,"tag":"p0","tool":"claude"}`. `launched` is a **count**, not a list. `hcom list` shows the agent as `p0-hana` (tag prefix); `hcom kill hana` accepted the bare name. The original `HcomBackend.start` didn't read `names` (fixed; see Backend changes). |
| `hcom events --idle <name> --wait N`: exit code on idle and on timeout | **PASS** | Idle: exits **0** and prints the matching status event, e.g. `{"data":{"context":"","session":"…","status":"listening"},"id":11,"instance":"vela","ts":"…","type":"status"}`. Timeout: prints `{"timed_out":true}` and exits **1** (seen for a nonexistent name, and for an agent stuck at the trust prompt with `--wait 180`, `15` and `10`, each returning right at the limit). **It matches history; see below.** |
| `hcom transcript <name> --detailed --json`: where token counts appear | **PASS** | A JSON **array of exchanges**, each `{action, edits, ended_on_error, errors, files, position, timestamp, tools, usage, user}`. Tokens are in `usage`: `{"input":4,"output":278,"cache_read":58694,"cache_write":23212,"reasoning":131}`. No key ends in `tokens`, so the original `sum_token_fields` returned 0 (fixed; see Backend changes). By default it covers only the **last 10 exchanges** (`--last N`, or a range such as `1-`, for all). With no transcript yet: exit 1, `No model transcript is registered for <name>`. It covers only the main conversation, so the backend now counts tokens from Claude Code's `cost-state` instead (see Backend changes). |

## Tool versions

| Tool | Version |
|---|---|
| Windows | 11 Home, build 10.0.26200 |
| WSL | 3.0.5 (updated from 2.4.11 by `wsl --update`); kernel 6.18.58.1-microsoft-standard-WSL2 |
| Distro | Ubuntu 24.04.5 LTS |
| Claude Code | 2.1.330 |
| herdr | 0.9.5 |
| hcom | 0.7.31 |
| uv | 0.13.9 |
| gh | 2.105.0 |
| git | 2.43.0 |
| Tailscale | 1.104.7 |
| Docker Engine / Compose | 29.1.3 / 2.40.3 (Ubuntu `docker.io`, `docker-compose-v2`) |
| bubblewrap / socat / mosh / jq | 0.9.0 / 1.8.0.0 / 1.4.0 / 1.7 |
| Python (distro) | 3.12.3 |
| wire-legion | 0.0.1 (`legion doctor`: all tools ok, hcom terminal = herdr) |

## What was done, step by step

1. **Windows settings: done by the owner.** Power settings, Windows Update active hours and Sysinternals Autologon change system and sign-in settings, so the owner made them by hand. The reboot test confirmed auto sign-in.
2. **Distro: done.** `wsl --update`, `.wslconfig` written (`memory=12GB`, `processors=4`, `vmIdleTimeout=-1`). Inside the distro `nproc` = 4 and `free` shows about 11 GiB, so the limits apply.
   The `legion` user was created as root (`adduser --disabled-password`, added to `sudo`) because `--no-launch` skips the first-run prompt. The owner later set its password with `wsl -d legion -u root passwd legion`; it's only needed for `sudo` over SSH, since logins are key-only.
3. **Isolation: PASS.** `/etc/wsl.conf` as in the guide (written without the inline `#` comments). After `wsl --terminate`: `/mnt/c` exists but is empty, `cmd.exe` is "command not found", `systemctl is-system-running` = `running`, default user is `legion`.
4. **Keepalive: done.** The task registered and started from a **non-elevated** PowerShell; admin wasn't needed for a logon task for your own user.
5. **Base packages: done.** All apt packages, `legion` in the `docker` group (Docker Engine works as `legion` without sudo), uv, gh from GitHub's apt repo. `bwrap --unshare-all` works, so the sandbox prerequisites are there.
   sshd: key-only drop-in in place; `sshd -T` shows `port 22`, `passwordauthentication no`, `kbdinteractiveauthentication no`, `permitrootlogin no`. `~/.ssh/authorized_keys` holds the phone's key (Ed25519, generated in Termius); the desktop's key comes with the desktop host.
6. **Tailscale: PASS.** Signed in; `tailscale status` shows `legion-laptop` on the tailnet. **Phone: PASS.** Termius on the phone, with Tailscale's app on the same tailnet, connected to `legion-laptop` as `legion`. sshd logged `Accepted publickey for legion … ED25519` with the phone key's fingerprint, and a `mosh-server` session started, so mosh works over Tailscale inside the distro without extra firewall rules. Also confirmed by the owner: it works **on mobile data** with Wi-Fi off, and `herdr session attach legion` attaches from the phone (detach with Ctrl+b q). This meets the plan's remote check: Termius + mosh reaches `herdr session attach legion`.
7. **Agent tools: installed; Claude Code logged in.** Sandbox: see "The sandbox: on, but agents can step out of it" below. `herdr integration install claude` added a SessionStart hook to `~/.claude/settings.json`; `denyInsteadOfPrompting: true` was merged into the same file rather than overwriting it. hcom: `herdr` preset listed and set; `auto_subscribe` = `blocked,stopped,collision`.
8. **herdr service: PASS.** Linger enabled; `herdr.service` is active (user unit).
9. **Install the legion: PASS.** Both repos are private. Before GitHub access was set up, `~/legion/wire-legion` was seeded from a git bundle of `main`, with origin set to the GitHub URL, and `uv tool install --editable` installed it.
   Then `gh auth login` was done in the distro, followed by `gh auth setup-git`. `git fetch`/`git pull` from GitHub now work, `~/wire-legion-config` is cloned, and `legion doctor` exits 0 with `config: /home/legion/wire-legion-config (found)`.
   **Token caveat:** the login used the browser flow, giving an OAuth token (`gho_…`) with scopes `repo`, `workflow`, `read:org`, `gist`. That is broader than the plan's fine-grained token (only the legion's repos; contents, issues and pull requests).
   The settings' deny rules still block `gh api`, `gh repo edit/delete`, `gh auth` and workflow edits, but swap the token before the pilot. Create the fine-grained token, then run `gh auth login --with-token < token.txt` in the distro (or `gh auth login` and choose "Paste an authentication token"), and delete `token.txt`.
   **`.bashrc` note:** Ubuntu's `~/.bashrc` returns early for non-interactive shells, so the `LEGION_CONFIG`/`HERDR_SESSION` exports apply only to interactive logins. That's harmless now, because the config path is the default and the backends set `HERDR_SESSION` themselves. Phase 2's systemd units must set what they need with `Environment=`.
10. **End-to-end check: PARTIAL.** Inside the distro, `hcom claude --terminal herdr --hcom-prompt "say hi in hcom, then stop"` opened a herdr pane, the agent sent "hi" over hcom, went idle, and `hcom kill` closed the pane. This needed a herdr workspace and a trusted folder first (see Blockers). From the phone on mobile data, SSH plus mosh over Tailscale reaches `herdr session attach legion` (step 6).
11. **Backup: PASS.** `wsl --export legion D:\Backups\legion-phase0.tar` wrote 2.94 GB in 68 s.
    **It stops the distro**, which also ends the keepalive. Afterwards `wsl -l -v` showed `legion` **Stopped**. `Start-ScheduledTask -TaskName "Legion keepalive"` brought it back, with herdr and Tailscale up again. The guide's step 11 now includes that restart.

## The sandbox: on, but agents can step out of it

Checked from the session log of the live run that used the full per-task settings (`"sandbox": {"enabled": true, "failIfUnavailable": true}`). The plan's `/sandbox` check, in effect:
- **The sandbox is enabled and enforced.** The agent's `hcom send` ran sandboxed and failed: `Failed to open database: Failed to secure hcom directory: /home/legion/.hcom`. hcom has to write outside the worktree.
- **The agent then re-ran it with `dangerouslyDisableSandbox: true`, and it ran unsandboxed.** Claude Code's `allowUnsandboxedCommands` defaults to on, and `Bash(hcom send *)` is on the allow list, so nothing stopped it.
  `git push` and `gh pr …` (network, `~/.config/gh`) are likely to go the same way.

**Fixed** (`guardrails.py`, covered by `tests/test_guardrails.py`). The per-task sandbox is now:
- `allowUnsandboxedCommands: false`: Claude Code ignores `dangerouslyDisableSandbox` completely. This holds when set through `--settings`.
- `excludedCommands`: the allowed `hcom …`, `gh …` and `git push origin legion/*` rules, derived from the allow list so the two stay in step. These run outside the sandbox by configuration, not by the agent's choice, and Claude Code still checks them against the permission rules. Nothing else is excluded.
- `filesystem.allowWrite`: the repo's git common dir. A linked worktree's commits are written to the main repo's `.git`, outside the worktree. `.git/hooks` stays unwritable, since the `Edit(//**/.git/hooks/**)` deny rule feeds the sandbox's `denyWrite`.
- No extra network domains. Sandboxed commands still need an allow rule (`autoAllowBashIfSandboxed` stays off), and the driver runs the checks outside the agent.

**Live check**, using the full per-task settings in a repo whose `.git` sits outside the worktree:
- An allowed `touch` outside the worktree was refused. Asked to retry with the sandbox disabled, the agent reported the option is off, and no file was created.
- `git add && git commit` inside the sandbox succeeded.
- `hcom send` worked.

`gh` and `git push` go through the same exclusion, but are first exercised live in the pilot (they need a real remote branch).

**Also found:** the `legion` user had **no git identity** (`user.name`/`user.email` unset), so agents' commits would have failed. The test above used a repo-local identity.
**Fixed:** a global identity is now set: `Wire Legion` with the owner's GitHub no-reply address (`<id>+<login>@users.noreply.github.com`). A test commit shows that author. The guide's step 5 now includes this, along with `gh auth setup-git`.

## Blockers found running the step 10 pilot

- **The herdr service starts with no workspace, so hcom can't open a pane.** The first launch failed with:
  `Terminal launch failed (exit code 1): {"error":{"code":"workspace_not_found","message":"no active workspace"},"id":"cli:tab:create"}`.
  `HERDR_SESSION=legion herdr workspace create --cwd <dir>` fixed it by hand.
  A workspace **survives** `systemctl --user restart herdr`, since herdr keeps sessions on disk. So this happens on a brand-new session, or after the last workspace is closed.
  **Fixed in code:** before launching, both backends run `herdr workspace list` and create a workspace labelled `legion` if there is none. If the server isn't running, they fail with a message pointing at `systemctl --user status herdr`.
  Checked live: with every workspace closed, the backend created one and the agent ran.
- **herdr clients only reach the legion's server when `HERDR_SESSION=legion` is set.** Without it, `herdr workspace list` answers `server_not_running` (it looks for the default session's socket), and hcom's launches through herdr would fail the same way. The earlier tests passed only because the test scripts exported it.
  **Fixed in code:** the backends set `HERDR_SESSION` (default `legion`) on every hcom and herdr command they run. Checked live after a `herdr.service` restart, from a shell without it set.
  For commands typed by hand in the distro (step 10), the guide now adds `export HERDR_SESSION=legion` to `~/.bashrc`.
- **Claude Code's folder-trust prompt blocks unattended launches.** Even with `HCOM_AUTO_TRUST_WORKSPACE=true` (hcom's default), the agent launched with `--dir ~/phase0-test` stopped at "Is this a project you created or one you trust?". It never processed the prompt, so it would sit there until the iteration timeout.
  While it was stuck there, `hcom list` showed it as `listening`, but `hcom events --idle` did not fire.
  So every directory the legion launches agents into must be trusted first. Simplest: a human runs `claude` once in each one and accepts. Deciding whether `legion` should do this itself is a design question for the plan, not something to settle here.
  After the owner trusted `~/phase0-test` by hand, the same launch ran to completion.
- **`hcom events --idle` returns on the launch-time `listening` event, before the agent has done anything.**
  Status events for one run (`--full`): `#5 listening (context "start")` → `#6 active ("prompt")` → `#9 active ("tool:Bash")` → `#11 listening ("")`.
  `--idle vela --wait 180` started right after launch and returned **in 2 s with event #5**, the start event, not the real finish.
  Run again after the agent had finished, it returned **at once, again with #5**. So it matches the event history, not only new events.
  `--idle vela --after <now>` correctly waited for #11.
  So the original `HcomBackend.wait` would have treated every iteration as finished the moment it launched. It needed to ignore `context == "start"`, or wait with `--after`/`--sql` from a point after the `active`/`prompt` event.
  `--after` on its own, from launch time, isn't enough: #5 is after launch too.
- Event timestamps: streamlined output has `ts` like `2026-11-23T19:26:21` (UTC, no zone); `--full` has `2026-11-23T19:26:21.378778+00:00`.

## Notes for the guide and the code

- **Windows 11 Home:** the Hyper-V fallback needs Pro, so it isn't available on this laptop. If WSL2 proves unreliable here, the fallback would need a Pro upgrade or a different hypervisor.
- **Docker Desktop is installed on this laptop** (its `docker-desktop` distro exists). `.wslconfig` limits apply to it too. The legion uses its own Docker Engine inside `legion`, as the guide says.
- **Distro hostname** follows the Windows computer name. Only the Tailscale name (`legion-laptop`) is set by the guide.
- **`hcom events --idle` on timeout** prints `{"timed_out":true}` on stdout and exits 1.

## Backend changes made from these findings

`HcomBackend` (`src/wire_legion/backends/hcom.py`) now matches hcom 0.7.31 as observed; covered by `tests/test_hcom_backend.py`:
- `start` reads the name from `names[0]`, and first records the newest event id (`hcom events --all --last 1`), because the event history outlives agents and an earlier agent's idle event could otherwise match.
- `wait` runs `hcom events --idle <name> --sql "id > <that id> AND json_extract(data, '$.context') != 'start'" --wait N`.
  It reads a timeout from `{"timed_out":true}` in the output, not from the exit code or elapsed time.
  Both `--sql` conditions were checked on a live agent: `id > <start event>` waited for the real finish, and the `context != 'start'` filter skipped the start event.
- `tokens` counts **everything that uses the plan's 5-hour and weekly limits** (owner's decision): every token type, every model, every API call. Its source is Claude Code's own `cost-state` record in `~/.claude/projects/*/<session>.jsonl` (or under `$CLAUDE_CONFIG_DIR`). It sums `inputTokens + outputTokens + cacheReadInputTokens + cacheCreationInputTokens` over every model in `modelUsage`, for every session id the agent's status events name.
  `thinkingTokens` is not added again: it is a subset of `outputTokens`. The per-call `output_tokens_details.thinking_tokens` (201) sits inside `output_tokens` (282).
  If a session has no `cost-state` record (the process was killed hard), it falls back to `hcom transcript <name> 1- --detailed --json`, which is a lower bound.
- The driver (`loop.py`) now reads tokens **after** stopping the agent. Claude Code writes `cost-state` only when it exits: 0 records while the agent sat idle, 1 after `hcom kill`. `tokens` polls for up to 15 s for it.

Why not hcom's transcript: it matches Claude Code's per-call `usage` exactly for the main conversation, but it misses everything else.

| Run | hcom transcript (main conversation) | `cost-state` (everything) | What the transcript missed |
|---|---|---|---|
| `lezu` (sleep 8, say hi) | 136,375 | 184,644 | more Opus input/cache read, Haiku session title (1,185 in / 23 out) |
| `lori` (one subagent) | 89,784 | 122,620 | the subagent's 31,520 cache write and output, Haiku title |
| `rezo` (one subagent, real backend, driver order) | 89,766 | **122,305** (what `tokens` returned) | the same |

**Budget:** with everything counted, even a trivial run is about 120k–450k tokens, mostly `cache_read`. The old default `token_budget` of 400,000 per loop would have tripped in the first minute of real work.
Measured from the `cost-state` totals of 18 real interactive Claude Code sessions on the laptop:
- median 72M tokens per session, 90th percentile 164M;
- about 2M tokens per minute of model time;
- 99% cache reads.

A full 25-minute iteration is therefore about 30M. The default is now **150,000,000 per loop** (about 5 full iterations), in `spec.py`, `breaker.py`, `guardrails/caps.toml` and `templates/spec.json`.
Revisit it with the pilot's real per-iteration numbers (the `tokens` field in each iteration's log entry).

## Found while checking subagent usage: idle does not always mean done

When an agent starts a subagent, Claude Code runs it **in the background** by default: the tool result was "Async agent launched", and the subagent's `meta.json` has `"requestShape":"background"`.
The main agent then **ends its turn** to wait ("I've started the subagent. Once it finishes I'll post its result in hcom."), and hcom reports `listening`.
`HcomBackend.wait` returns `idle` at that point, and the driver stops the agent. In the `rezo` run that killed the subagent 1.4 s in, after one API call, and the agent never sent its message.
So any iteration in which an agent used a background subagent, or a shell command with `run_in_background`, ended early.

**Fix: the driver waits for the work, and Claude Code's defaults stay as they are.** Turning background work off was rejected. The only switch found, `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS`, appears to cover all background work, so it would also stop agents leaving a dev server or a long test run in the background. It would make legion agents behave differently from normal Claude Code use for no token or quality gain.

How Claude Code 2.1.330 logs background work in the session log (`~/.claude/projects/*/<session>.jsonl`), seen in a run with both kinds:
- **Started:** a tool result whose `toolUseResult` has `"status":"async_launched"` and an `agentId` (subagent), or a `backgroundTaskId` (shell command).
- **Finished:** an entry with `"origin":{"kind":"task-notification",…}` whose message contains `<task-id>ID</task-id>`. It appeared for both kinds. A finished subagent's `subagents/agent-<id>.meta.json` also gets `"finished": true`.
- That run's agent went idle **three times**: after starting both, after the subagent reported back, and after the shell command finished and it had sent its message. Only the last was the real end.

`HcomBackend.wait` now checks the session log at each idle. If background work is still pending, it keeps waiting for the next idle.
- **Subagents** are waited for until the iteration timeout; they always finish.
- **Background shell commands** may never finish (a dev server, a watcher). Once only those are left, the agent gets `shell_task_grace_s`, default 10 min. If it doesn't wake by then, the iteration counts as done.
- The overall iteration timeout still wins.

Live check with the real backend, using the same prompt (background `sleep 20` plus a subagent): `wait` skipped the idles at events #85 and #90. It returned `idle` after 31.7 s, on #95, the idle that followed the agent's hcom message (#94). `tokens` then reported 450,639 for that 4-turn run.

The parsing depends on Claude Code's internal log format, so `legion doctor` now warns when the installed Claude Code isn't 2.1.330, the version it was checked on (`VERIFIED_CLAUDE_VERSION` in `hcom.py`). Not yet checked: what the log shows when a background task is stopped with TaskStop rather than finishing. If no notification is written, a stopped subagent would hold the wait until the timeout.

## Running on the Pro plan only: usage limits, no billed usage

The owner runs the legion on a claude.ai **Pro** subscription, never on billed usage. Checked in the distro:
- `claude auth status` shows `authMethod: claude.ai` and `subscriptionType: pro`.
- None of `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_USE_BEDROCK` or `CLAUDE_CODE_USE_VERTEX` is set, and there is no `apiKeyHelper`.
- `legion doctor` now prints the sign-in and plan, and fails if any of those billing paths appears.
- One path it can't see: **usage credits (extra usage)** is an account setting. With it on, work continues past a limit and is billed. Keep it off in claude.ai.

**What happens at a limit (Claude Code 2.1.330):**
- The agent's screen shows `You've hit your <limit name> · resets <time>`, or `You're out of usage …`.
- The old `USAGE_LIMIT_PATTERN` (`usage limit|limit reached|limit will reset|resets at \d`) **did not match that**, so a real limit would have looked like a normal finish. The pattern now matches it (tested against those strings).
- Claude Code has its own wait-and-resume for an open session. It's untested here, because triggering it means spending the plan's quota, and the driver doesn't rely on it.

**Reset times:** Claude Code gives a `statusLine` command `rate_limits.five_hour` and `rate_limits.seven_day`, each `{used_percentage, resets_at}` (epoch seconds), for claude.ai subscribers.
- The per-task settings now run `guardrails/hooks/rate_limits.py` as the status line. It saves them to `.legion/ratelimits.json`, a read-only control file for the agent, and shows `legion · 5h N% · 7d N%` in the pane.
- Checked live with the full per-task settings: the pane showed `legion · 5h 54% · 7d 9%`, and the file held both windows with their reset times.

**The driver now:**
- **At a limit:** waits until the full window's reported reset plus 2 minutes, then retries the iteration. For the weekly limit that can be days. If the reset time is unknown, it falls back to the 60-minute wait.
- **Before each iteration:** doesn't start one while the 5-hour window is at least 95% used, or the weekly window is full. It waits for the reset first.
- **During a wait:** sleeps in 1-minute steps, so `legion pause` still stops it.
- **Pausing for good:** only after 6 limit hits in a row with no finished iteration in between.
- **Settings:** all of these are in `guardrails/caps.toml` under `[limits]`.

Note: these Phase 0 checks had used 54% of the 5-hour window and 9% of the week by the time of that reading.
