"""HcomBackend against hcom 0.7.31 output captured on a real host (docs/phase0-findings.md)."""

import json
import subprocess
from pathlib import Path

import pytest

from wire_legion.backends import AgentHandle, WaitResult
from wire_legion.backends import hcom as hcom_mod
from wire_legion.backends._proc import BackendError
from wire_legion.backends.hcom import HcomBackend, sum_cost_state, sum_usage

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
            key = "wait" if "--idle" in cmd else "sessions" if "--agent" in cmd else "latest"
        code, out = self.answers.get(key, (0, ""))
        if check and code != 0:
            raise BackendError(f"{cmd[1]} failed")
        return subprocess.CompletedProcess(cmd, code, stdout=out, stderr="")

    def call(self, sub):
        return next(c for c in self.calls if c[1] == sub and (sub != "events" or "--agent" in c or "--idle" in c))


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


def status_event(event_id, session):
    return json.dumps({"data": {"context": "", "session": session, "status": "listening"}, "id": event_id,
                       "instance": "vela", "ts": "2026-11-23T19:26:27", "type": "status"})


# A `cost-state` record as Claude Code writes it on exit (values from a real run with one subagent).
COST_STATE = {"type": "cost-state", "sessionId": "s1", "totalCostUSD": 0.34, "modelUsage": {
    "claude-haiku-5-5": {"inputTokens": 1217, "outputTokens": 20, "thinkingTokens": 0,
                         "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0, "costUSD": 0.0001},
    "claude-opus-5-5": {"inputTokens": 6, "outputTokens": 229, "thinkingTokens": 100,
                        "cacheReadInputTokens": 68592, "cacheCreationInputTokens": 52556,
                        "cacheCreationEphemeral1hInputTokens": 52556, "costUSD": 0.34}}}
COST_STATE_TOTAL = 1217 + 20 + 6 + 229 + 68592 + 52556


def write_session(claude_dir, session, *records):
    path = claude_dir / "projects" / "-home-legion-work" / f"{session}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({"type": "user", "message": "hi"})] + [json.dumps(r) for r in records]
    path.write_text("\n".join(lines) + "\n")


def backend(tmp_path):
    return HcomBackend(claude_dir=tmp_path, cost_state_wait_s=0, sleep=lambda s: None)


def test_tokens_counts_everything_claude_code_recorded(fake, tmp_path):
    early = {**COST_STATE, "modelUsage": {"claude-opus-5-5": {"inputTokens": 1, "outputTokens": 1}}}
    write_session(tmp_path, "s1", early, COST_STATE)  # the last record is the running total
    f = fake(sessions=(0, status_event(30, "s1") + "\n" + status_event(31, "s1") + "\n"))
    assert backend(tmp_path).tokens(AgentHandle("vela", {"after_id": 22})) == COST_STATE_TOTAL
    cmd = f.call("events")
    assert cmd[cmd.index("--agent") + 1] == "vela" and cmd[cmd.index("--sql") + 1] == "id > 22"
    assert not any(c[1] == "transcript" for c in f.calls)


def test_tokens_adds_up_every_session(fake, tmp_path):
    write_session(tmp_path, "s1", COST_STATE)
    write_session(tmp_path, "s2", COST_STATE)
    fake(sessions=(0, status_event(30, "s1") + "\n" + status_event(40, "s2") + "\n"))
    assert backend(tmp_path).tokens(AgentHandle("vela", {"after_id": 0})) == 2 * COST_STATE_TOTAL


def test_tokens_falls_back_to_transcript_without_cost_state(fake, tmp_path):
    write_session(tmp_path, "s1")  # e.g. the process was killed hard
    f = fake(sessions=(0, status_event(30, "s1")), transcript=(0, json.dumps(TRANSCRIPT * 2)))
    assert backend(tmp_path).tokens(AgentHandle("vela", {"after_id": 0})) == 2 * (4 + 278 + 58694 + 23212)
    assert f.call("transcript")[2:4] == ["vela", "1-"]


def test_tokens_waits_for_cost_state_written_on_exit(fake, tmp_path):
    fake(sessions=(0, status_event(30, "s1")))
    naps = []

    def nap(seconds):
        naps.append(seconds)
        write_session(tmp_path, "s1", COST_STATE)  # Claude Code finishes exiting

    b = HcomBackend(claude_dir=tmp_path, cost_state_wait_s=5, sleep=nap)
    assert b.tokens(AgentHandle("vela", {"after_id": 0})) == COST_STATE_TOTAL
    assert len(naps) == 1


def test_tokens_is_zero_when_nothing_is_recorded(fake, tmp_path):
    fake(sessions=(0, ""), transcript=(1, ""))
    assert backend(tmp_path).tokens(AgentHandle("vela")) == 0


def test_sum_cost_state_counts_thinking_once():
    assert sum_cost_state(COST_STATE) == COST_STATE_TOTAL  # thinkingTokens is inside outputTokens
    assert sum_cost_state({"modelUsage": None}) == 0


def test_sum_usage_ignores_reasoning_and_bad_shapes():
    assert sum_usage([{"usage": {"input": 1, "output": 2, "reasoning": 50}}, {"usage": None}, "x"]) == 3
    assert sum_usage({"usage": {"input": 1}}) == 0
