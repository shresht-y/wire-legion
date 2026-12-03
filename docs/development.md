# Developing Wire Legion

Code is written on the **desktop** (Windows) and run for real on the **laptop**, the main host (plan rev 8, §1c).
Unit tests run anywhere. The sandbox, herdr panes, hcom events and usage limits only behave as in production inside a `legion` distro.

## The loop

New work lands on `develop` first. `main` is the release branch: the default branch, the one people clone, and the
only one the laptop runs unattended. It gets only what you have tried on `develop` and found working. Both branches
take changes only through pull requests (owner decision 2026-12-02).

1. Start a branch from `develop` in `C:\Users\shres\Documents\GitHub\wire-legion`, then run the tests:
   ```powershell
   uv run pytest -q --basetemp "$env:TEMP\wl-pytest"
   ```
   `--basetemp` avoids a WinError 5 on `%TEMP%\pytest-of-<user>` on this PC.
2. Push it, open a pull request into `develop` (`gh pr create --base develop`), and merge it once CI passes.
3. Try it on the laptop: `.\scripts\deploy.ps1 -Ref develop`, between tasks.
4. Once it works, release: open a pull request from `develop` into `main`
   (`gh pr create --base main --head develop`), merge it, and tag the merge (`v<major>.<minor>.<patch>`).
5. Deploy `main` to the laptop. This also takes the laptop off `develop`:
   ```powershell
   .\scripts\deploy.ps1
   ```
   It runs [`scripts/deploy-remote.sh`](../scripts/deploy-remote.sh) on the host over SSH, which:
   - refuses if the host's checkout has local changes
   - runs `legion pause`, then waits (up to 45 min) until no loop is mid-iteration, because modules load lazily and a mid-run pull could mix old and new code
   - fast-forwards to `origin/main`, and reinstalls only if `pyproject.toml` changed (the install is editable)
   - runs `legion doctor`, then `legion resume`, unless the host was already paused before the deploy
   Or skip this step and let the scheduled deploy pick it up (below).
6. Watch it run: `ssh legion@legion-laptop`, then `legion status --watch` or `herdr session attach legion`.

## Scheduled deploy

The main host also checks for new code by itself: every 3 hours, and once on wake if a check was missed while it was
off. A check is one `git fetch`; when `origin/main` hasn't moved, it does nothing. When it has, it runs
`deploy-remote.sh` in unattended mode: same steps as above, except that if loops are still mid-iteration after
45 minutes it resumes the legion and tries again at the next check, instead of leaving it paused.
It skips while the checkout is on another branch (a deliberate `-Ref` deploy).
`deploy.ps1` is still the way to deploy *now*.

Install it once on the host (as `legion`):
```bash
systemctl --user link ~/legion/wire-legion/systemd/legion-autodeploy.service
systemctl --user enable --now ~/legion/wire-legion/systemd/legion-autodeploy.timer
systemctl --user list-timers legion-autodeploy.timer     # next check
journalctl --user -u legion-autodeploy -n 20             # what the last checks did
```
The unit files are linked from the checkout, so a deploy that changes them needs `systemctl --user daemon-reload`.

**Other targets:**
- `-Ref <branch>` tries a pushed branch on the laptop. Do this on purpose and between tasks only; the laptop otherwise runs `main` only.
- `-DesktopDistro` updates the desktop's own distro (before lending it, or before a trip).

## Access from the desktop

- Tailscale runs on the desktop's Windows (`legion-desktop`). See [host-setup.md](host-setup.md) step 6.
- The desktop's SSH key is `%USERPROFILE%\.ssh\id_ed25519` (`desktop-dev`, no passphrase; the hosts are reachable only over the tailnet).
  Its public half is in `wire-legion-config/access/keys/desktop-dev.pub`. On each host, add it to the keys allowed to log in:
  ```bash
  git -C ~/wire-legion-config pull -q && cat ~/wire-legion-config/access/keys/desktop-dev.pub >> ~/.ssh/authorized_keys
  ```
  To add a passphrase later: `ssh-keygen -p -f $HOME\.ssh\id_ed25519`, and load the key into the Windows `ssh-agent` service, so `deploy.ps1` still runs without a prompt.
