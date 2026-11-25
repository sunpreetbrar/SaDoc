from __future__ import annotations

import json

from click.testing import CliRunner

from sarvam_doctor.cli import cli
from sarvam_doctor.probe.models import ProbeCheck, ProbeReport, ProbeScope, ProbeStatus


def _manifest(path, *, enabled: bool = False):
    path.write_text(
        '[project]\nframework = "pipecat"\n\n'
        f'[tts]\nenabled = {str(enabled).lower()}\n'
        'model = "bulbul:v4-flash"\nvoice = "simran_en_customer"\n'
        'test_text = "Hello."\n',
        encoding="utf-8",
    )
    return path


def test_probe_help_mentions_live_usage_and_cost():
    result = CliRunner().invoke(cli, ["probe", "--help"])
    assert result.exit_code == 0
    assert "may consume Sarvam credits" in result.output
    assert "--dotenv" in result.output


def test_probe_requires_manifest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    result = CliRunner().invoke(cli, ["probe"])
    assert result.exit_code == 2
    assert "manifest not found" in result.output
    assert "test-key" not in result.output


def test_probe_key_is_required_and_not_printed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path / "sarvam-doctor.toml", enabled=True)
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    result = CliRunner().invoke(cli, ["probe"])
    assert result.exit_code == 2
    assert "SARVAM_API_KEY is not set" in result.output


def test_probe_json_output_and_disabled_selection(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path / "sarvam-doctor.toml")
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    result = CliRunner().invoke(cli, ["probe", "--only", "tts", "--format", "json"])
    assert result.exit_code == 2, result.output
    payload = json.loads(result.output)
    assert payload["selected_services"] == ["tts"]
    assert payload["checks"][0]["status"] == "SKIP"
    assert payload["checks"][0]["scope"] == "local_config"
    assert "test-key" not in result.output


def test_probe_reports_incomplete_when_dependency_skips_provider(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path / "sarvam-doctor.toml", enabled=True)
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setattr(
        "sarvam_doctor.cli.run_probe",
        lambda *args, **kwargs: ProbeReport(
            checks=[
                ProbeCheck(
                    check_id="tts.realtime.connection",
                    service="tts",
                    status=ProbeStatus.SKIP,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    message="dependency unavailable",
                )
            ],
            selected_services=["tts"],
            timestamp="2026-01-01T00:00:00Z",
            tool_version="test",
        ),
    )
    result = CliRunner().invoke(cli, ["probe", "--format", "json"])
    assert result.exit_code == 2
    assert json.loads(result.output)["checks"][0]["status"] == "SKIP"


def test_probe_json_can_be_written_to_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path / "sarvam-doctor.toml")
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    output = tmp_path / "report.json"
    result = CliRunner().invoke(
        cli, ["probe", "--only", "tts", "--format", "json", "--output", str(output)]
    )
    assert result.exit_code == 2, result.output
    assert json.loads(output.read_text(encoding="utf-8"))["command"] == "probe"
    assert result.output == ""


def test_probe_exit_one_for_report_failures(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path / "sarvam-doctor.toml")
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setattr(
        "sarvam_doctor.cli.run_probe",
        lambda *args, **kwargs: ProbeReport(
            checks=[
                ProbeCheck(
                    check_id="tts.realtime.audio",
                    service="tts",
                    status=ProbeStatus.FAIL,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    message="no audio",
                )
            ],
            selected_services=["tts"],
            timestamp="2026-01-01T00:00:00Z",
            tool_version="test",
        ),
    )
    result = CliRunner().invoke(cli, ["probe"])
    assert result.exit_code == 1
    assert "FAIL" in result.output
