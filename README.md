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
Developing Wire Legion (write on the desktop, deploy to the laptop): [docs/development.md](docs/development.md).

## Running one loop by hand
```bash
mkdir -p ~/wire-legion-config/tasks/my-app-123
cp templates/spec.json ~/wire-legion-config/tasks/my-app-123/spec.json   # then edit it
legion validate ~/wire-legion-config/tasks/my-app-123/spec.json
git -C ~/legion/repos/my-app worktree add ~/legion/worktrees/my-app/123 -b legion/123-short-name
legion spawn ~/wire-legion-config/tasks/my-app-123 --worktree ~/legion/worktrees/my-app/123
```
`legion pause` stops loops at their next iteration boundary; `legion resume` clears it.

## Seeing what the legion is doing
```bash
legion status            # one snapshot
legion status --watch    # redraw every 10 s until Ctrl+C (--watch 30 for every 30 s)
legion status --json     # the same snapshot as JSON, for scripts and the foreman
legion status --all      # also list every finished and not-yet-run task
```
It shows the Claude plan's 5-hour and weekly usage with their reset times, then each running loop: its task, the
current iteration and how long it has run, tokens used against the spec's `token_budget`, and the last few iteration
outcomes. Finished tasks follow with their outcome and reason. It fits a phone screen, so over SSH or mosh
(for example Termius on Tailscale) it is a quicker look than attaching to herdr.

The view only reads files; loops never depend on it. Its sources:
- `<task>/live.json`, written by the driver at each iteration start and removed when the loop ends. A loop whose
  driver process is gone (or, from another host, is well past its time limit) shows as `stale`.
- `<task>/iterations.jsonl` and `<task>/report.json`, written by the driver.
- `<worktree>/.legion/ratelimits.json`, written by the status-line hook; the freshest reading across tasks is shown.

Graphs and history are planned separately (Grafana, `legion dashboard`); this view is only the live state.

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
