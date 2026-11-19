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
