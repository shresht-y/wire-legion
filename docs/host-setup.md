# Host setup: WSL2 on Windows (Phase 0)

The legion runs in its own WSL2 distro, `legion`, on a Windows machine you keep using as normal. Nothing gets wiped.
The same steps work on both hosts:

| | Old laptop (main host) | Desktop (dev machine, optional worker, trip host) |
|---|---|---|
| `.wslconfig` | `memory=12GB`, `processors=4`, `vmIdleTimeout=-1` | `memory=16GB` of 31; `vmIdleTimeout=-1` only before a trip |
| Loops at once | 1–2 | 2–3 |
| Tailscale | **on Windows**, `legion-laptop` (Praetorium's engine runs there) | **on Windows**, `legion-desktop` |
| SSH to the distro | port 2222 (Windows' `tailscale serve` forwards it), always | port 2222, only before a trip |
| Keepalive task (step 4) | enabled | registered **disabled**; enabled only before a trip |

The desktop is your everyday machine. You write Wire Legion's code there (see [development.md](development.md)), and its distro runs the legion only when you lend it or travel. See [Before a trip](#before-a-trip-desktop).

About an hour per host. **(Windows)** steps run in an admin PowerShell; **(legion)** steps run inside the distro.
Items marked **VERIFY** are untested assumptions: record what you see in the config repo's `docs/phase0-findings.md`.

If WSL2 turns out to be unreliable as a host (it keeps shutting down, or the networking won't cooperate),
use the [Hyper-V fallback](#fallback-hyper-v-vm) at the end.

---

## 1. Windows settings (Windows)

**Power (laptop):** never sleep on AC, and closing the lid does nothing:
```powershell
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
powercfg /setactive SCHEME_CURRENT
```
Then set Windows Update **active hours** (Settings → Windows Update → Advanced options) to cover when you want it running.

**Auto sign-in (laptop):** the keepalive task in step 4 runs at logon, so after a reboot Windows must sign in on its own.
Use Sysinternals **Autologon** (it stores the password encrypted, unlike `netplwiz`). If the option is missing,
turn off *Settings → Accounts → Sign-in options → "For improved security, only allow Windows Hello sign-in"* first.
Trade-off: anyone with physical access to the laptop gets a signed-in session. Keep BitLocker on.

## 2. Create the distro (Windows)

```powershell
wsl --update
wsl --install -d Ubuntu-24.04 --name legion
```
Create the user `legion` when asked. **VERIFY** `--name` (needs a recent WSL). If it isn't recognised:
```powershell
wsl --install -d Ubuntu-24.04 --no-launch
wsl --export Ubuntu-24.04 $env:TEMP\ubuntu.tar
wsl --import legion C:\WSL\legion $env:TEMP\ubuntu.tar
```
(An imported distro starts as root: create `legion` with `adduser legion && usermod -aG sudo legion` and set it as the default user in step 3.)

`%UserProfile%\.wslconfig` applies to **every** WSL distro on the machine, including any you use yourself:
```ini
[wsl2]
memory=12GB              # desktop: 16GB, and no processors= line
processors=4
vmIdleTimeout=-1         # don't shut the VM down when idle (desktop: leave commented until a trip)
```
Run `wsl --shutdown` after changing it. If Docker Desktop is installed, its distro shares this VM and these limits.

A distro made with `--no-launch` (as on both hosts) has only root: create the user with
`wsl -d legion -u root -- adduser --disabled-password --gecos "" legion` and `usermod -aG sudo legion`.
Its password stays locked, so `sudo` doesn't work. Do admin work from Windows with `wsl -d legion -u root -- …`,
or set a password with `wsl -d legion -u root -- passwd legion` if you want `sudo` over SSH.

## 3. Isolate the distro (legion)

`/etc/wsl.conf` (`sudo nano /etc/wsl.conf`):
```ini
[boot]
systemd=true

[automount]
enabled=false            # agents can't see C:

[interop]
enabled=false            # agents can't run Windows programs
appendWindowsPath=false

[user]
default=legion
```
Then from Windows: `wsl --terminate legion`, and open it again with `wsl -d legion`.

Check:
```bash
ls /mnt/c          # nothing there (or "No such file or directory")
cmd.exe            # command not found
systemctl is-system-running   # "running" or "degraded"
```
Disabling interop only stops Linux from launching Windows programs. Windows can still start commands inside the distro, which the keepalive in step 4 relies on.

## 4. Keep it running (Windows)

`vmIdleTimeout=-1` alone isn't reliably enough, so keep a process alive in the distro from a logon task:
```powershell
$action   = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless wsl.exe -d legion --exec sleep infinity"
$trigger  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "Legion keepalive" -Action $action -Trigger $trigger -Settings $settings
Start-ScheduledTask -TaskName "Legion keepalive"
# desktop: instead of starting it, turn it off until a trip
# Disable-ScheduledTask -TaskName "Legion keepalive"
```
`ExecutionTimeLimit` zero matters: by default Task Scheduler kills tasks after 72 hours.
**VERIFY** that `conhost --headless` keeps the window hidden. If a console window appears, use a `.vbs` launcher instead.

Check: close every WSL terminal, wait 30 minutes, then `wsl -l -v` still shows `legion` as **Running**.

## 5. Base packages (legion)

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y git curl build-essential jq bubblewrap socat mosh openssh-server docker.io docker-compose-v2
sudo usermod -aG docker legion          # log out and back in afterwards
curl -LsSf https://astral.sh/uv/install.sh | sh
# GitHub CLI: https://github.com/cli/cli/blob/trunk/docs/install_linux.md
gh auth login        # a fine-grained token; see "The legion's GitHub token" below
gh auth setup-git    # git uses that token for GitHub
# the agents' commit identity: your GitHub no-reply address links commits to your account without exposing your email
git config --global user.name "Wire Legion"
git config --global user.email "$(gh api user --jq '"\(.id)+\(.login)@users.noreply.github.com"')"
```
### The legion's GitHub token
Create a fine-grained token (GitHub → Settings → Developer settings → Fine-grained tokens):
- **Repository access:** only select repositories: your config repo, wire-legion (the retro loop's PRs) and each
  repo you onboard. Add each new repo here when you onboard it.
- **Repository permissions:**
  - Contents: read and write (clone, push `legion/*` branches);
  - Issues: read and write (read tasks, comment, set `legion:*` labels);
  - Pull requests: read and write (open PRs, read reviews);
  - Actions and Commit statuses: read (CI results for review). Fine-grained tokens can't read check runs, so
    `gh pr checks` fails with "Resource not accessible by personal access token". Read CI through Actions instead:
    `gh run list --commit <sha>` and `gh run view <id> --json jobs`;
  - Metadata: read (added automatically).
- **Nothing else.** Leave Workflows off in particular: GitHub then refuses any push that changes
  `.github/workflows/`, which is the one server-side block a free private repo gets. Administration, Secrets and the
  rest stay off too.

Fine-grained tokens can't reach Projects owned by a user account, so this token can't update the board. The board
adapter needs its own credential; see `docs/phase1-findings.md`.

`bubblewrap` and `socat` are what Claude Code's sandbox needs. Use Docker Engine inside the distro, not Docker Desktop:
Docker Desktop shares its engine with every distro.

**SSH:** key-only login.
```bash
mkdir -p ~/.ssh && chmod 700 ~/.ssh
# paste your desktop's and phone's public keys into ~/.ssh/authorized_keys
sudo tee /etc/ssh/sshd_config.d/legion.conf >/dev/null <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
EOF
sudo systemctl enable --now ssh
```

## 6. Tailscale (private network, free)

**Tailscale on Windows, on both hosts** (`winget install Tailscale.Tailscale`, sign in, then `tailscale set --hostname legion-laptop`, or `legion-desktop`).
- **Why Windows:** on the laptop, Praetorium's engine runs natively on Windows, with the vault (decided 2026-12-03); the desktop is also the dev machine. Both need Windows itself on the tailnet, and [Tailscale says not to run it on Windows and inside WSL 2 together](https://tailscale.com/kb/1295/install-windows-wsl2).
- **The distro's outbound traffic** (an agent calling the engine, a worker calling the laptop) goes through Windows' Tailscale via WSL's NAT. Name lookups work too: WSL's DNS tunnelling passes MagicDNS names such as `legion-laptop` through (verified 2026-11-23; on the laptop, 2026-12-03).
- **Inbound SSH to the distro:** `tailscale serve --bg --tcp 2222 tcp://localhost:22` on Windows forwards the tailnet's port 2222 to WSL's localhost forwarding, and from there to the distro's sshd: `ssh -p 2222 legion@legion-laptop`, and port 2222 in Termius. SSH works, mosh doesn't (UDP isn't forwarded). On the laptop it stays on; on the desktop, only for a trip. The name's port 22 is Windows' own.
- **Moving a host's Tailscale from the distro to Windows** (the laptop, 2026-12-03): Windows joins as a new machine (`legion-laptop-windows`) while the distro holds the name. Run `sudo tailscale logout` and `sudo systemctl disable --now tailscaled` in the distro, remove its machine in the admin console, then `tailscale set --hostname legion-laptop` on Windows. Clients that knew `legion-laptop` on port 22 hold the distro's key under that name: remove it (`ssh-keygen -R legion-laptop`), and check the fingerprint on the first connection to port 2222.
- The distro keeps the Tailscale package (`tailscaled` disabled) as a fallback.

On both, turn on **Disable key expiry** for the machine in the Tailscale admin console (Machines → ⋯). Keys otherwise expire after 180 days, even on a machine that's always online.

Two desktop designs were dropped on 2026-11-23:
- Tailscale on Windows plus mirrored networking and Hyper-V firewall rules: mirrored mode would also change networking for Docker Desktop, which shares the WSL VM.
- Tailscale inside the desktop's distro: Windows couldn't reach the laptop for development.

Never open the router to it, and never use Tailscale Funnel. Nothing should be reachable from the public internet.

**Phone:** Tailscale app plus **Termius**. Add the host using its tailnet name, port 2222, user `legion` and your key.

## 7. Agent tools (legion)

```bash
curl -fsSL https://claude.ai/install.sh | bash -s 2.1.330   # Claude Code, pinned (see below)
claude                                             # log in once, run /sandbox to confirm the sandbox is available, then exit
curl -fsSL https://herdr.dev/install.sh | sh       # herdr
uv tool install hcom==0.7.31                       # not uvx: unsupported since 0.7.31
herdr integration install claude
hcom config terminal --info                        # confirm the herdr preset is listed, then:
hcom config terminal herdr
hcom config auto_subscribe blocked,stopped,collision
```
Record `herdr --version`, `hcom --version` and `claude --version` in the config repo's `docs/phase0-findings.md`.

In `~/.claude/settings.json` (user scope, `legion` user only), merged into what `herdr integration install` wrote:
```json
{ "permissions": { "denyInsteadOfPrompting": true }, "env": { "DISABLE_AUTOUPDATER": "1" } }
```
- `denyInsteadOfPrompting`: an unattended agent gets a "no" instead of sitting at an approval prompt.
- `DISABLE_AUTOUPDATER`: Claude Code updates itself on first run (the desktop jumped from 2.1.330 to 2.1.331 at login). The hcom backend parses Claude Code's session log, checked on `VERIFIED_CLAUDE_VERSION` in `backends/hcom.py`, and `legion doctor` warns on any other version. After setting it, rerun the pinned installer.
  Upgrade on purpose: rerun the backend checks in the config repo's `docs/phase0-findings.md`, then bump `VERIFIED_CLAUDE_VERSION` and the version here.

## 8. Run herdr as a service (legion)

```bash
sudo loginctl enable-linger legion
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/herdr.service <<'EOF'
[Unit]
Description=herdr server (legion session)

[Service]
Environment=HERDR_SESSION=legion
ExecStart=%h/.local/bin/herdr server
Restart=on-failure

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload && systemctl --user enable --now herdr
```
A `legion.service` (board watcher and resume on boot) is added in Phase 2.

## 9. Install the legion (legion)

```bash
mkdir -p ~/legion
git clone https://github.com/<you>/wire-legion ~/legion/wire-legion
uv tool install --editable ~/legion/wire-legion
git clone https://github.com/<you>/wire-legion-config ~/wire-legion-config
# Praetorium's `prae`: every agent reads the knowledge vault, and the vault loop writes it, through it.
# If the repo is private, the token needs read access to it.
git clone https://github.com/<you>/praetorium ~/legion/praetorium
uv tool install --editable ~/legion/praetorium
echo 'export LEGION_CONFIG=~/wire-legion-config' >> ~/.bashrc
echo 'export HERDR_SESSION=legion' >> ~/.bashrc     # herdr/hcom commands typed here reach the service's session
. ~/.bashrc
```

Then point the legion at Praetorium's engine (`praetoriumd`). It runs natively on the hub's Windows, with the vault on
Windows' disk (decided 2026-12-03), and agents everywhere reach it over the tailnet. Every agent this host launches
gets these variables in its settings:
- `PRAETORIUM_URL` and `PRAETORIUM_TOKEN`: `prae` sends every command to the engine. Make the token on the hub with
  `praetoriumd token new --label "legion <host>"`. The vault loop won't start without them.
- `PRAETORIUM_VAULT`: only on a host that holds the vault, which is the hub's Windows (`windows-worker.md`, step 10).
  The vault guardrail then denies agents every way into that folder but `prae`, and `prae` reads it directly while
  the engine is down. A distro doesn't hold the vault, and its agents can't see `C:` at all (automount is off), so
  leave it unset here.

They go in one file only you can read. The shell and the herdr service (step 8) both load it, so `legion spawn` sees
them wherever it runs. The token also ends up in each task's `settings.json`, which the driver writes owner-only and
lists in that task folder's `.gitignore`.
```bash
mkdir -p ~/.config/legion ~/.config/systemd/user/herdr.service.d
install -m 600 /dev/null ~/.config/legion/praetorium.env
printf '%s\n' 'PRAETORIUM_URL=http://legion-laptop:7341' 'PRAETORIUM_TOKEN=<the token>' \
  > ~/.config/legion/praetorium.env
echo 'set -a; . ~/.config/legion/praetorium.env; set +a' >> ~/.bashrc
printf '[Service]\nEnvironmentFile=%%h/.config/legion/praetorium.env\n' \
  > ~/.config/systemd/user/herdr.service.d/praetorium.conf
systemctl --user daemon-reload && systemctl --user restart herdr
. ~/.bashrc
legion doctor        # shows the engine
```

**Trust each repository once.** Claude Code asks whether to trust a folder the first time it starts in one, and an
agent can't answer: the launch stops there, and hcom reports it blocked. A loop's worktree inherits its clone's
answer, so trust each clone in `~/legion/repos/` once per host (`legion onboard` lists it): run `claude` there,
choose "Yes, I trust this folder", and exit. Trusting the parent folder doesn't carry over.

The vault loop needs no clone of a project: it works in its own workspace repository, which holds only its notes.
Make it once, and trust it the same way:
```bash
git init -q -b main ~/legion/repos/vault-loop
git -C ~/legion/repos/vault-loop commit -q --allow-empty -m "vault loop workspace"
cd ~/legion/repos/vault-loop && claude     # "Yes, I trust this folder", then /exit
```
Each vault task gets a linked worktree of it, under `~/legion/worktrees/vault-loop/`.

## 10. Check it works

From your desktop or phone, over Tailscale:
```bash
ssh -p 2222 legion@legion-laptop               # or legion-desktop, before a trip
herdr session attach legion                    # Ctrl+b q detaches
herdr --remote legion-laptop --session legion  # from a desktop with herdr installed. VERIFY through port 2222
```
Inside the distro:
```bash
hcom claude --terminal herdr --hcom-prompt "say hi in hcom, then stop"   # opens a herdr pane
hcom list                                                                # note the agent's name
hcom events --idle <name> --wait 120; echo "exit=$?"                     # record the exit code
```
Reboot Windows. After it signs in automatically, `systemctl --user status herdr` shows it running, with no terminal open.

## 11. Back it up (Windows)

```powershell
wsl --export legion D:\Backups\legion-phase0.tar
Start-ScheduledTask -TaskName "Legion keepalive"   # the export stops the distro; this starts it again
```
`wsl --import legion C:\WSL\legion D:\Backups\legion-phase0.tar` rolls the whole host back. (Desktop: `C:\Backups\legion-desktop-phase0.tar`; it has no D:.)
Each host was set up separately. To seed one host from the other's tar instead, import it, then run `tailscale logout` and `tailscale up` with the new hostname so the two don't share a tailnet identity, and redo step 2's `.wslconfig` and step 4.

## Before a trip (desktop)

The desktop's distro normally stops seconds after you close it. To run the legion there while you're away:
1. On the laptop: `wsl -d legion -- legion pause`, and let the current iteration finish (or just shut the laptop down).
2. On the desktop:
   - Uncomment `vmIdleTimeout=-1` in `%UserProfile%\.wslconfig`, then run `wsl --shutdown`.
   - Run `Enable-ScheduledTask -TaskName "Legion keepalive"`, then `Start-ScheduledTask -TaskName "Legion keepalive"`.
   - Update the distro's code: `.\scripts\deploy.ps1 -DesktopDistro` (pulls `main` and runs `legion doctor`). Then pull the config with `wsl -d legion -- bash -lc "git -C ~/wire-legion-config pull"`.
   - Open phone access: `tailscale serve --bg --tcp 2222 tcp://localhost:22` (undo with `tailscale serve reset` when you're back).
3. Set the desktop's power settings so it doesn't sleep on AC (step 1), and set up auto sign-in if it may reboot while you're away.
4. From your phone, check that Termius reaches `legion-desktop` on port 2222.
5. Phase 2: `legion resume --takeover` moves the paused tasks over.

When you're back: `Disable-ScheduledTask -TaskName "Legion keepalive"`, comment `vmIdleTimeout` out again, then `wsl --shutdown`.

## Planned shutdowns

Until Phase 2 adds `legion pause --now`, run `wsl -d legion -- legion pause` and wait for the current iteration to finish before shutting Windows down.
Phase 2 also adds a desktop shortcut, *Legion: pause & shut down*. Per-iteration checkpoints (also Phase 2) make a hard power-off lose at most the iteration in progress.

## Things to record in the config repo's `docs/phase0-findings.md`

- `wsl --install --name` worked, or the import route was needed.
- Keepalive: still running after 30 minutes with no terminals, and after a reboot plus auto sign-in.
- Desktop: SSH and mosh over mirrored networking plus Tailscale on Windows.
- `hcom claude … --json`: which field holds the agent name.
- `hcom events --idle <name> --wait N`: exit code on idle and on timeout.
- `hcom transcript <name> --detailed --json`: where token counts appear.
- Tool versions.

The hcom backend (`src/wire_legion/backends/hcom.py`) was adjusted to match what the laptop run found; see the config repo's `docs/phase0-findings.md`.

---

## Fallback: Hyper-V VM

Use this only if WSL2 can't be kept running or reached. It reserves fixed RAM, so give it about 10 GB on the 16 GB laptop.

1. Admin PowerShell: `Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V -All` (reboots once; needs Windows Pro).
2. Hyper-V Manager → *New → Virtual Machine*:
   - Generation 2, 4 vCPUs, 10 GB RAM with Dynamic Memory **off**, 80 GB disk, *Default Switch*.
   - Ubuntu Server 24.04 ISO; tick *Install OpenSSH server*; create the user `legion`.
3. VM *Settings → Automatic Start Action*: **Always start this virtual machine automatically**.
4. Inside the VM, follow steps 5–10 above (Tailscale inside the VM, as on the laptop).
5. Back it up with a Hyper-V checkpoint named `phase0-clean` instead of `wsl --export`.
