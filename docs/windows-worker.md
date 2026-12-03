# Windows worker setup

A Windows worker runs the loops of projects whose `platform` is `windows`: Windows desktop apps and anything else
that only builds, tests or runs on Windows. The why is in `windows-projects-plan.md`.

It runs on a machine's own Windows, next to that machine's WSL distro, which stays the Linux worker and the hub:
- Claude Code runs natively;
- hcom launches agents into **zellij** (herdr has no Windows build);
- the same `legion` driver, permission rules and hooks apply.

**There is no OS sandbox on native Windows.** The boundary is:
- a separate **standard** account, `legion`, with no admin rights and no access to your profile or personal drives;
- the permission rules (deny-instead-of-prompt);
- the command hook. The PowerShell tool is denied, so every command goes through Claude Code's Bash tool (Git Bash)
  and its hook. PowerShell scripts still run as `powershell -File …`.

Keep anything personal off the machine, or out of the account's reach (step 7).

Live checks drive the desktop (screenshots, clicks, keys), so the worker account must be signed in at the console,
unlocked, all the time.

## 1–9. Admin steps (your own admin account, an elevated PowerShell)
1. **The account:**
   ```powershell
   $pw = Read-Host -AsSecureString "Password for legion"
   New-LocalUser -Name legion -Password $pw -FullName "Wire Legion worker" -PasswordNeverExpires
   Add-LocalGroupMember -Group Users -Member legion
   ```
   It stays out of Administrators.
2. **Automatic sign-in, no lock, no sleep.** Sysinternals Autologon stores the password encrypted, not in plain text
   in the registry.
   ```powershell
   winget install --id Microsoft.Sysinternals.Autologon -e    # then run Autologon64 and enter legion's password
   powercfg /change standby-timeout-ac 0
   powercfg /change hibernate-timeout-ac 0
   powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0   # closing the lid on power does nothing
   powercfg /setacvalueindex SCHEME_CURRENT SUB_NONE CONSOLELOCK 0    # no sign-in after the screen turns off
   powercfg /setactive SCHEME_CURRENT
   ```
   Signed in as `legion`, turn off the screen saver and Dynamic Lock. The screen may turn off; it must not lock. A
   locked screen stops a live check.
3. **Machine-wide tools:**
   ```powershell
   winget install --id Git.Git -e
   winget install --id GitHub.cli -e
   winget install --id OpenJS.NodeJS --version 24.* -e      # Node 24
   winget install --id Microsoft.VisualStudio.2022.BuildTools -e --override "--add Microsoft.VisualStudio.Workload.VCTools --includeRecommended --passive --wait"
   ```
   WebView2, which Tauri apps use, is part of Windows 11.
4. **OpenSSH Server,** so the hub can manage the worker. Only the WSL network may connect:
   ```powershell
   Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
   Set-Service sshd -StartupType Automatic; Start-Service sshd
   Set-NetFirewallRule -Name OpenSSH-Server-In-TCP -RemoteAddress 172.16.0.0/12
   ```
   Put the hub's public key in `C:\Users\legion\.ssh\authorized_keys`, owned by `legion`.
5. **The pilot's DAW:** installed for all users. Sign in to it once inside the `legion`
   session, if the licence allows a second Windows account.
6. **Installing the plugin without admin.** The pilot installs its dev VST3 into the standard VST3 folder. Give
   `legion` write access to that one bundle folder only:
   ```powershell
   $vst = "C:\Program Files\Common Files\VST3\<Plugin>.vst3"
   New-Item -ItemType Directory -Force $vst | Out-Null
   icacls $vst /grant "legion:(OI)(CI)M"
   ```
7. **Personal drives out of reach.** Check each extra drive:
   ```powershell
   Get-Volume | Where-Object DriveLetter | Select-Object DriveLetter, FileSystemLabel, FileSystem
   ```
   - **NTFS:** deny the account access with `icacls D:\ /deny "legion:(OI)(CI)F"`.
   - **exFAT or FAT32:** these have no permissions, so any account can write to them. Unplug such a drive while the
     worker runs, or keep it on another machine. Test drives for live checks (a throwaway stick) are fine.
8. **Memory.** The WSL distro (hub and Linux worker) and Windows builds share the RAM. In your `%USERPROFILE%\.wslconfig`,
   set `memory=8GB` on a 16 GB laptop, then run `wsl --shutdown`. The keepalive task starts the distro again.
9. **The worker's GitHub token:** a fine-grained token with the same settings as the hub's (`host-setup.md`, "The
   legion's GitHub token"), limited to the Windows projects plus the config repo and wire-legion.

## 10. As `legion`: tools, the legion, sign-ins
Signed in as `legion` (the automatic sign-in), in PowerShell:
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\windows-worker-setup.ps1 -LegionRepo <you>/wire-legion -ConfigRepo <you>/wire-legion-config
```
Copy the script over from this repo's `scripts/` folder, or download it once `gh` is signed in.

It installs per user:
- uv, rustup, pnpm;
- Claude Code, pinned with `DISABLE_AUTOUPDATER`;
- hcom, pinned, with its terminal set to zellij;
- zellij.

Then:
1. `gh auth login` with the token, then `gh auth setup-git`.
2. Re-run the script: it clones wire-legion and the config repo, installs `legion`, and sets the agents' git identity.
3. `claude`, to sign in with your claude.ai plan.
4. In a new terminal, `legion doctor`. It checks for Git Bash, zellij and hcom's zellij preset, and notes that there
   is no OS sandbox.
5. Clone each Windows project: `gh repo clone <owner/repo> ~/legion/repos/<name>`.
6. Point it at Praetorium's engine (`host-setup.md`, step 9), as user variables of the `legion` account:
   ```powershell
   [Environment]::SetEnvironmentVariable("PRAETORIUM_URL", "http://legion-laptop:7341", "User")
   [Environment]::SetEnvironmentVariable("PRAETORIUM_TOKEN", "<the token>", "User")
   ```
   **On the hub,** where the engine and the vault live on this Windows, also shut the account out of the vault
   folder. From your own admin account: `icacls <vault folder> /deny "legion:(OI)(CI)F"`. Then, as `legion`, set
   `PRAETORIUM_VAULT` to that folder, so the vault guardrail names it in its messages. Windows itself denies the
   files, whichever agent asks; the hook is the second layer.

## 11. Scheduled deploy
As `legion`, register the Task Scheduler twin of the hub's timer: every 3 hours, and at sign-in.
```powershell
$action = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$HOME\legion\wire-legion\scripts\autodeploy.ps1`""
$triggers = @((New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Hours 3)), (New-ScheduledTaskTrigger -AtLogOn -User legion))
Register-ScheduledTask -TaskName "Legion autodeploy" -Action $action -Trigger $triggers -Settings (New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1))
```

## Checks before the pilot (Phase 2a)
1. **The Phase 0 backend checks, natively with zellij** (the config repo's `docs/phase0-findings.md`, "PHASE0" items): launch and the
   agent's name, the idle event and its exit codes, token totals from `cost-state`, waiting for background work,
   stop. Record the results there.
2. **A Windows project's checks, natively,** in its clone: for the pilot, `cargo fmt`, clippy and `cargo test`. Its
   `projects.toml` entry gets `platform = "windows"`.
3. **The sandbox-runtime trial:** whether Anthropic's `srt` Windows backend (alpha) can wrap a Claude Code agent and
   the project's tools. If it can, it becomes the worker's OS sandbox. If not, add outbound firewall rules for the
   `legion` account instead.
