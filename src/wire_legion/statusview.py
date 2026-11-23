"""`legion status`: what the legion is doing right now, read from files the driver and status line already write.

Read-only and optional: nothing here is needed for a loop to run, and a missing or broken file only hides a line.

Sources, per task dir under <config>/tasks/:
- spec.json         loop, project, issue, max_iterations, token_budget
- live.json         written by the driver while a loop runs (see loop.py `_live`), removed when it finishes
- report.json       written when a loop finishes
- iterations.jsonl  one line per finished iteration, plus usage_wait / usage_limit events
and the Claude plan's usage windows from <worktree>/.legion/ratelimits.json (guardrails/hooks/rate_limits.py).

`snapshot()` gathers everything into one JSON-ready dict (`legion status --json`); `render()` draws it for a
terminal as narrow as a phone's.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

RECENT = 3  # iteration outcomes shown per running loop
FINISHED_SHOWN = 5  # finished tasks shown without --all
TAIL_BYTES = 64 * 1024  # how much of iterations.jsonl to read
ACTIVE = ("starting", "running", "usage_wait")
STALE_GRACE_S = 15 * 60  # past a deadline by this much, a loop without a visible process counts as stale


# ---------- reading ----------

def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _tail_jsonl(path: Path, count: int) -> list[dict]:
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(size - TAIL_BYTES, 0))
            lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    if size > TAIL_BYTES:
        lines = lines[1:]  # the first line is probably cut
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries[-count:]


def _epoch(iso: object) -> float | None:
    if not isinstance(iso, str):
        return None
    try:
        return datetime.fromisoformat(iso).timestamp()
    except ValueError:
        return None


def _num(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def pid_alive(pid: int) -> bool | None:
    """True/False on POSIX; None where it can't be checked safely (on Windows os.kill would end the process)."""
    if os.name != "posix" or not isinstance(pid, int) or pid <= 0:
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


def _task(task_dir: Path, now: float, host: str, alive: Callable[[int], bool | None]) -> dict:
    spec = _read_json(task_dir / "spec.json")
    live = _read_json(task_dir / "live.json")
    report = _read_json(task_dir / "report.json")
    recent = [e for e in _tail_jsonl(task_dir / "iterations.jsonl", 50) if "state" in e or "event" in e]
    task = {
        "name": task_dir.name,
        "loop": live.get("loop") or spec.get("loop"),
        "project": spec.get("project"),
        "issue": spec.get("issue"),
        "max_iterations": live.get("max_iterations") or spec.get("max_iterations"),
        "token_budget": live.get("token_budget") or spec.get("token_budget"),
        "recent": [_outcome(e) for e in recent[-RECENT:]],
        "worktree": live.get("worktree") or report.get("worktree"),
    }
    if live.get("state") in ACTIVE:
        state, reason = live["state"], ""
        started = _num(live.get("iteration_started"))
        if live.get("host") and live.get("host") != host:
            reason = f"on {live['host']}"
        running = alive(live.get("pid")) if live.get("host") == host else None
        if running is False:
            state, reason = "stale", f"driver process {live.get('pid')} is gone"
        elif running is None:  # can't see the process: stale once it is well past any deadline the driver keeps
            timeout = _num(spec.get("iteration_timeout_min"))
            wait_until = _num(live.get("wait_until"))
            if state == "running" and started and timeout and now - started > timeout * 60 + STALE_GRACE_S:
                state, reason = "stale", f"iteration {live.get('iteration')} is past its time limit; driver gone?"
            elif state == "usage_wait" and wait_until and now - wait_until > STALE_GRACE_S:
                state, reason = "stale", "usage wait ended without a new iteration; driver gone?"
        task.update({
            "state": state, "reason": reason, "iteration": live.get("iteration"),
            "iteration_started": started, "iteration_age_s": now - started if started else None,
            "wait_until": _num(live.get("wait_until")), "window": live.get("window"),
            "tokens": live.get("tokens"), "updated_at": _num(live.get("updated_at")),
        })
    elif report:
        ended = _epoch(report.get("ended"))
        task.update({
            "state": report.get("outcome", "?"), "reason": report.get("reason", ""),
            "iteration": report.get("iterations"), "tokens": report.get("tokens"),
            "ended": ended, "ended_ago_s": now - ended if ended else None,
        })
    else:
        task.update({"state": "not run", "reason": ""})
    return task


def _outcome(entry: dict) -> dict:
    if "event" in entry:
        return {"iteration": entry.get("iteration"), "event": entry["event"], "window": entry.get("window"),
                "wait_s": entry.get("wait_s"), "at": _epoch(entry.get("at"))}
    return {"iteration": entry.get("iteration"), "state": entry.get("state"), "summary": entry.get("summary", ""),
            "failed_checks": entry.get("failed_checks") or [], "tokens": entry.get("tokens"),
            "trip": entry.get("trip"), "at": _epoch(entry.get("at"))}


def _plan_usage(worktrees: list[str], now: float) -> dict | None:
    """The freshest ratelimits.json among the tasks' worktrees: the plan's windows are shared by every loop."""
    best = None
    for wt in dict.fromkeys(w for w in worktrees if w):
        record = _read_json(Path(wt) / ".legion" / "ratelimits.json")
        seen = _num(record.get("seen_at"))
        if seen is not None and (best is None or seen > best[0]):
            best = (seen, record)
    if best is None:
        return None
    seen, record = best
    usage = {"seen_at": seen, "seen_ago_s": now - seen}
    for name in ("five_hour", "seven_day"):
        window = record.get(name)
        if isinstance(window, dict) and _num(window.get("resets_at")) is not None:
            resets = float(window["resets_at"])
            usage[name] = {"used_percentage": _num(window.get("used_percentage")), "resets_at": resets,
                           "resets_in_s": resets - now, "reset_since_seen": resets <= now}
    return usage


def snapshot(config: Path, now: float | None = None, host: str | None = None,
             alive: Callable[[int], bool | None] = pid_alive) -> dict:
    now = time.time() if now is None else now
    host = socket.gethostname() if host is None else host
    tasks_dir = config / "tasks"
    tasks = []
    if tasks_dir.is_dir():
        tasks = [_task(p, now, host, alive) for p in sorted(tasks_dir.iterdir()) if p.is_dir()]

    def order(t: dict) -> tuple:
        if t["state"] in ACTIVE or t["state"] == "stale":
            return (0, t["name"])
        if t["state"] == "not run":
            return (2, t["name"])
        return (1, -(t.get("ended") or 0))

    tasks.sort(key=order)
    return {
        "generated_at": now,
        "host": host,
        "paused": (config / "PAUSE").exists(),
        "plan": _plan_usage([t.get("worktree") for t in tasks], now),
        "tasks": tasks,
    }


# ---------- drawing ----------

class _Style:
    def __init__(self, color: bool, unicode: bool):
        self.color, self.unicode = color, unicode

    def __call__(self, text: str, code: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.color else text

    def bar(self, percent: float | None, width: int = 10) -> str:
        full, empty = ("█", "░") if self.unicode else ("#", "-")
        if percent is None:
            return empty * width
        filled = round(max(0.0, min(percent, 100.0)) / 100 * width)
        text = full * filled + empty * (width - filled)
        return self(text, "31" if percent >= 90 else "33" if percent >= 70 else "32")


STATE_COLORS = {"running": "32", "starting": "32", "usage_wait": "33", "stale": "31", "done": "32",
                "stuck": "31", "blocked": "31", "paused": "33", "cap_reached": "33"}


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    s = int(abs(seconds))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h{s % 3600 // 60:02d}m"
    return f"{s // 86400}d{s % 86400 // 3600}h"


def tokens(n: object) -> str:
    if not isinstance(n, (int, float)):
        return "?"
    for unit, size in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if n >= size:
            return f"{n / size:.1f}{unit}".replace(".0" + unit, unit)
    return str(int(n))


def _clock(epoch: float, now: float) -> str:
    when = datetime.fromtimestamp(epoch)
    return when.strftime("%H:%M") if abs(epoch - now) < 20 * 3600 else when.strftime("%a %H:%M")


def _fit(line: str, width: int) -> str:
    """Cut a line to the terminal width, not counting colour codes."""
    out, visible, i = [], 0, 0
    while i < len(line):
        if line[i] == "\x1b":
            end = line.find("m", i)
            if end == -1:
                break
            out.append(line[i:end + 1])
            i = end + 1
            continue
        if visible >= width:
            out.append("\x1b[0m" if "\x1b" in line else "")
            break
        out.append(line[i])
        visible += 1
        i += 1
    return "".join(out)


def render(snap: dict, width: int = 80, color: bool = False, unicode: bool = True, show_all: bool = False) -> str:
    st = _Style(color, unicode)
    now = snap["generated_at"]
    tasks = snap["tasks"]
    active = [t for t in tasks if t["state"] in ACTIVE or t["state"] == "stale"]
    finished = [t for t in tasks if t not in active and t["state"] != "not run"]
    waiting = [t for t in tasks if t["state"] == "not run"]
    dot = "·" if unicode else "-"

    stale = sum(t["state"] == "stale" for t in active)
    head = (f"legion {dot} {snap['host']} {dot} {datetime.fromtimestamp(now).strftime('%H:%M:%S')} {dot} "
            f"{len(active) - stale} running" + (f", {stale} stale" if stale else ""))
    lines = [st(head, "1")]
    if snap["paused"]:
        lines.append(st("PAUSED: loops stop at their next iteration boundary (`legion resume`)", "33;1"))

    plan = snap["plan"]
    if plan is None:
        lines.append(st("plan  no usage reading yet", "2"))
    else:
        for name, label in (("five_hour", "5h"), ("seven_day", "7d")):
            window = plan.get(name)
            prefix = "plan " if name == "five_hour" else "     "
            if window is None:
                lines.append(f"{prefix}{label} {st('no reading', '2')}")
            elif window["reset_since_seen"]:
                lines.append(f"{prefix}{label} {st(st.bar(None), '2')} reset at {_clock(window['resets_at'], now)}, "
                             f"no newer reading")
            else:
                used = window["used_percentage"]
                pct = f"{used:3.0f}%" if used is not None else "  ?%"
                lines.append(f"{prefix}{label} {st.bar(used)} {pct}  resets {_clock(window['resets_at'], now)} "
                             f"({duration(window['resets_in_s'])})")
        lines.append(st(f"      seen {duration(plan['seen_ago_s'])} ago", "2"))

    for t in active:
        lines.append("")
        lines.extend(_active_lines(t, st, now, dot))
    if not active:
        lines.append("")
        lines.append(st("no loops running", "2"))

    shown = finished if show_all else finished[:FINISHED_SHOWN]
    if shown:
        lines.append("")
        lines.append(st("finished" + ("" if show_all or len(finished) <= FINISHED_SHOWN
                                      else f" (latest {FINISHED_SHOWN} of {len(finished)}; --all for every task)"), "2"))
        for t in shown:
            state = st(f"{t['state']:<11}", STATE_COLORS.get(t["state"], "0"))
            lines.append(f"  {state} {t['name']}  {st(duration(t.get('ended_ago_s')) + ' ago', '2')}")
            if t.get("reason"):
                lines.append(st(f"    {t['reason']}", "2"))
    if waiting and show_all:
        lines.append("")
        lines.append(st("not run: " + ", ".join(t["name"] for t in waiting), "2"))
    return "\n".join(_fit(line, width) for line in lines) + "\n"


def _active_lines(t: dict, st: _Style, now: float, dot: str) -> list[str]:
    state = st(t["state"], STATE_COLORS.get(t["state"], "0"))
    lines = [f"{st('>', '1')} {st(t['name'], '1')}  {t.get('loop') or '?'}  {state}"]
    if t.get("reason"):
        lines.append(st(f"  {t['reason']}", "2"))
    iteration = f"iter {t.get('iteration') or 0}/{t.get('max_iterations') or '?'}"
    if t["state"] == "usage_wait" and t.get("wait_until"):
        detail = f"{iteration} {dot} waiting for the plan's limit until {_clock(t['wait_until'], now)}"
    elif t.get("iteration_age_s") is not None:
        detail = f"{iteration} {dot} {duration(t['iteration_age_s'])} in"
    else:
        detail = iteration
    lines.append(f"  {detail}")
    used, budget = t.get("tokens"), t.get("token_budget")
    share = f" ({used / budget * 100:.0f}%)" if isinstance(used, (int, float)) and isinstance(budget, (int, float)) \
        and budget else ""
    lines.append(f"  tokens {tokens(used)} / {tokens(budget)}{share}")
    for e in reversed(t.get("recent") or []):
        if "event" in e:
            text = f"#{e.get('iteration')} {e['event']}" + (f" ({e['window']})" if e.get("window") else "")
            lines.append(st(f"  {text}", "33"))
            continue
        checks = "checks ok" if not e["failed_checks"] else "failed " + ",".join(e["failed_checks"])
        summary = f' "{e["summary"]}"' if e.get("summary") else ""
        trip = f" breaker: {e['trip']}" if e.get("trip") else ""
        trip = st(trip, "31") if trip else ""
        summary = st(summary, "2") if summary else ""
        lines.append(f"  #{e.get('iteration')} {st(e.get('state') or '?', '36')} {checks} "
                     f"{tokens(e.get('tokens'))}{trip}{summary}")
    return lines


# ---------- the command ----------

def _terminal() -> tuple[int, bool, bool]:
    import shutil

    width = shutil.get_terminal_size((80, 24)).columns
    tty = sys.stdout.isatty()
    color = tty and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
    unicode = "utf" in (sys.stdout.encoding or "").lower()
    return width, color, unicode


def show(config: Path, as_json: bool = False, show_all: bool = False) -> None:
    snap = snapshot(config)
    if as_json:
        print(json.dumps(snap, indent=2))
        return
    width, color, unicode = _terminal()
    sys.stdout.write(render(snap, width=width, color=color, unicode=unicode, show_all=show_all))


def watch(config: Path, interval: float, show_all: bool = False,
          sleep: Callable[[float], None] = time.sleep, rounds: int | None = None) -> None:
    """Redraw every `interval` seconds until Ctrl+C. Works over SSH and mosh; nothing is kept between rounds."""
    done = 0
    try:
        while rounds is None or done < rounds:
            width, color, unicode = _terminal()
            frame = render(snapshot(config), width=width, color=color, unicode=unicode, show_all=show_all)
            sys.stdout.write("\x1b[H\x1b[2J" + frame + f"\n(every {interval:g}s; Ctrl+C to quit)\n")
            sys.stdout.flush()
            done += 1
            if rounds is None or done < rounds:
                sleep(interval)
    except KeyboardInterrupt:
        sys.stdout.write("\n")
