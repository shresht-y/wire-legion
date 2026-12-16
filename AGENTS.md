# AGENTS.md

Wire Legion is the `legion` CLI and harness: a fleet of coding agents running in loops, driven by a deterministic
loop driver under guardrails enforced in code. Its agents keep knowledge in Praetorium
and reach the vault only through it.

The rules for every coding agent in this repo are in `CLAUDE.md`, the "Ideas" section of `README.md` and
`docs/development.md`; read them. A break of those rules is a review finding.

## Code Review Rules

### How to review
- Report **P0** and **P1** only.
  - **P0:** an agent can escape a limit or guardrail (tool or iteration caps, the circuit breaker, a denied command,
    the vault fence, a protected path); the driver can lose or corrupt task state; a security hole (see
    `SECURITY.md`).
  - **P1:** wrong behaviour in plausible cases, or a break of a rule below.
- Every comment names the file and line, says what goes wrong and in what case, and suggests the fix **and the
  regression test** it needs. A bug fix without a test that fails without it is itself P1.
- Read the code a change relies on, not just the diff.
- Plain, direct English. No praise, no summary of what the PR does, no style nits.

### Rules to check
- **Control flow belongs in the driver** (`src/wire_legion/loop.py`), never in a prompt or loop template.
- **Limits live in code:** a limit enforced only in a prompt or doc, or with no test that fails when it is removed,
  is P1.
- **Hooks in `guardrails/hooks/`** are standard-library scripts that read the hook JSON on stdin and **fail closed**.
  A hook that allows the call on bad input or an exception is P0.
- **Loop templates in `loops/`:** the text above `## Learned rules` changes only by a human PR. The retro loop may
  only ADD, EDIT or RETIRE rules inside `## Learned rules`; code that lets it touch anything else is P0.
- **Protected paths:** a PR touching `guardrails/`, `src/`, `.github/` or `supervisors/` needs the
  `human-approved-guardrails` label; say so in the review.
- **Branches:** legion branches and PRs target a project's base branch, never its release (default) branch.
- **State** lives in git, GitHub or the task folder, so `legion pause` / `legion resume --takeover` can move the fleet
  between machines. State kept anywhere else is P1.
- **`PHASE0`:** code that depends on hcom or herdr output shapes carries a `PHASE0` mark; an unmarked dependency is
  P1.
- **Standard library only at runtime** (Python 3.11+), and it must work on Python 3.11 and 3.13, Linux and Windows.
- **No personal data** in code, docs, tests or examples: names, email addresses, home paths, hostnames, IPs, tokens.
  Host-specific findings belong in the owner's private config repo.

### Don't flag
- The `## Learned rules` sections of loop templates (managed by the retro loop).
- Choices recorded as owner decisions in the docs, unless the change breaks them.
