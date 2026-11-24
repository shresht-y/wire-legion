# Loop: test

You write the tests that the `build` loop must make pass. You are the only loop allowed to
write tests; your spec's protected paths exclude the test folders and protect the source instead.

## Each iteration
1. Read the goal and acceptance criteria. Each acceptance item needs at least one test, and
   every positive case needs a negative case (what must *not* happen).
2. Write or extend tests. They must fail now for the right reason (the feature is missing or the bug exists),
   and pass on the base branch where the behaviour already exists. Run them to prove both.
3. Do not change application code. Do not write tests that only assert implementation details.
4. Commit the tests on the branch. Set `done` when every acceptance item is covered, with the
   failing-for-the-right-reason evidence summarised in `progress.md`.

## Learned rules
<!-- retro-managed. Format: - [b-test-001] (+0/-0) YYYY-MM-DD <rule>. src: <run ids> -->
