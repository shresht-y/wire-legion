"""HcomBackend against hcom 0.7.31 output captured on a real host (docs/phase0-findings.md)."""

import json
import subprocess
from pathlib import Path

import pytest

from wire_legion.backends import AgentHandle, WaitResult
from wire_legion.backends import hcom as hcom_mod
from wire_legion.backends._proc import BackendError
from wire_legion.backends.hcom import HcomBackend, sum_usage

LAUNCH = {"action": "launch", "background": False, "batch_id": "6ddb45bd", "errors": [], "failed": 0, "launched": 1,
          "log_files": [], "names": ["vela"], "readiness": None, "requested": 1, "tag": "p0", "tool": "claude"}
LATEST = {"data": {"action": "stopped", "by": "cli", "reason": "killed"}, "id": 22, "instance": "lezu",
          "ts": "2026-11-23T19:29:51", "type": "life"}
IDLE_EVENT = {"data": {"context": "", "session": "s", "status": "listening"}, "id": 31, "instance": "vela",
              "ts": "2026-11-23T19:26:27", "type": "status"}
TRANSCRIPT = [{"action": "I sent hi.", "edits": [], "ended_on_error": False, "errors": [], "files": [], "position": 1,
               "timestamp": "2026-11-23T19:26:21.564Z", "tools": [], "user": "say hi",
               "usage": {"cache_read": 58694, "cache_write": 23212, "input": 4, "output": 278, "reasoning": 131}}]


class FakeHcom:
    """Answers hcom commands by subcommand; records every call."""

    def __init__(self, **answers):
        self.answers = answers  # key -> (returncode, stdout)
        self.calls = []

    def __call__(self, cmd, timeout=120, check=True):
        self.calls.append(cmd)
        key = {"claude": "launch", "transcript": "transcript", "term": "term", "kill": "kill"}.get(cmd[1])
        if cmd[1] == "events":
            key = "wait" if "--idle" in cmd else "latest"
        code, out = self.answers.get(key, (0, ""))
        if check and code != 0:
            raise BackendError(f"{cmd[1]} failed")
        return subprocess.CompletedProcess(cmd, code, stdout=out, stderr="")

    def call(self, sub):
        return next(c for c in self.calls if c[1] == sub and (sub != "events" or "--idle" in c))


@pytest.fixture
def fake(monkeypatch):
    def install(**answers):
        f = FakeHcom(**answers)
        monkeypatch.setattr(hcom_mod, "run", f)
        return f
    return install


def start(backend):
    return backend.start(name_hint="t-1", workdir=Path("/w"), prompt="go", settings_path=Path("/s.json"))


def test_start_reads_name_from_names_and_remembers_latest_event(fake):
    f = fake(launch=(0, json.dumps(LAUNCH)), latest=(0, json.dumps(LATEST) + "\n"))
    agent = start(HcomBackend())
    assert agent.name == "vela"
    assert agent.extra == {"hint": "t-1", "after_id": 22}
    assert f.calls[0][:2] == ["hcom", "events"]  # baseline is taken before the launch


def test_start_with_empty_history_uses_zero(fake):
    fake(launch=(0, json.dumps(LAUNCH)), latest=(0, ""))
    assert start(HcomBackend()).extra["after_id"] == 0


@pytest.mark.parametrize("launch", [
    {**LAUNCH, "launched": 0, "failed": 1, "names": [], "errors": ["boom"]},
    {k: v for k, v in LAUNCH.items() if k != "names"},
])
def test_start_without_a_name_raises(fake, launch):
    fake(launch=(0, json.dumps(launch)))
    with pytest.raises(BackendError, match="no agent name"):
        start(HcomBackend())


def test_wait_skips_start_events_and_history_before_launch(fake):
    f = fake(wait=(0, json.dumps(IDLE_EVENT)))
    assert HcomBackend().wait(AgentHandle("vela", {"after_id": 22}), 600) == WaitResult.IDLE
    cmd = f.call("events")
    assert cmd[cmd.index("--idle") + 1] == "vela"
    assert cmd[cmd.index("--sql") + 1] == "id > 22 AND json_extract(data, '$.context') != 'start'"
    assert cmd[cmd.index("--wait") + 1] == "600"


@pytest.mark.parametrize("code", [0, 1])
def test_wait_timeout_is_read_from_output_not_exit_code(fake, code):
    fake(wait=(code, '{"timed_out":true}\n'))
    assert HcomBackend().wait(AgentHandle("vela", {"after_id": 0}), 5) == WaitResult.TIMEOUT


def test_wait_error_without_timeout_raises(fake):
    fake(wait=(1, ""))
    with pytest.raises(BackendError):
        HcomBackend().wait(AgentHandle("vela", {"after_id": 0}), 5)


def test_wait_detects_usage_limit_on_screen(fake):
    fake(wait=(0, json.dumps(IDLE_EVENT)), term=(0, "You've hit your usage limit · resets at 5pm"))
    assert HcomBackend().wait(AgentHandle("vela", {"after_id": 0}), 5) == WaitResult.USAGE_LIMIT


def test_tokens_sums_usage_over_every_exchange(fake):
    f = fake(transcript=(0, json.dumps(TRANSCRIPT * 2)))
    assert HcomBackend().tokens(AgentHandle("vela")) == 2 * (4 + 278 + 58694 + 23212)
    assert f.call("transcript")[2:4] == ["vela", "1-"]


def test_tokens_is_zero_when_no_transcript(fake):
    fake(transcript=(1, ""))
    assert HcomBackend().tokens(AgentHandle("vela")) == 0


def test_sum_usage_ignores_reasoning_and_bad_shapes():
    assert sum_usage([{"usage": {"input": 1, "output": 2, "reasoning": 50}}, {"usage": None}, "x"]) == 3
    assert sum_usage({"usage": {"input": 1}}) == 0
