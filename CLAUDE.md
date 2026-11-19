# Wire Legion: notes for Claude working on this repo

This repo is the `legion` CLI and harness. It is meant to be open-sourced: no personal paths,
names or project details in code, docs or tests. Personal config belongs in the private
`wire-legion-config` repo.

- Plan of record: the approved plan (rev 4) is summarised in the DevVault hub note `Projects/wire-legion.md`.
- Python 3.11+, standard library only at runtime. Tests: `uv run --group dev pytest`.
- Control flow belongs in the driver (`src/wire_legion/loop.py`), never in prompts.
  Anything that limits agents (caps, breaker, guardrails) must be enforced by code and covered by a test.
- Hooks in `guardrails/hooks/` must stay standard-library-only scripts that read hook JSON on stdin.
- Loop templates in `loops/`: the text above `## Learned rules` is the fixed part (changed only by a human PR);
  the `## Learned rules` section is managed by the retro loop through ADD/EDIT/RETIRE deltas.
- Commands that depend on hcom/herdr output shapes are marked `PHASE0`; confirm them on a real host
  before relying on them.
