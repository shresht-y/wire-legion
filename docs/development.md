# Developing Wire Legion

Code is written on the **desktop** (Windows) and run for real on the **laptop**, the main host (plan rev 8, §1c).
Unit tests run anywhere. The sandbox, herdr panes, hcom events and usage limits only behave as in production inside a `legion` distro.

## The loop

1. Work on a branch in `C:\Users\shres\Documents\GitHub\wire-legion`, then run the tests:
   ```powershell
   uv run pytest -q --basetemp "$env:TEMP\wl-pytest"
   ```
   `--basetemp` avoids a WinError 5 on `%TEMP%\pytest-of-<user>` on this PC.
2. Merge to `main` and push.
3. Deploy to the laptop:
   ```powershell
   .\scripts\deploy.ps1
   ```
   It runs [`scripts/deploy-remote.sh`](../scripts/deploy-remote.sh) on the host over SSH, which:
   - refuses if the host's checkout has local changes
   - runs `legion pause`, then waits (up to 45 min) until no loop is mid-iteration, because modules load lazily and a mid-run pull could mix old and new code
   - fast-forwards to `origin/main`, and reinstalls only if `pyproject.toml` changed (the install is editable)
   - runs `legion doctor`, then `legion resume`, unless the host was already paused before the deploy
4. Watch it run: `ssh legion@legion-laptop`, then `legion status --watch` or `herdr session attach legion`.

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
