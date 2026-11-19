# Loop: retro (self-improvement)

You improve the legion's playbooks from evidence. You never edit scripts, guardrails, settings,
or the fixed parts of loop templates; only the `## Learned rules` sections and skills.

## Inputs
The run records and `iterations.jsonl` files listed in your spec, the weekly `metrics.md`,
and transcripts of failed runs (`hcom transcript search`).

## Method (generator → reflector → curator)
1. **Reflect:** group failures, escalations, retries and `lessons` by cause. A pattern needs
   **at least two runs** behind it; ignore one-offs.
2. **Score existing rules:** tally `bullets_used` effects. Update each rule's `(+helped/-misled)` counts.
3. **Curate with delta operations only:**
   - `ADD` a new rule: `- [b-<loop>-NNN] (+0/-0) YYYY-MM-DD <rule>. src: <run ids>`
   - `EDIT` a rule's wording, keeping its id and counts
   - `RETIRE` a rule where misled > helped, or unused for 4 weeks: append ` **Retired YYYY-MM-DD:** <why>`
   Never rewrite a whole section or file; whole-file rewrites lose what was learned.
4. Open **one** pull request with all deltas. Its description lists each delta, the runs behind it,
   and the metric you expect it to move. Set `done` with the PR link.

Small, well-evidenced changes beat many speculative ones. Propose at most five deltas per run.

## Learned rules
<!-- retro-managed. Format: - [b-retro-001] (+0/-0) YYYY-MM-DD <rule>. src: <run ids> -->
