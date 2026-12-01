from __future__ import annotations

import wave
from pathlib import Path

import pytest

from sarvam_doctor.probe.adapters import STTAdapter
from sarvam_doctor.probe.audio import (
    AudioFixtureError,
    MissingInputError,
    load_audio_fixture,
)
from sarvam_doctor.probe.environment import PreparedService
from sarvam_doctor.probe.errors import (
    classify_exception,
    classify_http_error,
    classify_ws_error,
    redact_secrets,
)
from sarvam_doctor.probe.harness import STTOutcome
from sarvam_doctor.probe.manifest import (
    ManifestError,
    STTSection,
    load_probe_manifest,
)
from sarvam_doctor.probe.models import ProbeCheck, ProbeReport, ProbeScope, ProbeStatus
from sarvam_doctor.probe.report import format_probe_json
from sarvam_doctor.probe.runner import (
    ProbeInputError,
    parse_service_selection,
    resolve_api_key,
)


def _write_wav(path: Path, rate: int = 16000, channels: int = 1, width: int = 2):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(rate)
        wav.writeframes(b"\0\0" * rate)


def test_manifest_resolves_fixture_relative_to_manifest(tmp_path):
    fixture = tmp_path / "voice.wav"
    _write_wav(fixture)
    manifest_path = tmp_path / "sarvam-doctor.toml"
    manifest_path.write_text(
        '[project]\nframework="pipecat"\n[stt]\nenabled=true\n'
        'model="saaras:v4"\nsample_rate=16000\naudio_fixture="voice.wav"\n',
        encoding="utf-8",
    )
    manifest = load_probe_manifest(manifest_path)
    assert manifest.stt.audio_fixture == fixture
    assert manifest.enabled_services() == ["stt"]
    assert manifest.to_summary()["stt"]["audio_fixture"] == "voice.wav"


def test_manifest_allows_stt_without_audio_fixture(tmp_path):
    manifest_path = tmp_path / "sarvam-doctor.toml"
    manifest_path.write_text(
        '[project]\nframework="pipecat"\n[stt]\nenabled=true\n'
        'model="saaras:v4"\nsample_rate=16000\n',
        encoding="utf-8",
    )

    manifest = load_probe_manifest(manifest_path)

    assert manifest.enabled_services() == ["stt"]
    assert manifest.stt.audio_fixture is None


class _STTEnvironment:
    version = "1.14.0"
    installed = True

    def prepare_service(self, service: str, values: dict[str, object]):
        return PreparedService(
            service=service,
            service_class=object,
            version=self.version,
            settings_values=dict(values),
        )


class _STTRuntime:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def run_stt(
        self,
        prepared: PreparedService,
        *,
        api_key: str,
        sample_rate: int,
        pcm: bytes,
        timeout_s: float,
        connect_only: bool = False,
    ) -> STTOutcome:
        self.calls.append(
            {
                "pcm": pcm,
                "connect_only": connect_only,
                "sample_rate": sample_rate,
            }
        )
        return STTOutcome(connected=True, connect_ms=12, total_ms=12)


def test_stt_without_fixture_checks_connection_and_skips_audio_honestly():
    runtime = _STTRuntime()
    config = STTSection(
        enabled=True,
        model="saaras:v4",
        sample_rate=16000,
        audio_fixture=None,
    )

    checks = STTAdapter(_STTEnvironment(), runtime).run(config, "secret")
    by_id = {check.check_id: check for check in checks}

    assert by_id["stt.dependency"].status is ProbeStatus.PASS
    assert by_id["stt.realtime.connection"].status is ProbeStatus.PASS
    assert "HANDSHAKE_ONLY" in by_id["stt.realtime.connection"].message
    assert by_id["stt.realtime.audio"].status is ProbeStatus.SKIP
    assert by_id["stt.realtime.transcription"].status is ProbeStatus.SKIP
    assert "no STT audio fixture" in by_id["stt.realtime.audio"].message
    assert "no STT audio fixture" in by_id["stt.realtime.transcription"].message
    assert "stt.fixture" not in by_id

    assert runtime.calls == [
        {"pcm": b"", "connect_only": True, "sample_rate": 16000}
    ]


def test_manifest_rejects_wrong_framework(tmp_path):
    path = tmp_path / "manifest.toml"
    path.write_text('[project]\nframework="livekit"\n[tts]\n', encoding="utf-8")
    with pytest.raises(ManifestError, match="must be `pipecat`"):
        load_probe_manifest(path)


def test_fixture_validates_shape_and_missing_file(tmp_path):
    path = tmp_path / "voice.wav"
    _write_wav(path)
    fixture = load_audio_fixture(path, 16000)
    assert fixture.duration_ms == 1000
    assert len(fixture.pcm) == 32000
    with pytest.raises(AudioFixtureError, match="does not match"):
        load_audio_fixture(path, 8000)
    with pytest.raises(MissingInputError):
        load_audio_fixture(tmp_path / "missing.wav", 16000)


def test_fixture_rejects_stereo(tmp_path):
    path = tmp_path / "stereo.wav"
    _write_wav(path, channels=2)
    with pytest.raises(AudioFixtureError, match="mono"):
        load_audio_fixture(path, 16000)


def test_error_mapping_distinguishes_http_and_websocket_auth():
    http = classify_http_error(
        403, {"error": {"code": "invalid_api_key_error", "message": "bad"}}
    )
    ws = classify_ws_error(status=401, close_code=1003)
    assert http.kind == ws.kind == "invalid_api_key"
    assert http.http_status == 403
    assert ws.http_status == 401 and ws.close_code == 1003


def test_forbidden_without_auth_code_is_not_reported_as_invalid_key():
    http = classify_http_error(403, {"message": "service not enabled"})
    ws = classify_ws_error(status=403, reason="service not enabled")
    assert http.kind == "forbidden"
    assert ws.kind == "forbidden"


@pytest.mark.parametrize(
    ("status", "body", "kind"),
    [
        (401, {"message": "bad key"}, "invalid_api_key"),
        (403, {"message": "not entitled"}, "forbidden"),
        (402, {"message": "quota"}, "insufficient_quota"),
        (429, {"error": {"code": "rate_limit_exceeded_error"}}, "account_rate_limit"),
        (500, {"message": "server"}, "server_error"),
        (400, {"message": "invalid model"}, "bad_request"),
        (422, {"message": "invalid voice"}, "bad_request"),
    ],
)
def test_mocked_transport_http_error_matrix(status, body, kind):
    error = classify_http_error(
        status,
        body,
        headers={"Retry-After": "3"} if status == 429 else None,
        api_key="transport-secret",
    )
    assert error.kind == kind
    assert error.http_status == status
    assert "transport-secret" not in error.message


def test_mocked_transport_timeout_and_malformed_response():
    timeout = classify_exception(TimeoutError("transport timed out"))
    malformed = classify_http_error(500, b"not-json")
    assert timeout.kind == "timeout"
    assert malformed.kind == "server_error"


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("insufficient_quota_error", "insufficient_quota"),
        ("rate_limit_exceeded_error", "account_rate_limit"),
        ("model_rate_limit_exceeded_error", "model_rate_limit"),
        ("seat_budget_exhausted_error", "seat_budget"),
    ],
)
def test_error_mapping_429_subtypes(code, kind):
    error = classify_http_error(429, {"error": {"code": code}})
    assert error.kind == kind
    assert error.retryable is False


def test_only_server_errors_are_retryable_and_secrets_are_redacted():
    assert classify_http_error(503).retryable
    assert not classify_http_error(422).retryable
    assert redact_secrets('{"api-subscription-key":"secret"}', "secret") == (
        '{"api-subscription-key":"<redacted>"}'
    )


def test_api_key_requires_explicit_dotenv(tmp_path, monkeypatch):
    secret_file = tmp_path / ".env"
    secret_file.write_text("SARVAM_API_KEY='local-secret'\n", encoding="utf-8")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    with pytest.raises(ProbeInputError):
        resolve_api_key(environ={}, dotenv_path=secret_file)
    assert resolve_api_key(
        environ={}, dotenv=True, dotenv_path=secret_file
    ) == "local-secret"


def test_service_selection_deduplicates_and_rejects_unknown():
    assert parse_service_selection("tts,stt,tts", ["stt"]) == ["tts", "stt"]
    with pytest.raises(Exception, match="unknown service"):
        parse_service_selection("rest", ["stt"])


def test_json_report_matches_result_contract_without_secret():
    report = ProbeReport(
        checks=[
            ProbeCheck(
                check_id="tts.realtime.audio",
                service="tts",
                status=ProbeStatus.SKIP,
                scope=ProbeScope.PIPECAT_TRANSPORT,
                message="not run",
            )
        ],
        selected_services=["tts"],
        timestamp="2026-01-01T00:00:00Z",
        tool_version="0.1.0",
    )
    payload = format_probe_json(report)
    assert '"status": "SKIP"' in payload
    assert '"scope": "pipecat_transport"' in payload
    assert "api_key" not in payload
