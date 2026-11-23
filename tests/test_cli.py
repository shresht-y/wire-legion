from wire_legion.cli import main
from wire_legion.paths import templates_dir


def test_validate_template(capsys):
    assert main(["validate", str(templates_dir() / "spec.json")]) == 0
    assert "ok: build loop" in capsys.readouterr().out


def test_pause_resume(tmp_path):
    assert main(["--config", str(tmp_path), "pause"]) == 0
    assert (tmp_path / "PAUSE").exists()
    assert main(["--config", str(tmp_path), "resume"]) == 0
    assert not (tmp_path / "PAUSE").exists()


def test_init_config(tmp_path):
    target = tmp_path / "cfg"
    assert main(["init-config", str(target)]) == 0
    assert (target / "projects.toml").exists() and (target / "tasks").is_dir()
    assert main(["init-config", str(target)]) == 1  # refuses to touch a non-empty folder


def test_planned_commands_say_so(capsys):
    assert main(["dashboard"]) == 2
    assert "not built yet" in capsys.readouterr().out


def test_billing_problems():
    from wire_legion.cli import billing_problems

    plan = {"authMethod": "claude.ai", "subscriptionType": "pro"}
    assert billing_problems(plan, {}, {}) == []
    assert any("ANTHROPIC_API_KEY" in p for p in billing_problems(plan, {"ANTHROPIC_API_KEY": "x"}, {}))
    assert any("apiKeyHelper" in p for p in billing_problems(plan, {}, {"apiKeyHelper": "/bin/key"}))
    assert any("not signed in" in p for p in billing_problems({"authMethod": "console"}, {}, {}))
