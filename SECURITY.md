# Security

## Reporting a vulnerability
Please don't open a public issue. Report it privately with **Report a vulnerability** on this repository's Security
tab. Wire Legion is pre-alpha and has no supported versions yet: fixes land on `develop` and reach `main` with the
next release.

## Security review rules

Wire Legion runs coding agents on its owner's machines. The threat that matters most is **not** an outside attacker:
it is an agent that has been misled (by a web page, an issue, a note or a repo it works on) and now tries to exceed
what it was given. **Agents are not trusted**; the owner and the loop driver are. An agent's limits are its per-task
settings file (deny rules, hooks, the OS sandbox on Linux), the MCP config passed with `--strict-mcp-config`, and the
driver itself. Review every change as if one of the agents were hostile.

### Severity
- **P0:** an agent can escape a boundary below, run commands or reach data it shouldn't, change its own limits, or
  leak a secret.
- **P1:** a boundary holds only by luck or by a prompt, or a hardening below is weakened.
- Name the boundary broken, the exact input or command that breaks it, and the test that would prove the fix.

### Check
- **Hooks fail closed:** bad JSON, a missing field or an exception means deny.
- **`check_command.py` can't be bypassed:** shell chaining, subshells, quoting, escapes, environment variables,
  aliases, `bash -c`, `eval`, PowerShell. Only `git push` to `legion/*` or `HEAD` passes; `--all`, `--mirror`,
  deletes and force pushes (`--force`, `--force-with-lease`, `+refspec`) are refused; a push runs alone.
- **`vault_access.py` fence:** no Read, Edit, Write, Grep, Glob or shell route into the vault path, in any spelling
  (relative, `..`, symlink, junction, UNC, `\\wsl$`, 8.3 short names, letter case, forward slashes).
- **Agents can't change their own limits:** no write access from inside a task to its settings file, the hooks,
  `caps.toml`, the loop templates' fixed text, `supervisors/` or `.github/`.
- **Secrets:** the legion's GitHub token and `PRAETORIUM_TOKEN` stay out of git, run records, reports, logs and
  prompts. A new place they could land is P0.
- **`legion onboard` reads untrusted repos.** Nothing from a repo's manifests or files becomes a shell command
  without the owner reviewing it first (the plan is shown; `--apply` is a separate step). The generated
  `legion-guard.yml` runs on `pull_request_target` and must **never check out or run the PR's code**.
- **Deploy and autodeploy** fast-forward to `origin/main` only, refuse a dirty checkout, and never run code from
  another branch unattended.
- **GitHub Actions:** no `pull_request_target` job that checks out PR code; third-party actions pinned; workflow
  permissions as narrow as the job needs.

### Don't report
- Windows workers having no OS sandbox (they rely on a separate account and the firewall, by design).
- Theoretical issues with no path from an agent or untrusted repo content to the code in question.
