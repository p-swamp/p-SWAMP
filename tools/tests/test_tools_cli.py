"""The CLI surface: every group and command renders its help, and environment errors are one line."""

import pytest
from typer.testing import CliRunner

from pswamp_tools import main
from pswamp_tools._proc import ToolMissing

runner = CliRunner()

HELP_PAGES = [
    [],
    ["check"],
    ["api"],
    ["api", "generate"],
    ["test"],
    ["test", "server"],
    ["test", "module"],
    ["test", "playwright"],
    ["test", "smoke"],
    ["test", "load"],
    ["modules"],
    ["modules", "list"],
    ["pipelines"],
    ["pipelines", "validate"],
]


@pytest.mark.parametrize("command", HELP_PAGES, ids=lambda c: " ".join(c) or "pswamp")
def test_help_renders(command):
    result = runner.invoke(main.app, [*command, "--help"])
    assert result.exit_code == 0, result.output
    assert "Usage:" in result.output


def test_the_top_level_help_lists_the_groups():
    output = runner.invoke(main.app, ["--help"]).output
    for name in ("check", "api", "test"):
        assert name in output


def test_a_missing_tool_is_an_error_message_not_a_traceback(monkeypatch, capsys):
    def missing(*names, purpose=None):
        raise ToolMissing(list(names), purpose=purpose)

    monkeypatch.setattr("pswamp_tools.commands.test.require_tools", missing)
    with pytest.raises(SystemExit) as caught:
        main.app(["test", "server"], prog_name="pswamp")
    assert caught.value.code == 1
    err = capsys.readouterr().err
    assert "error:" in err and "required tool not found on PATH: uv" in err
    assert "Traceback" not in err


def test_extra_arguments_reach_pytest_verbatim(monkeypatch):
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        return 0

    monkeypatch.setattr("pswamp_tools.commands.test.run", fake_run)
    monkeypatch.setattr("pswamp_tools.commands.test.require_tools", lambda *a, **k: {})
    result = runner.invoke(main.app, ["test", "server", "--", "-k", "lock", "-v"])
    assert result.exit_code == 0, result.output
    assert seen["argv"][-3:] == ["-k", "lock", "-v"]
    result = runner.invoke(main.app, ["test", "server", "-k", "lock"])
    assert seen["argv"][-2:] == ["-k", "lock"]


def test_test_module_runs_one_module_project_s_tests(monkeypatch):
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        return 0

    monkeypatch.setattr("pswamp_tools.commands.test.run", fake_run)
    monkeypatch.setattr("pswamp_tools.commands.test.require_tools", lambda *a, **k: {})
    for name in ("frame-stats", "frame_stats", "modules/frame-stats/"):
        result = runner.invoke(main.app, ["test", "module", name, "-k", "layout"])
        assert result.exit_code == 0, result.output
        tests = seen["argv"][-3].replace("\\", "/")
        assert tests.endswith("modules/frame-stats/tests") and seen["argv"][-2:] == ["-k", "layout"]
    result = runner.invoke(main.app, ["test", "module", "no-such-module"])
    assert result.exit_code == 2 and "frame-stats" in result.output


@pytest.mark.parametrize("configured_by", [None, "option", "environment"])
def test_playwright_uses_an_existing_chromium_without_installing_browsers(monkeypatch, tmp_path, configured_by):
    browser = tmp_path / "chromium"
    browser.touch()
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return 0

    monkeypatch.setattr("pswamp_tools.commands.test.run", fake_run)
    monkeypatch.setattr("pswamp_tools.commands.test.require_tools", lambda *a, **k: {})
    monkeypatch.setattr("pswamp_tools.commands.test.e2e_dir", lambda: tmp_path)
    monkeypatch.delenv("E2E_CHROMIUM_EXECUTABLE_PATH", raising=False)
    args = ["test", "playwright", "--url", "http://127.0.0.1:8000"]
    if configured_by == "option":
        args += ["--chromium-path", str(browser)]
    elif configured_by == "environment":
        monkeypatch.setenv("E2E_CHROMIUM_EXECUTABLE_PATH", str(browser))

    result = runner.invoke(main.app, args)
    assert result.exit_code == 0, result.output
    expected = [["npm", "ci"]]
    if configured_by is None:
        expected.append(["npx", "playwright", "install", "--with-deps", "chromium"])
    expected.append(["npx", "playwright", "test"])
    assert [argv for argv, _ in calls] == expected
    env = calls[-1][1]["env"]
    assert env["E2E_BASE_URL"] == "http://127.0.0.1:8000"
    if configured_by:
        assert env["E2E_CHROMIUM_EXECUTABLE_PATH"] == str(browser.resolve())
    else:
        assert "E2E_CHROMIUM_EXECUTABLE_PATH" not in env


def test_playwright_rejects_a_missing_chromium_executable(tmp_path):
    result = runner.invoke(main.app, ["test", "playwright", "--chromium-path", str(tmp_path / "missing")])
    assert result.exit_code == 2, result.output
    assert "does not exist" in result.output


def test_pipelines_validate_checks_every_pipeline_file_by_default(monkeypatch):
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        return 0

    monkeypatch.setattr("pswamp_tools.commands.pipelines.run", fake_run)
    monkeypatch.setattr("pswamp_tools.commands.pipelines.require_tools", lambda *a, **k: {})
    result = runner.invoke(main.app, ["pipelines", "validate"])
    assert result.exit_code == 0, result.output
    argv = seen["argv"]
    assert argv[argv.index("pswamp_core.pipeline_config") + 1] == "validate"
    assert any(arg.replace("\\", "/").endswith("pipelines/pmu-test-streamer.toml") for arg in argv)
