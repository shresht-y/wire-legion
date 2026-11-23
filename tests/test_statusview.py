import io
import json
import re

from wire_legion import cli, statusview
from wire_legion.statusview import duration, render, snapshot, tokens

NOW = 1_800_000_000.0
HOST = "host-a"


def iso(epoch):
    from datetime import datetime, timezone

    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")


def make_task(cfg, name, spec=None, live=None, report=None, iterations=()):
    task = cfg / "tasks" / name
    task.mkdir(parents=True)
    (task / "spec.json").write_text(json.dumps({"loop": "build", "project": "Demo", "issue": 1, "max_iterations": 8,
                                                "iteration_timeout_min": 45, "token_budget": 1_000_000,
                                                **(spec or {})}))
    if live is not None:
        (task / "live.json").write_text(json.dumps(live))
    if report is not None:
        (task / "report.json").write_text(json.dumps(report))
    if iterations:
        (task / "iterations.jsonl").write_text("".join(json.dumps(e) + "\n" for e in iterations))
    return task


def make_worktree(tmp_path, name, seen_at, five=(40, NOW + 3600), seven=(12, NOW + 3 * 86400)):
    wt = tmp_path / name
    (wt / ".legion").mkdir(parents=True)
    (wt / ".legion" / "ratelimits.json").write_text(json.dumps({
        "seen_at": seen_at,
        "five_hour": {"used_percentage": five[0], "resets_at": five[1]},
        "seven_day": {"used_percentage": seven[0], "resets_at": seven[1]},
    }))
    return wt


def live(wt, **extra):
    return {"pid": 4321, "host": HOST, "worktree": str(wt), "loop": "build", "state": "running", "iteration": 3,
            "max_iterations": 8, "run_started": NOW - 3600, "tokens": 250_000, "token_budget": 1_000_000,
            "iteration_started": NOW - 720, "updated_at": NOW - 720, **extra}


ITERATIONS = [
    {"at": iso(NOW - 3000), "iteration": 1, "state": "continue", "summary": "scaffolded", "failed_checks": ["pytest"],
     "tokens": 100_000, "trip": None},
    {"at": iso(NOW - 2000), "iteration": 2, "event": "usage_limit", "wait_s": 600},
    {"at": iso(NOW - 800), "iteration": 2, "state": "continue", "summary": "added parser", "failed_checks": [],
     "tokens": 150_000, "trip": None},
]


def snap(cfg, alive=lambda pid: True):
    return snapshot(cfg, now=NOW, host=HOST, alive=alive)


def plain(text):
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_running_loop(tmp_path):
    cfg = tmp_path / "cfg"
    wt = make_worktree(tmp_path, "wt", seen_at=NOW - 120)
    make_task(cfg, "demo-1", live=live(wt), iterations=ITERATIONS)
    s = snap(cfg)
    task = s["tasks"][0]
    assert task["state"] == "running" and task["iteration"] == 3 and task["iteration_age_s"] == 720
    assert task["tokens"] == 250_000 and task["token_budget"] == 1_000_000
    assert [e.get("state") or e.get("event") for e in task["recent"]] == ["continue", "usage_limit", "continue"]
    assert s["plan"]["five_hour"]["used_percentage"] == 40 and s["plan"]["seen_ago_s"] == 120
    assert s["plan"]["five_hour"]["resets_in_s"] == 3600

    out = render(s, width=60)
    assert "demo-1  build  running" in out
    assert "iter 3/8 · 12m in" in out
    assert "tokens 250k / 1M (25%)" in out
    assert '#2 continue checks ok 150k "added parser"' in out
    assert "#1 continue failed pytest 100k" in out
    assert "5h ████░░░░░░  40%" in out and "(1h00m)" in out
    assert "7d █░░░░░░░░░  12%" in out
    assert out.index("#2 continue") < out.index("#1 continue")  # newest first


def test_json_snapshot_is_serialisable(tmp_path):
    cfg = tmp_path / "cfg"
    wt = make_worktree(tmp_path, "wt", seen_at=NOW)
    make_task(cfg, "demo-1", live=live(wt), iterations=ITERATIONS)
    json.dumps(snap(cfg))


def test_finished_and_not_run_tasks(tmp_path):
    cfg = tmp_path / "cfg"
    make_task(cfg, "old", report={"outcome": "stuck", "reason": "circuit breaker: no new commit in 3 iterations",
                                  "iterations": 4, "tokens": 9, "ended": iso(NOW - 7200)})
    make_task(cfg, "new", report={"outcome": "done", "reason": "built it", "iterations": 2, "tokens": 9,
                                  "ended": iso(NOW - 60)})
    make_task(cfg, "later")
    s = snap(cfg)
    assert [t["name"] for t in s["tasks"]] == ["new", "old", "later"]
    out = render(s)
    assert "no loops running" in out and "plan  no usage reading yet" in out
    assert "done        new  1m ago" in out and "circuit breaker" in out
    assert "later" not in out
    assert "not run: later" in render(s, show_all=True)


def test_only_latest_finished_tasks_without_all(tmp_path):
    cfg = tmp_path / "cfg"
    for n in range(7):
        make_task(cfg, f"t{n}", report={"outcome": "done", "reason": "", "ended": iso(NOW - n * 60)})
    out = render(snap(cfg))
    assert "t4" in out and "t5" not in out and "latest 5 of 7" in out
    assert "t6" in render(snap(cfg), show_all=True)


def test_dead_driver_on_this_host_is_stale(tmp_path):
    cfg = tmp_path / "cfg"
    make_task(cfg, "demo-1", live=live(tmp_path / "wt"))
    task = snap(cfg, alive=lambda pid: False)["tasks"][0]
    assert task["state"] == "stale" and "4321" in task["reason"]
    assert "0 running, 1 stale" in render(snap(cfg, alive=lambda pid: False))


def test_unseen_process_is_stale_only_past_its_deadline(tmp_path):
    cfg = tmp_path / "cfg"
    make_task(cfg, "fresh", live=live(tmp_path / "wt", host="host-b"))
    make_task(cfg, "late", live=live(tmp_path / "wt", host="host-b", iteration_started=NOW - 45 * 60 - 16 * 60))
    make_task(cfg, "waited", live=live(tmp_path / "wt", state="usage_wait", wait_until=NOW - 20 * 60))
    tasks = {t["name"]: t for t in snap(cfg, alive=lambda pid: None)["tasks"]}
    assert tasks["fresh"]["state"] == "running" and tasks["fresh"]["reason"] == "on host-b"
    assert tasks["late"]["state"] == "stale"
    assert tasks["waited"]["state"] == "stale"


def test_usage_wait(tmp_path):
    cfg = tmp_path / "cfg"
    make_task(cfg, "demo-1", live=live(tmp_path / "wt", state="usage_wait", iteration=4, iteration_started=None,
                                       window="five_hour", wait_until=NOW + 1800))
    out = render(snap(cfg))
    assert "usage_wait" in out and "iter 4/8 · waiting for the plan's limit until" in out


def test_plan_usage_uses_the_freshest_reading(tmp_path):
    cfg = tmp_path / "cfg"
    old = make_worktree(tmp_path, "old", seen_at=NOW - 900, five=(10, NOW + 100))
    new = make_worktree(tmp_path, "new", seen_at=NOW - 60, five=(80, NOW + 200))
    make_task(cfg, "a", live=live(old))
    make_task(cfg, "b", report={"outcome": "done", "reason": "", "worktree": str(new), "ended": iso(NOW)})
    assert snap(cfg)["plan"]["five_hour"]["used_percentage"] == 80


def test_a_window_that_reset_since_the_reading(tmp_path):
    cfg = tmp_path / "cfg"
    wt = make_worktree(tmp_path, "wt", seen_at=NOW - 7200, five=(97, NOW - 60))
    make_task(cfg, "a", live=live(wt))
    out = render(snap(cfg))
    assert "no newer reading" in out and "97%" not in out


def test_broken_files_are_skipped(tmp_path):
    cfg = tmp_path / "cfg"
    task = make_task(cfg, "a", report={"outcome": "done", "ended": iso(NOW)})
    (task / "spec.json").write_text("{not json")
    (task / "iterations.jsonl").write_text('not json\n{"iteration": 1, "state": "continue"}\n[1]\n')
    (task / "live.json").write_text("[]")
    t = snap(cfg)["tasks"][0]
    assert t["state"] == "done" and len(t["recent"]) == 1
    render(snap(cfg))


def test_paused_banner_and_no_config(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "PAUSE").write_text("paused\n")
    out = render(snap(cfg))
    assert "PAUSED" in out and "no loops running" in out


def test_narrow_terminal_and_plain_fallbacks(tmp_path):
    cfg = tmp_path / "cfg"
    wt = make_worktree(tmp_path, "wt", seen_at=NOW, five=(92, NOW + 600))
    make_task(cfg, "a-very-long-task-name-for-a-small-phone-screen", live=live(wt), iterations=ITERATIONS)
    out = render(snap(cfg), width=40, color=True, unicode=False)
    assert all(len(plain(line)) <= 40 for line in out.splitlines())
    assert "\x1b[31m" in out  # 92% is drawn red
    assert "█" not in out and "#########-" in plain(out)


def test_formatting_helpers():
    assert [duration(s) for s in (5, 125, 3720, 90000)] == ["5s", "2m", "1h02m", "1d1h"]
    assert [tokens(n) for n in (950, 1500, 150_000_000, 2_500_000_000, None)] == ["950", "1.5k", "150M", "2.5B", "?"]


def test_cli_json(tmp_path, capsys):
    cfg = tmp_path / "cfg"
    make_task(cfg, "a", report={"outcome": "done", "reason": "ok", "ended": iso(NOW)})
    assert cli.main(["--config", str(cfg), "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["tasks"][0]["state"] == "done"


def test_watch_redraws_until_interrupted(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    make_task(cfg, "a", report={"outcome": "done", "reason": "ok", "ended": iso(NOW)})
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise KeyboardInterrupt

    statusview.watch(cfg, 5, sleep=sleep)
    assert out.getvalue().count("\x1b[H\x1b[2J") == 2 and sleeps == [5, 5]
