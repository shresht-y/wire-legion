"""HcomBackend against hcom 0.7.31 output captured on a real host (docs/phase0-findings.md in the config repo)."""

import json
import subprocess
from pathlib import Path

import pytest

from wire_legion.backends import AgentHandle, WaitResult
from wire_legion.backends import hcom as hcom_mod
from wire_legion.backends import herdr as herdr_mod
from wire_legion.backends._proc import BackendError
from wire_legion.backends.hcom import (VERIFIED_CLAUDE_VERSION, HcomBackend, claude_version_warning,
                                       pending_background, sum_cost_state, sum_usage)

LAUNCH = {"action": "launch", "background": False, "batch_id": "6ddb45bd", "errors": [], "failed": 0, "launched": 1,
          "log_files": [], "names": ["vela"], "readiness": None, "requested": 1, "tag": "p0", "tool": "claude"}
LATEST = {"data": {"action": "stopped", "by": "cli", "reason": "killed"}, "id": 22, "instance": "lezu",
          "ts": "2026-11-23T19:29:51", "type": "life"}
IDLE_EVENT = {"data": {"context": "", "session": "s", "status": "listening"}, "id": 31, "instance": "vela",
              "ts": "2026-11-23T19:26:27", "type": "status"}
HERDR_HAS_WORKSPACE = json.dumps({"id": "cli:workspace:list", "result": {"type": "workspace_list", "workspaces": [
    {"workspace_id": "w1", "label": "legion", "focused": True}]}})
HERDR_NO_WORKSPACE = '{"id":"cli:workspace:list","result":{"type":"workspace_list","workspaces":[]}}'
HERDR_CREATED = json.dumps({"id": "cli:workspace:create", "result": {"type": "workspace_created",
                                                                     "workspace": {"workspace_id": "w1"}}})
HERDR_NOT_RUNNING = ('{"id":"cli:workspace:list","error":{"code":"server_not_running","message":"no herdr server is '
                     'running at /home/legion/.config/herdr/herdr.sock; run `herdr` to start or attach it"}}')
TRANSCRIPT = [{"action": "I sent hi.", "edits": [], "ended_on_error": False, "errors": [], "files": [], "position": 1,
               "timestamp": "2026-11-23T19:26:21.564Z", "tools": [], "user": "say hi",
               "usage": {"cache_read": 58694, "cache_write": 23212, "input": 4, "output": 278, "reasoning": 131}}]


class FakeHcom:
    """Answers hcom commands by subcommand; records every call."""

    def __init__(self, **answers):
        self.answers = {"herdr_list": (0, HERDR_HAS_WORKSPACE), **answers}  # key -> (returncode, stdout)
        self.calls = []
        self.envs = []

    def __call__(self, cmd, timeout=120, check=True, env=None):
        self.calls.append(cmd)
        self.envs.append(env)
        key = {"claude": "launch", "transcript": "transcript", "term": "term", "kill": "kill"}.get(cmd[1])
        if cmd[0] == "herdr":
            key = f"herdr_{cmd[2]}"
        elif cmd[1] == "events":
            key = "wait" if "--wait" in cmd else "sessions" if "--agent" in cmd else "latest"
        answer = self.answers.get(key, (0, ""))
        if isinstance(answer, list):  # one answer per call, in order
            answer = answer.pop(0)
        code, out = answer(cmd) if callable(answer) else answer
        if check and code != 0:
            raise BackendError(f"{cmd[1]} failed")
        return subprocess.CompletedProcess(cmd, code, stdout=out, stderr="")

    def call(self, sub):
        return next(c for c in self.calls if c[1] == sub and (sub != "events" or "--agent" in c))


@pytest.fixture
def fake(monkeypatch):
    def install(**answers):
        f = FakeHcom(**answers)
        monkeypatch.setattr(hcom_mod, "run", f)
        monkeypatch.setattr(herdr_mod, "run", f)
        return f
    return install


def start(backend):
    return backend.start(name_hint="t-1", workdir=Path("/w"), prompt="go", settings_path=Path("/s.json"))


def test_start_reads_name_from_names_and_remembers_latest_event(fake):
    f = fake(launch=(0, json.dumps(LAUNCH)), latest=(0, json.dumps(LATEST) + "\n"))
    agent = start(HcomBackend())
    assert agent.name == "vela"
    assert agent.extra == {"hint": "t-1", "after_id": 22}
    hcom_calls = [c[1] for c in f.calls if c[0] == "hcom"]
    assert hcom_calls.index("events") < hcom_calls.index("claude")  # baseline is taken before the launch


def test_start_passes_the_tasks_settings_and_only_its_mcp_servers(fake):
    f = fake(launch=(0, json.dumps(LAUNCH)), latest=(0, ""))
    start(HcomBackend())
    cmd = f.call("claude")
    at = cmd.index("--settings")
    assert cmd[at:at + 5] == ["--settings", str(Path("/s.json")), "--mcp-config", str(Path("/mcp.json")),
                              "--strict-mcp-config"]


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


def test_wait_skips_start_events_and_history_before_launch(fake, tmp_path):
    f = fake(wait=(0, json.dumps(IDLE_EVENT)))
    assert backend(tmp_path).wait(AgentHandle("vela", {"after_id": 22}), 600) == WaitResult.IDLE
    cmd = f.call("events")
    assert cmd[cmd.index("--agent") + 1] == "vela"
    assert cmd[cmd.index("--sql") + 1] == (
        "id > 22 AND ((type = 'status' AND json_extract(data, '$.status') = 'listening' "
        "AND json_extract(data, '$.context') != 'start') "
        "OR (type = 'life' AND json_extract(data, '$.action') = 'launch_blocked'))")
    assert cmd[cmd.index("--wait") + 1] == "600"


# hcom 0.7.31, captured on the hub (Task 2f gate): Claude Code stopped at its folder-trust prompt.
LAUNCH_BLOCKED = {"data": {"action": "launch_blocked", "batch_id": "6bac5c3b", "by": "user",
                           "context": "launch_blocked", "detail": "launch blocked: screen settled but the hcom plugin "
                           "never connected; run `hcom term vela`", "reason": "screen_settled_not_ready",
                           "status": "blocked"}, "id": 23, "instance": "vela", "ts": "2026-11-23T19:20:57",
                  "type": "life"}


def test_g4_a_blocked_launch_ends_the_wait_at_once(fake, tmp_path):
    """Task 2f gate, G4: hcom reports `launch_blocked` within seconds; the driver used to wait out the timeout."""
    f = fake(wait=(0, json.dumps(LAUNCH_BLOCKED)))
    assert backend(tmp_path).wait(AgentHandle("vela", {"after_id": 22}), 900) == WaitResult.BLOCKED
    assert len([c for c in f.calls if "--wait" in c]) == 1 and not [c for c in f.calls if c[1] == "term"]


@pytest.mark.parametrize("code", [0, 1])
def test_wait_timeout_is_read_from_output_not_exit_code(fake, code, tmp_path):
    fake(wait=(code, '{"timed_out":true}\n'))
    assert backend(tmp_path).wait(AgentHandle("vela", {"after_id": 0}), 5) == WaitResult.TIMEOUT


def test_wait_error_without_timeout_raises(fake, tmp_path):
    fake(wait=(1, ""))
    with pytest.raises(BackendError):
        backend(tmp_path).wait(AgentHandle("vela", {"after_id": 0}), 5)


def test_wait_detects_usage_limit_on_screen(fake, tmp_path):
    fake(wait=(0, json.dumps(IDLE_EVENT)), term=(0, "You've hit your usage limit · resets at 5pm"))
    assert backend(tmp_path).wait(AgentHandle("vela", {"after_id": 0}), 5) == WaitResult.USAGE_LIMIT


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


# ---------- background work: idle is not done while a subagent or background command still runs ----------
# Entries trimmed from a real Claude Code 2.1.330 session log.

def launched_subagent(agent_id):
    return {"type": "user", "toolUseResult": {"isAsync": True, "status": "async_launched", "agentId": agent_id}}


def launched_shell(task_id):
    return {"type": "user", "toolUseResult": {"backgroundTaskId": task_id, "interrupted": False}}


def task_notification(task_id):
    return {"type": "user", "origin": {"kind": "task-notification", "producer": "session-task"},
            "message": {"role": "user", "content": f"<task-notification>\n<task-id>{task_id}</task-id>\n"
                                                   "<status>completed</status>\n</task-notification>"}}


def idle(event_id, session="s1"):
    return (0, status_event(event_id, session))


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_pending_background_tracks_starts_and_finishes(tmp_path):
    entries = [launched_subagent("a1"), launched_shell("b1"), launched_shell("b2"), task_notification("b1")]
    assert pending_background(entries) == {"a1": "agent", "b2": "shell"}
    (tmp_path / "agent-a1.meta.json").write_text(json.dumps({"requestShape": "background", "finished": True}))
    assert pending_background(entries, tmp_path) == {"b2": "shell"}


def test_wait_keeps_waiting_while_a_subagent_runs(fake, tmp_path):
    write_session(tmp_path, "s1", launched_subagent("a1"))

    def subagent_finishes_then_idle(cmd):
        write_session(tmp_path, "s1", launched_subagent("a1"), task_notification("a1"))
        return idle(62)

    f = fake(wait=[idle(50), subagent_finishes_then_idle])
    assert backend(tmp_path).wait(AgentHandle("vela", {"after_id": 22}), 600) == WaitResult.IDLE
    waits = [c for c in f.calls if "--wait" in c]
    assert len(waits) == 2
    assert waits[1][waits[1].index("--sql") + 1].startswith("id > 50 ")


def test_wait_times_out_when_a_subagent_never_finishes(fake, tmp_path):
    write_session(tmp_path, "s1", launched_subagent("a1"))
    fake(wait=[idle(50), (1, '{"timed_out":true}')])
    assert backend(tmp_path).wait(AgentHandle("vela", {"after_id": 0}), 600) == WaitResult.TIMEOUT


def test_background_shell_commands_get_a_grace_period(fake, tmp_path):
    # e.g. a dev server left running: the agent never wakes again, so after the grace it counts as done
    write_session(tmp_path, "s1", launched_shell("b1"))
    f = fake(wait=[idle(50), (1, '{"timed_out":true}')])
    b = HcomBackend(claude_dir=tmp_path, shell_task_grace_s=60, clock=Clock())
    assert b.wait(AgentHandle("vela", {"after_id": 0}), 600) == WaitResult.IDLE
    second = [c for c in f.calls if "--wait" in c][1]
    assert second[second.index("--wait") + 1] == "60"


def test_a_finished_shell_command_wakes_the_agent_within_the_grace(fake, tmp_path):
    write_session(tmp_path, "s1", launched_shell("b1"))

    def shell_finishes_then_idle(cmd):
        write_session(tmp_path, "s1", launched_shell("b1"), task_notification("b1"))
        return idle(75)

    f = fake(wait=[idle(50), shell_finishes_then_idle])
    b = HcomBackend(claude_dir=tmp_path, shell_task_grace_s=60, clock=Clock())
    assert b.wait(AgentHandle("vela", {"after_id": 0}), 600) == WaitResult.IDLE
    assert len([c for c in f.calls if "--wait" in c]) == 2


def test_overall_timeout_still_wins_over_the_shell_grace(fake, tmp_path):
    write_session(tmp_path, "s1", launched_shell("b1"))
    clock = Clock()

    def time_runs_out(cmd):
        clock.now += 30
        return (1, '{"timed_out":true}')

    f = fake(wait=[idle(50), time_runs_out])
    b = HcomBackend(claude_dir=tmp_path, shell_task_grace_s=600, clock=clock)
    assert b.wait(AgentHandle("vela", {"after_id": 0}), 30) == WaitResult.TIMEOUT
    second = [c for c in f.calls if "--wait" in c][1]
    assert second[second.index("--wait") + 1] == "30"


def test_claude_version_warning():
    assert claude_version_warning(f"{VERIFIED_CLAUDE_VERSION} (Claude Code)\n") is None
    warning = claude_version_warning("9.9.9 (Claude Code)")
    assert "9.9.9" in warning and VERIFIED_CLAUDE_VERSION in warning
    assert "unknown" in claude_version_warning("")


# ---------- herdr: the legion's session, and a workspace for hcom to open panes in ----------

def test_start_creates_a_herdr_workspace_when_there_is_none(fake):
    f = fake(herdr_list=(0, HERDR_NO_WORKSPACE), herdr_create=(0, HERDR_CREATED), launch=(0, json.dumps(LAUNCH)))
    assert start(HcomBackend()).name == "vela"
    create = next(c for c in f.calls if c[:3] == ["herdr", "workspace", "create"])
    assert create[create.index("--cwd") + 1] == str(Path("/w"))
    order = [c[1] for c in f.calls]
    assert order.index("workspace") < order.index("claude")


def test_start_keeps_an_existing_workspace(fake):
    f = fake(launch=(0, json.dumps(LAUNCH)))
    start(HcomBackend())
    assert not any(c[:3] == ["herdr", "workspace", "create"] for c in f.calls)


def test_start_explains_a_stopped_herdr_server(fake):
    fake(herdr_list=(1, HERDR_NOT_RUNNING))
    with pytest.raises(BackendError, match="systemctl --user status herdr"):
        start(HcomBackend())


def test_every_call_targets_the_legion_herdr_session(fake, tmp_path):
    f = fake(launch=(0, json.dumps(LAUNCH)), wait=(0, json.dumps(IDLE_EVENT)))
    b = HcomBackend(claude_dir=tmp_path)
    agent = start(b)
    b.wait(agent, 5)
    b.stop(agent)
    assert f.envs and all(env == {"HERDR_SESSION": "legion"} for env in f.envs)


def test_other_terminals_leave_herdr_alone(fake):
    f = fake(launch=(0, json.dumps(LAUNCH)))
    start(HcomBackend(terminal="tmux"))
    assert not any(c[0] == "herdr" for c in f.calls)
    assert all(env is None for env in f.envs)


def test_usage_limit_pattern_matches_claude_codes_wording():
    from wire_legion.backends._proc import USAGE_LIMIT_PATTERN

    for text in ("You've hit your session limit · resets 3pm", "You’ve hit your weekly limit · resets Nov 30",
                 "You're out of usage credits · /usage-credits to buy more", "Claude usage limit reached."):
        assert USAGE_LIMIT_PATTERN.search(text), text
    assert not USAGE_LIMIT_PATTERN.search("● I sent hi to the p0 group on hcom.\n❯ ")
