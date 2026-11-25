from __future__ import annotations

import json
import importlib.metadata
import inspect

import pytest
from click.testing import CliRunner

from sarvam_doctor.cli import cli

RETIRED = """
from pipecat.services.sarvam import SarvamLLMService

service = SarvamLLMService(api_key="key", model="sarvam-30b")
"""

CLEAN = """
from pipecat.services.sarvam import SarvamLLMService

service = SarvamLLMService(api_key="key", model="sarvam-105b")
"""


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _invoke_with_separate_streams(args):
    # Click 8.1 exposes ``mix_stderr``; Click 8.5 switched to capture modes
    # and separates the streams by default.
    kwargs = {}
    if "mix_stderr" in inspect.signature(CliRunner).parameters:
        kwargs["mix_stderr"] = False
    return CliRunner(**kwargs).invoke(cli, args)


def test_json_output_and_exit_zero(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "app" / "bot.py", CLEAN)

    result = _invoke_with_separate_streams(["lint", "--format", "json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["tool"] == "sarvam-doctor"
    assert payload["version"]
    assert payload["files_scanned"] == 1
    assert payload["findings"] == []
    assert payload["summary"]["error"] == 0
    try:
        expected_pipecat = importlib.metadata.version("pipecat-ai")
    except importlib.metadata.PackageNotFoundError:
        expected_pipecat = None
    assert payload["pipecat_version"] == expected_pipecat


def test_json_output_keeps_diagnostics_out_of_stdout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "app" / "bot.py", CLEAN)

    result = _invoke_with_separate_streams(["lint", "--format", "json"])

    assert result.exit_code == 0, result.output
    # Click's combined ``output`` includes stderr, but the real stdout stream
    # remains a JSON document even when Pipecat emits its startup banner.
    json.loads(result.stdout)
    assert not result.stdout.startswith("202")
    assert result.stderr == "" or "Pipecat" in result.stderr


def test_error_finding_exits_one(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "app" / "bot.py", RETIRED)

    result = _invoke_with_separate_streams(["lint", "--format", "json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["summary"]["error"] == 1
    finding = payload["findings"][0]
    assert finding["rule_id"] == "SD002_RETIRED_LLM_MODEL"
    assert finding["severity"] == "ERROR"
    assert finding["file"] == "app/bot.py"
    assert finding["line"] == 4
    assert finding["symbol"] == "SarvamLLMService"
    assert finding["docs_url"].startswith("https://docs.sarvam.ai/")


def test_text_output_is_readable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "bot.py", RETIRED)

    result = CliRunner().invoke(cli, ["lint"])

    assert result.exit_code == 1
    assert "SD002_RETIRED_LLM_MODEL" in result.output
    assert "fix:" in result.output
    assert "1 error" in result.output


def test_missing_path_exits_two(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(cli, ["lint", str(tmp_path / "missing")])

    assert result.exit_code == 2
    assert "does not exist" in result.output


def test_invalid_config_exits_two(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "bad.toml"
    config.write_text("[scan\npaths = [", encoding="utf-8")

    result = CliRunner().invoke(cli, ["lint", "--config", str(config)])

    assert result.exit_code == 2
    assert "invalid TOML" in result.output


def test_missing_explicit_config_exits_two(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(
        cli, ["lint", "--config", str(tmp_path / "nope.toml")]
    )

    assert result.exit_code == 2
    assert "config file not found" in result.output


def test_config_scan_paths_are_used(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "app" / "bot.py", CLEAN)
    _write(tmp_path / "other" / "bad.py", RETIRED)
    (tmp_path / "sarvam-doctor.toml").write_text(
        '[scan]\npaths = ["app"]\n', encoding="utf-8"
    )

    result = CliRunner().invoke(cli, ["lint", "--format", "json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["files_scanned"] == 1


def test_cli_paths_override_config_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "app" / "bot.py", CLEAN)
    _write(tmp_path / "other" / "bad.py", RETIRED)
    (tmp_path / "sarvam-doctor.toml").write_text(
        '[scan]\npaths = ["app"]\n', encoding="utf-8"
    )

    result = CliRunner().invoke(
        cli, ["lint", "other", "--format", "json"]
    )

    assert result.exit_code == 1
    assert json.loads(result.stdout)["files_scanned"] == 1


def test_default_exclusions_apply_to_cli_scan(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "app" / "bot.py", CLEAN)
    _write(tmp_path / ".venv" / "bad.py", RETIRED)
    _write(tmp_path / ".git" / "bad.py", RETIRED)
    _write(tmp_path / "build" / "bad.py", RETIRED)
    _write(tmp_path / "node_modules" / "bad.py", RETIRED)

    result = CliRunner().invoke(cli, ["lint", "--format", "json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["files_scanned"] == 1


def test_config_can_add_exclusions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "app" / "bot.py", CLEAN)
    _write(tmp_path / "generated" / "bad.py", RETIRED)
    (tmp_path / "sarvam-doctor.toml").write_text(
        '[scan]\nexclude = ["generated"]\n', encoding="utf-8"
    )

    result = CliRunner().invoke(cli, ["lint", "--format", "json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["files_scanned"] == 1


def test_parse_errors_exit_two_and_are_reported(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "broken.py", "def broken(:\n    pass\n")

    result = CliRunner().invoke(cli, ["lint", "--format", "json"])

    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload["files_scanned"] == 0
    assert payload["parse_errors"][0]["file"] == "broken.py"


def test_config_project_version_is_used_when_pipecat_missing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(
        tmp_path / "bot.py",
        """
from pipecat.services.sarvam import SarvamRealtimeSTTService

settings = SarvamRealtimeSTTService.Settings(language_code="hi-IN")
""",
    )
    (tmp_path / "sarvam-doctor.toml").write_text(
        '[project]\npipecat_version = "2.0.0"\n', encoding="utf-8"
    )
    def missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    # This test represents the missing-Pipecat environment even when the
    # complete suite is run in the optional-dependency environment.
    monkeypatch.setattr(
        "sarvam_doctor.introspection.importlib.metadata.version", missing
    )

    result = CliRunner().invoke(cli, ["lint", "--format", "json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["pipecat_version"] == "2.0.0"
    assert payload["pipecat_version_source"] == "config"
    assert payload["findings"][0]["rule_id"] == "SD003_STT_LANGUAGE_CODE"


def test_installed_pipecat_version_precedes_config_fallback(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "bot.py", CLEAN)
    (tmp_path / "sarvam-doctor.toml").write_text(
        '[project]\npipecat_version = "2.0.0"\n', encoding="utf-8"
    )

    def installed(name: str) -> str:
        if name == "pipecat-ai":
            return "1.17.0"
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(
        "sarvam_doctor.introspection.importlib.metadata.version", installed
    )
    result = _invoke_with_separate_streams(["lint", "--format", "json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["pipecat_version"] == "1.17.0"
    assert payload["pipecat_version_source"] == "installed"


def test_version_option():
    result = CliRunner().invoke(cli, ["--version"])

    assert result.exit_code == 0
    assert "sarvam-doctor" in result.output
