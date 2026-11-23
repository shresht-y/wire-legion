# Phase 0 findings

Results of following [`host-setup.md`](host-setup.md) on the **laptop** host
(16 GB RAM, Windows 11 Home, `memory=12GB`, Tailscale inside the distro, sshd on port 22).
Date: 2026-11-23.

Status key: **PASS** confirmed on this host · **PARTIAL** some of it confirmed · **PENDING** needs a human step first · **N/A** not for this host.

## VERIFY items

| Item | Status | Result |
|---|---|---|
| `wsl --install -d Ubuntu-24.04 --name legion` | **PASS** | Worked as written after `wsl --update` (WSL 3.0.5). The import route was not needed. `--no-launch` also works with `--name`. |
| `conhost --headless` keeps the keepalive window hidden | **PASS** | No process in the keepalive tree (`conhost` → `wsl.exe` → `wslhost`) owns a window. Confirm by eye that nothing flashed at logon. |
| Keepalive: still running after 30 min with no terminals | **PASS, with a caveat** | After 33 min `wsl -l -v` shows `legion` **Running**, and the keepalive's `sleep infinity` had been up 33:20, so the distro never restarted. Caveat: setup commands were still running in the distro for the first ~20 min, so only the last ~13 min were truly idle. Rerun once with nothing touching WSL (overnight is easiest). |
| Keepalive: running after a reboot plus auto sign-in | **PENDING** | Needs step 1 (power, Autologon) and a reboot. Check `wsl -l -v` and `systemctl --user status herdr` afterwards. |
| Desktop: SSH and mosh over mirrored networking + Tailscale on Windows | **N/A** | Desktop host only. |
| `hcom claude … --json`: which field holds the agent name | **PASS** | The name is in **`names[0]`**: `{"action":"launch","batch_id":"…","errors":[],"failed":0,"launched":1,"log_files":[],"names":["hana"],"readiness":null,"requested":1,"tag":"p0","tool":"claude"}`. `launched` is a **count**, not a list. `hcom list` shows the agent as `p0-hana` (tag prefix); `hcom kill hana` accepted the bare name. **`HcomBackend.start` doesn't read `names`, so it raises "returned no agent name" today.** |
| `hcom events --idle <name> --wait N`: exit code on idle and on timeout | **PARTIAL** | Timeout: prints `{"timed_out":true}` on stdout and exits **1**. Seen for a nonexistent name and for a real agent that never reached idle (`--wait 180`, `15`, `10`; each returned right at the limit). Exit code on idle: **not seen yet**, because the test agent stopped at Claude Code's folder-trust prompt (see below). |
| `hcom transcript <name> --detailed --json`: where token counts appear | **PENDING** | For the agent stuck at the trust prompt: exit 1, `No model transcript is registered for hana`. Needs an agent that actually runs. |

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

1. **Windows settings: PENDING (human).** Power settings and Autologon change system and sign-in security settings, so they were left for the owner to do by hand.
2. **Distro: done.** `wsl --update`, `.wslconfig` written (`memory=12GB`, `processors=4`, `vmIdleTimeout=-1`). Inside the distro `nproc` = 4 and `free` shows about 11 GiB, so the limits apply.
   The `legion` user was created as root (`adduser --disabled-password`, added to `sudo`) because `--no-launch` skips the first-run prompt. **It has no password yet**, so `sudo` won't work as `legion` until one is set (`wsl -d legion -u root passwd legion`).
3. **Isolation: PASS.** `/etc/wsl.conf` as in the guide (written without the inline `#` comments). After `wsl --terminate`: `/mnt/c` exists but is empty, `cmd.exe` is "command not found", `systemctl is-system-running` = `running`, default user is `legion`.
4. **Keepalive: done.** The task registered and started from a **non-elevated** PowerShell; admin wasn't needed for a logon task for your own user.
5. **Base packages: done.** All apt packages, `legion` in the `docker` group (Docker Engine works as `legion` without sudo), uv, gh from GitHub's apt repo. `bwrap --unshare-all` works, so the sandbox prerequisites are there.
   sshd: key-only drop-in in place; `sshd -T` shows `port 22`, `passwordauthentication no`, `kbdinteractiveauthentication no`, `permitrootlogin no`. `~/.ssh/authorized_keys` exists but is **empty**: add the desktop and phone keys.
6. **Tailscale: PASS.** Signed in; `tailscale status` shows `legion-laptop` on the tailnet. SSH from the desktop or phone over it isn't tested yet (no keys in `authorized_keys`).
7. **Agent tools: installed; Claude Code logged in.** `/sandbox` result not recorded here. `herdr integration install claude` added a SessionStart hook to `~/.claude/settings.json`; `denyInsteadOfPrompting: true` was merged into the same file rather than overwriting it. hcom: `herdr` preset listed and set; `auto_subscribe` = `blocked,stopped,collision`.
8. **herdr service: PASS.** Linger enabled; `herdr.service` is active (user unit).
9. **Install the legion: PARTIAL.** Both repos are private, so they can't be cloned until `gh auth login` is done in the distro. To get `legion doctor` running, `~/legion/wire-legion` was seeded from a git bundle of `main` (origin set to the GitHub URL, so `git pull` works after `gh auth login`). `uv tool install --editable` and `legion doctor` passed. The config repo isn't cloned yet.
10. **End-to-end check: PARTIAL.** `hcom claude --terminal herdr` launched an agent into a herdr pane once a workspace existed. It stopped there, at the trust prompt (see Blockers). SSH and attaching over Tailscale need authorized keys first.
11. **Backup: PENDING.** Do this once steps 1–10 pass.

## Blockers found running the step 10 pilot

- **The herdr service starts with no workspace, so hcom can't open a pane.** The first launch failed with:
  `Terminal launch failed (exit code 1): {"error":{"code":"workspace_not_found","message":"no active workspace"},"id":"cli:tab:create"}`.
  `HERDR_SESSION=legion herdr workspace create --cwd <dir>` fixed it. The guide (step 8) and the Phase 2 `legion.service`, or `legion doctor`/the driver, need to create a workspace after the server starts, or check that one exists.
  Not yet checked: whether the workspace survives a `herdr.service` restart.
- **Claude Code's folder-trust prompt blocks unattended launches.** Even with `HCOM_AUTO_TRUST_WORKSPACE=true` (hcom's default), the agent launched with `--dir ~/phase0-test` stopped at "Is this a project you created or one you trust?". It never processed the prompt, so it would sit there until the iteration timeout.
  While it was stuck there, `hcom list` showed it as `listening`, but `hcom events --idle` did not fire.
  So every directory the legion launches agents into must be trusted first. Simplest: a human runs `claude` once in each one and accepts. Deciding whether `legion` should do this itself is a design question for the plan, not something to settle here.
  Rerun the pilot after trusting `~/phase0-test` to fill in the idle exit code and transcript token fields.

## Notes for the guide and the code

- **Windows 11 Home:** the Hyper-V fallback needs Pro, so it isn't available on this laptop. If WSL2 proves unreliable here, the fallback would need a Pro upgrade or a different hypervisor.
- **Docker Desktop is installed on this laptop** (its `docker-desktop` distro exists). `.wslconfig` limits apply to it too. The legion uses its own Docker Engine inside `legion`, as the guide says.
- **Distro hostname** follows the Windows computer name. Only the Tailscale name (`legion-laptop`) is set by the guide.
- **`hcom events --idle` on timeout** prints `{"timed_out":true}` on stdout and exits 1. `HcomBackend.wait` decides timeout by elapsed time; checking for `timed_out` in the output would be more robust.
- **Open question for the pilot:** `hcom events` queries the event history. Check whether `--idle <name> --wait N` returns at once on an *earlier* `listening` event for that agent (for example the one right after launch, before the prompt is processed), or only waits for a new one. If it matches history, `wait` needs `--after <launch time>`.