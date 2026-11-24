import json

import pytest

from wire_legion.paths import templates_dir
from wire_legion.spec import SpecError, TaskSpec


def test_template_spec_is_valid():
    spec = TaskSpec.load(templates_dir() / "spec.json")
    assert spec.loop == "build"
    assert not spec.all_acceptance_pass()


def test_unknown_fields_rejected():
    with pytest.raises(SpecError, match="unknown spec fields"):
        TaskSpec.from_dict({"loop": "build", "project": "p", "goal": "g", "colour": "red"})


def test_build_needs_checks_and_acceptance():
    with pytest.raises(SpecError) as err:
        TaskSpec.from_dict({"loop": "build", "project": "p", "goal": "g"})
    assert "check command" in str(err.value) and "acceptance" in str(err.value)


def test_research_needs_no_checks():
    spec = TaskSpec.from_dict({"loop": "research", "project": "p", "goal": "why is it slow"})
    assert spec.checks == []


def test_bad_loop_type(tmp_path):
    path = tmp_path / "spec.json"
    path.write_text(json.dumps({"loop": "deploy", "project": "p", "goal": "g"}))
    with pytest.raises(SpecError, match="loop must be one of"):
        TaskSpec.load(path)


def test_spec_defaults_agree_everywhere():
    # The defaults are written in four places; keep them in step.
    import tomllib

    from wire_legion.breaker import BreakerConfig
    from wire_legion.paths import guardrails_dir

    caps = tomllib.loads((guardrails_dir() / "caps.toml").read_text(encoding="utf-8"))["spec_defaults"]
    template = json.loads((templates_dir() / "spec.json").read_text(encoding="utf-8"))
    defaults = TaskSpec(loop="build", project="p", goal="g")
    for name in ("max_iterations", "iteration_timeout_min", "token_budget"):
        assert caps[name] == template[name] == getattr(defaults, name), name
    assert BreakerConfig().token_budget == defaults.token_budget


def test_base_branch_defaults_to_main_and_must_not_be_a_legion_branch():
    assert TaskSpec.from_dict({"loop": "research", "project": "p", "goal": "g"}).base_branch == "main"
    assert TaskSpec.from_dict({"loop": "research", "project": "p", "goal": "g", "base_branch": "develop"}).base_branch \
        == "develop"
    for bad in ("legion/1-x", "", "dev branch"):
        with pytest.raises(SpecError, match="base_branch"):
            TaskSpec.from_dict({"loop": "research", "project": "p", "goal": "g", "base_branch": bad})


def test_platform_defaults_to_linux_and_is_checked():
    assert TaskSpec.from_dict({"loop": "research", "project": "p", "goal": "g"}).platform == "linux"
    assert TaskSpec.from_dict({"loop": "research", "project": "p", "goal": "g", "platform": "windows"}).platform \
        == "windows"
    with pytest.raises(SpecError, match="platform"):
        TaskSpec.from_dict({"loop": "research", "project": "p", "goal": "g", "platform": "beos"})
