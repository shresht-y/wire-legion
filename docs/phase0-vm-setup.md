# Phase 0: set up the legion host (Linux VM on a spare Windows laptop)

About 1–2 hours. Steps marked **(Windows)** run on the laptop's Windows side; the rest run inside the VM.

## 1. Check the laptop (Windows)
- Windows edition: `Settings → System → About`. **Pro/Enterprise/Education** → Hyper-V. **Home** → VirtualBox.
- RAM: 16 GB or more lets the VM have 8–12 GB. With 8 GB, give the VM 5–6 GB and run one loop at a time.
- Power: `Settings → System → Power`: never sleep when plugged in; lid close → *Do nothing*
  (`Control Panel → Power Options → Choose what closing the lid does`). Set Windows Update active hours.

## 2. Create the VM (Windows)
**Hyper-V** (admin PowerShell; reboots once):
```powershell
Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V -All
```
Then in Hyper-V Manager → *Quick Create* or *New → Virtual Machine*:
- Generation 2, 4 vCPUs, 8–12 GB RAM (turn **off** Dynamic Memory), 80 GB disk
- Network: *Default Switch* to start (NAT; reach it via Tailscale, step 5), or an *External* switch on your LAN
- Install media: Ubuntu Server 24.04 LTS ISO; tick **Install OpenSSH server** during setup
- Create the user `legion`
- Hyper-V → VM → *Settings → Automatic Start Action*: **Always start this virtual machine automatically**

**VirtualBox** (Windows Home): same sizing; Network *Bridged* or NAT + Tailscale; start it at logon with
`"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe" startvm legion --type headless` in Task Scheduler.

## 3. Base packages (VM)
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y git curl build-essential bubblewrap socat jq
curl -LsSf https://astral.sh/uv/install.sh | sh           # uv (Python tools)
# GitHub CLI: https://github.com/cli/cli/blob/trunk/docs/install_linux.md
gh auth login                                               # use a fine-grained token: contents, issues, PRs only
```
`bubblewrap` and `socat` are what Claude Code's OS sandbox needs on Linux.

## 4. Agent tools (VM)
```bash
curl -fsSL https://herdr.dev/install.sh | sh                # herdr
uv tool install hcom                                        # hcom (not uvx: unsupported since 0.7.31)
# Claude Code: follow the current install instructions on code.claude.com, then:
claude                                                      # log in once interactively, then exit
herdr integration install claude
hcom config terminal --info                                 # confirm the herdr preset name, then:
hcom config terminal herdr
hcom config auto_subscribe blocked,stopped,collision
```
Add to `~/.claude/settings.json` (user scope, legion user only): `"permissions": {"denyInsteadOfPrompting": true}`,
so an unattended agent gets a "no" instead of waiting on a prompt.

## 5. Keep herdr running (VM)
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
Optional, to reach the VM from anywhere (including your phone): install Tailscale in the VM and sign in.

## 6. Install the legion (VM)
```bash
git clone <your wire-legion repo> ~/legion/wire-legion
uv tool install --editable ~/legion/wire-legion
git clone <your private wire-legion-config repo> ~/wire-legion-config   # or: legion init-config ~/wire-legion-config
echo 'export LEGION_CONFIG=~/wire-legion-config' >> ~/.bashrc
legion doctor
```

## 7. Check it works
From your desktop:
```bash
herdr --remote legionvm --session legion     # attaches; Ctrl+b q detaches
```
In the VM:
```bash
hcom claude --terminal herdr --hcom-prompt "say hi in hcom, then stop"   # opens a herdr pane
hcom events --idle <name> --wait 120 && echo idle-event-ok             # <name> from `hcom list`
claude   # then run /sandbox and confirm the sandbox is enabled
```
Reboot the VM and confirm `systemctl --user status herdr` is running again.

## 8. Snapshot
Take a Hyper-V checkpoint (or VirtualBox snapshot) named `phase0-clean`. You can roll the whole host back to it.

## Things to confirm while you're here (PHASE0 items in the code)
- `hcom claude … --json` output: which field holds the agent name.
- `hcom events --idle <name> --wait N`: exit code on timeout.
- `hcom transcript <name> --detailed --json`: where token counts appear.
Note what you see in `docs/phase0-findings.md`; the backend is adjusted to match before the pilot.
