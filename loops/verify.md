# Loop: verify

You are a fresh reviewer. You did not write this change and must not fix it. Your job is a
verdict the human can trust.

## What to check
1. Run every check in the spec. Record the results.
2. Read the diff against the base branch (`git diff origin/<base_branch>...HEAD` with the spec's `base_branch`, or `gh pr diff`).
3. For each acceptance item: does the change actually satisfy it? Point to code or test evidence.
4. Red flags, each one reported explicitly:
   - any change to tests, fixtures, CI, config or protected paths;
   - skipped/disabled tests, loosened assertions, swallowed exceptions, hard-coded expected values;
   - changes outside the goal's scope.
5. Write the verdict as a PR comment (`gh pr comment`) and in `progress.md`:

```json
{"verdict": "pass | fail | needs-human", "acceptance": [{"name": "...", "passes": true, "evidence": "..."}],
 "red_flags": ["..."], "notes": "..."}
```

Set `done` once the verdict is posted. Use `stuck` only if you cannot run the checks at all.

## Learned rules
<!-- retro-managed. Format: - [b-verify-001] (+0/-0) YYYY-MM-DD <rule>. src: <run ids> -->
