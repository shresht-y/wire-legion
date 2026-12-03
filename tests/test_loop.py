import json
from pathlib import Path

import pytest

from wire_legion.backends import AgentHandle, WaitResult
from wire_legion.loop import LoopDriver, Outcome
from wire_legion.spec import TaskSpec


class FakeBackend:
    """Plays a script: each step is (wait_result, status_dict_or_None, tokens)."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.started = []
        self.stopped = []
        self._workdir = None

    def start(self, *, name_hint, workdir, prompt, settings_path):
        assert Path(settings_path).exists()
        assert (Path(workdir) / ".legion" / "prompt.md").exists()
        self._workdir = Path(workdir)
        self.started.append(name_hint)
        return AgentHandle(name=name_hint)

    def wait(self, agent, timeout_s):
        wait, status, self._tokens = self.steps.pop(0)
        if status is not None:
            (self._workdir / ".legion" / "status.json").write_text(json.dumps(status))
        return wait

    def tokens(self, agent):
        return self._tokens

    def stop(self, agent):
        self.stopped.append(agent.name)


def spec(**overrides):
    data = {
        "loop": "build", "project": "Demo", "issue": 7, "goal": "add a thing",
        "acceptance": [{"name": "thing exists", "passes": False}],
        "checks": ["pytest"], "max_iterations": 6,
    }
    data.update(overrides)
    return TaskSpec.from_dict(data)


def make_driver(tmp_path, steps, commits, failures, **kwargs):
    worktree = tmp_path / "wt"
    worktree.mkdir()
    commit_iter = iter(commits)
    fail_iter = iter(failures)
    backend = FakeBackend(steps)
    driver = LoopDriver(
        spec=kwargs.pop("task_spec", None) or spec(),
        task_dir=tmp_path / "task",
        worktree=worktree,
        backend=backend,
        checks_runner=lambda cmds, wt, log_path=None: next(fail_iter),
        head_commit=lambda wt: next(commit_iter),
        linux_sandbox=False,
        **kwargs,
    )
    return driver, backend


DONE = {"state": "done", "summary": "built it", "acceptance": [{"name": "thing exists", "passes": True}]}
CONT = {"state": "continue", "summary": "working"}


def test_done_after_progress(tmp_path):
    driver, backend = make_driver(
        tmp_path,
        steps=[(WaitResult.IDLE, CONT, 100), (WaitResult.IDLE, DONE, 100)],
        commits=["c0", "c1", "c2"],
        failures=[["pytest"], []],
    )
    report = driver.run()
    assert report.outcome == Outcome.DONE
    assert report.iterations == 2 and report.tokens == 200
    assert backend.stopped == backend.started  # every iteration's process was stopped
    saved = json.loads((tmp_path / "task" / "report.json").read_text())
    assert saved["outcome"] == "done"
    assert len((tmp_path / "task" / "iterations.jsonl").read_text().splitlines()) == 2


def test_false_done_is_rejected_with_driver_note(tmp_path):
    driver, _ = make_driver(
        tmp_path,
        steps=[(WaitResult.IDLE, DONE, 10), (WaitResult.IDLE, DONE, 10)],
        commits=["c0", "c1", "c2"],
        failures=[["pytest"], []],
    )
    report = driver.run()
    assert report.outcome == Outcome.DONE and report.iterations == 2
    assert "Driver note" in (tmp_path / "task" / "progress.md").read_text()


def test_impossible_task_trips_breaker_before_cap(tmp_path):
    driver, _ = make_driver(
        tmp_path,
        steps=[(WaitResult.IDLE, CONT, 10)] * 6,
        commits=["c0"] * 7,
        failures=[["pytest"]] * 6,
    )
    report = driver.run()
    assert report.outcome == Outcome.STUCK
    assert "no new commit" in report.reason
    assert report.iterations == 3


def test_agent_reports_stuck(tmp_path):
    driver, _ = make_driver(
        tmp_path,
        steps=[(WaitResult.IDLE, {"state": "stuck", "summary": "need an API key decision"}, 10)],
        commits=["c0", "c0"],
        failures=[["pytest"]],
    )
    report = driver.run()
    assert report.outcome == Outcome.STUCK and "API key" in report.reason


def test_missing_status_counts_as_continue(tmp_path):
    driver, _ = make_driver(
        tmp_path,
        steps=[(WaitResult.IDLE, None, 10), (WaitResult.IDLE, DONE, 10)],
        commits=["c0", "c1", "c2"],
        failures=[[], []],
    )
    assert driver.run().outcome == Outcome.DONE


def test_pause_stops_at_iteration_boundary(tmp_path):
    calls = {"n": 0}

    def paused():
        calls["n"] += 1
        return calls["n"] > 1

    driver, backend = make_driver(
        tmp_path,
        steps=[(WaitResult.IDLE, CONT, 10)] * 3,
        commits=["c0", "c1"],
        failures=[[]],
        is_paused=paused,
    )
    report = driver.run()
    assert report.outcome == Outcome.PAUSED
    assert len(backend.started) == 1


def test_usage_limit_waits_without_spending_an_iteration(tmp_path):
    slept = []
    driver, backend = make_driver(
        tmp_path,
        steps=[(WaitResult.USAGE_LIMIT, None, 0), (WaitResult.IDLE, DONE, 10)],
        commits=["c0", "c1"],
        failures=[[]],
        sleep=slept.append,
        usage_limit_wait_s=5,
    )
    report = driver.run()
    assert report.outcome == Outcome.DONE and report.iterations == 1
    assert slept == [5]
    assert len(backend.started) == 2


def test_blocked_escalates(tmp_path):
    driver, _ = make_driver(tmp_path, steps=[(WaitResult.BLOCKED, None, 0)], commits=["c0"], failures=[])
    assert driver.run().outcome == Outcome.BLOCKED


def test_resume_carries_progress_from_task_dir(tmp_path):
    task = tmp_path / "task"
    task.mkdir()
    (task / "progress.md").write_text("# earlier machine\n- step 1 done\n")
    driver, _ = make_driver(
        tmp_path, steps=[(WaitResult.IDLE, DONE, 1)], commits=["c0", "c1"], failures=[[]],
    )
    driver.run()
    prompt = (tmp_path / "wt" / ".legion" / "prompt.md").read_text()
    assert "step 1 done" in prompt


def test_research_loop_not_tripped_by_missing_commits(tmp_path):
    research = spec(loop="research", checks=[], acceptance=[], max_iterations=5)
    driver, _ = make_driver(
        tmp_path,
        steps=[(WaitResult.IDLE, CONT, 1)] * 4 + [(WaitResult.IDLE, {"state": "done", "summary": "answered"}, 1)],
        commits=["c0"] * 6,
        failures=[[]] * 5,
        task_spec=research,
    )
    report = driver.run()
    assert report.outcome == Outcome.DONE and report.iterations == 5


@pytest.mark.parametrize("bad", ['{"state": "finished"}', "not json"])
def test_invalid_status_is_continue(tmp_path, bad):
    driver, _ = make_driver(tmp_path, steps=[], commits=["c0"], failures=[])
    driver.prepare()
    (driver.control / "status.json").write_text(bad)
    assert driver._read_status()["state"] == "continue"


def test_tokens_are_read_after_the_agent_stops(tmp_path):
    # Claude Code writes its complete usage totals when it exits, so the driver must stop first.
    driver, backend = make_driver(tmp_path, steps=[(WaitResult.IDLE, DONE, 100)], commits=["c0", "c1"], failures=[[]])
    order = []
    wait, tokens, stop = backend.wait, backend.tokens, backend.stop
    backend.wait = lambda a, t: (order.append("wait"), wait(a, t))[1]
    backend.tokens = lambda a: (order.append("tokens"), tokens(a))[1]
    backend.stop = lambda a: (order.append("stop"), stop(a))[1]
    driver.run()
    assert order == ["wait", "stop", "tokens"]


# ---------- the Claude plan's usage limits: wait for the reset, then carry on ----------
NOW = 1_800_000_000.0


class FakeTime:
    """A clock that moves forward as the driver sleeps."""

    def __init__(self):
        self.now = NOW
        self.slept = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def save_rate_limits(tmp_path, **windows):
    control = tmp_path / "wt" / ".legion"
    control.mkdir(parents=True, exist_ok=True)
    record = {"seen_at": NOW, **{name: {"used_percentage": used, "resets_at": NOW + in_s}
                                 for name, (used, in_s) in windows.items()}}
    (control / "ratelimits.json").write_text(json.dumps(record))


def limit_then_done(tmp_path, backend, **windows):
    """The first wait hits the limit; the status line has just recorded the windows."""
    wait = backend.wait

    def hit(agent, timeout):
        result = wait(agent, timeout)
        if result == WaitResult.USAGE_LIMIT:
            save_rate_limits(tmp_path, **windows)
        return result
    backend.wait = hit


def logged(tmp_path, event):
    lines = (tmp_path / "task" / "iterations.jsonl").read_text().splitlines()
    return [e for e in map(json.loads, lines) if e.get("event") == event]


def test_usage_limit_waits_until_the_reported_reset(tmp_path):
    t = FakeTime()
    slept = t.slept
    driver, backend = make_driver(tmp_path, steps=[(WaitResult.USAGE_LIMIT, None, 0), (WaitResult.IDLE, DONE, 10)],
                                  commits=["c0", "c1"], failures=[[]], sleep=t.sleep, clock=t.clock)
    limit_then_done(tmp_path, backend, five_hour=(100, 3 * 3600))
    report = driver.run()
    assert report.outcome == Outcome.DONE and report.iterations == 1 and len(backend.started) == 2
    assert sum(slept) == 3 * 3600 + 120 and max(slept) <= 60  # until the reset plus the margin, in short steps
    assert logged(tmp_path, "usage_limit")[0]["resets_at"] == NOW + 3 * 3600


def test_weekly_limit_waits_for_the_weekly_reset(tmp_path):
    t = FakeTime()
    slept = t.slept
    driver, backend = make_driver(tmp_path, steps=[(WaitResult.USAGE_LIMIT, None, 0), (WaitResult.IDLE, DONE, 10)],
                                  commits=["c0", "c1"], failures=[[]], sleep=t.sleep, clock=t.clock)
    limit_then_done(tmp_path, backend, five_hour=(100, 3600), seven_day=(100, 3 * 86400))
    assert driver.run().outcome == Outcome.DONE
    assert sum(slept) == 3 * 86400 + 120


def test_no_new_iteration_when_the_five_hour_window_is_nearly_used(tmp_path):
    t = FakeTime()
    slept = t.slept
    driver, backend = make_driver(tmp_path, steps=[(WaitResult.IDLE, DONE, 10)], commits=["c0", "c1"],
                                  failures=[[]], sleep=t.sleep, clock=t.clock)
    save_rate_limits(tmp_path, five_hour=(96, 600), seven_day=(40, 86400))
    assert driver.run().outcome == Outcome.DONE
    assert sum(slept) == 600 + 120
    assert logged(tmp_path, "usage_wait")[0]["window"] == "five_hour"


def test_a_window_that_has_already_reset_is_ignored(tmp_path):
    slept = []
    driver, _ = make_driver(tmp_path, steps=[(WaitResult.IDLE, DONE, 10)], commits=["c0", "c1"], failures=[[]],
                            sleep=slept.append, clock=lambda: NOW)
    save_rate_limits(tmp_path, five_hour=(100, -60))
    assert driver.run().outcome == Outcome.DONE and slept == []


def test_pause_works_during_a_long_usage_wait(tmp_path):
    slept = []
    driver, backend = make_driver(tmp_path, steps=[(WaitResult.USAGE_LIMIT, None, 0)], commits=["c0"], failures=[],
                                  sleep=slept.append, clock=lambda: NOW, is_paused=lambda: len(slept) >= 3)
    limit_then_done(tmp_path, backend, five_hour=(100, 3 * 3600))
    report = driver.run()
    assert report.outcome == Outcome.PAUSED and len(slept) == 3


def test_live_file_shows_the_running_iteration_and_is_removed_at_the_end(tmp_path):
    seen = []
    driver, backend = make_driver(
        tmp_path,
        steps=[(WaitResult.IDLE, CONT, 100), (WaitResult.IDLE, DONE, 50)],
        commits=["c0", "c1", "c2"],
        failures=[["pytest"], []],
        clock=lambda: NOW,
    )
    live = tmp_path / "task" / "live.json"
    original_wait = backend.wait
    backend.wait = lambda agent, timeout_s: (seen.append(json.loads(live.read_text())), original_wait(agent, timeout_s))[1]
    report = driver.run()
    assert report.outcome == Outcome.DONE
    assert [s["iteration"] for s in seen] == [1, 2]
    assert all(s["state"] == "running" and s["iteration_started"] == NOW for s in seen)
    assert [s["tokens"] for s in seen] == [0, 100]  # tokens of the finished iterations of this run
    assert seen[0]["worktree"] == str(tmp_path / "wt") and seen[0]["max_iterations"] == 6
    assert not live.exists()
    assert json.loads((tmp_path / "task" / "report.json").read_text())["worktree"] == str(tmp_path / "wt")


def test_live_file_shows_a_usage_wait(tmp_path):
    t = FakeTime()
    states = []
    live = tmp_path / "task" / "live.json"

    def sleep(seconds):
        states.append(json.loads(live.read_text()))
        t.sleep(seconds)

    driver, _ = make_driver(tmp_path, steps=[(WaitResult.IDLE, DONE, 10)], commits=["c0", "c1"],
                            failures=[[]], sleep=sleep, clock=t.clock)
    save_rate_limits(tmp_path, five_hour=(96, 600), seven_day=(40, 86400))
    assert driver.run().outcome == Outcome.DONE
    assert states[0]["state"] == "usage_wait" and states[0]["window"] == "five_hour"
    assert states[0]["wait_until"] == NOW + 600 + 120


def test_the_control_files_stay_out_of_git(tmp_path):
    import subprocess
    driver, _ = make_driver(tmp_path, [], [], [], task_spec=spec(loop="vault"))
    subprocess.run(["git", "init", "-q", str(driver.worktree)], check=True)
    driver.prepare()
    exclude = (driver.worktree / ".git" / "info" / "exclude").read_text(encoding="utf-8").splitlines()
    assert "/.legion/" in exclude
    assert "/.praetorium/" not in exclude  # the vault loop's worktree no longer holds the vault


def test_the_vault_loop_makes_progress_without_commits(tmp_path):
    # It writes through Praetorium's engine, whose git sync commits, so an iteration without a commit is normal.
    driver, _ = make_driver(
        tmp_path,
        steps=[(WaitResult.IDLE, CONT, 10)] * 4 + [(WaitResult.IDLE, {**DONE, "acceptance": []}, 10)],
        commits=["c0"] * 6,
        failures=[[]] * 5,
        task_spec=spec(loop="vault", checks=[], acceptance=[]),
    )
    report = driver.run()
    assert report.outcome == Outcome.DONE and report.iterations == 5
