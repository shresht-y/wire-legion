# Wire Legion

A self-improving fleet of Claude Code loop agents. A foreman reads your GitHub Issues, writes a task
spec, and sends a legionnaire to run a loop on it: build, test, verify, plan, research, vault or retro.
Agents live in [herdr](https://herdr.dev) panes and are wired together with [hcom](https://github.com/aannoo/hcom).
Every night the retro loop proposes small, evidence-backed changes to the agents' playbooks as a PR you approve.

> Status: **pre-alpha, private dogfooding.** The loop driver, guardrails and loop templates work and are tested;
> the foreman automation, GitHub board sync, pause/resume across machines and the dashboard are being built.

## Ideas
- **Control flow lives in code, not in the model.** The `legion` driver owns iterations, timeouts,
  budgets and the circuit breaker. The model does one iteration at a time.
- **Ralph loops with fresh context.** Each iteration is a new Claude Code process; state carries over
  only through `.legion/progress.md` and git. Long contexts degrade; files don't.
- **Done means the driver agrees.** The driver re-runs the spec's checks itself and verifies the
  acceptance claims. Tests are written by the `test` loop and protected from the `build` loop.
- **Self-improvement by delta, gated by evidence.** Learned rules carry ids and helped/misled counts;
  retro may only add, edit or retire rules, never rewrite a playbook.
- **Guardrails travel with every agent.** A per-task Claude Code settings file (deny rules, hooks,
  OS sandbox on Linux) is passed with `--settings` to each launch.
- **Machines are interchangeable.** All state lives in git and GitHub, so the legion can pause on one host
  and resume on another.

## Install (development)
```bash
git clone <this repo> && cd wire-legion
uv run --group dev pytest        # run the tests
uv tool install --editable .     # puts `legion` on your PATH
legion doctor                    # checks claude, hcom, herdr, git, gh
legion init-config ~/wire-legion-config
```
Host setup (WSL2 on Windows, Tailscale, herdr, hcom): [docs/host-setup.md](docs/host-setup.md).

## Running one loop by hand
```bash
mkdir -p ~/wire-legion-config/tasks/RootNote-123
cp templates/spec.json ~/wire-legion-config/tasks/RootNote-123/spec.json   # then edit it
legion validate ~/wire-legion-config/tasks/RootNote-123/spec.json
git -C ~/legion/repos/RootNote worktree add ~/legion/worktrees/RootNote/123 -b legion/123-short-name
legion spawn ~/wire-legion-config/tasks/RootNote-123 --worktree ~/legion/worktrees/RootNote/123
```
`legion pause` stops loops at their next iteration boundary; `legion resume` clears it; `legion status` lists outcomes.

## Layout
| Path | What |
|---|---|
| `src/wire_legion/loop.py` | the loop driver |
| `src/wire_legion/breaker.py` | circuit breaker (no progress, same error, token budget) |
| `src/wire_legion/backends/` | how an iteration's agent is started, awaited and stopped (hcom, herdr) |
| `src/wire_legion/guardrails.py` | renders the per-task settings file |
| `loops/` | loop templates; each ends with a retro-managed `## Learned rules` section |
| `supervisors/foreman.md` | the foreman's instructions |
| `guardrails/` | base permission rules, hooks, default caps |
| `templates/` | spec, issue and daily report templates |

Your own projects, specs, run records and reports live in a separate private repo (`legion init-config`).

## License
MIT
