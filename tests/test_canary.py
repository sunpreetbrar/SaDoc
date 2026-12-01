from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from sarvam_doctor.canary.baseline import (
    BaselineError,
    build_baseline,
    environment_versions,
    load_baseline,
    save_baseline,
)
from sarvam_doctor.canary.compare import (
    CanaryResult,
    Snapshot,
    compare_snapshots,
    incomparable_reasons,
)
from sarvam_doctor.canary.report import format_canary_json, format_canary_text
from sarvam_doctor.canary.runner import (
    aggregate_checks,
    resolve_baseline_path,
    run_canary,
)
from sarvam_doctor.cli import cli
from sarvam_doctor.probe.manifest import (
    CanarySection,
    ManifestError,
    load_probe_manifest,
)
from sarvam_doctor.probe.models import (
    ProbeCheck,
    ProbeReport,
    ProbeScope,
    ProbeStatus,
)
from sarvam_doctor.wer import (
    ROMANIZED_HINDI_NORMALIZATION,
    word_error_analysis,
    word_error_rate,
)


class FakeEnvironment:
    version = "1.14.0"
    installed = True


def _write_manifest(
    tmp_path: Path,
    *,
    model: str = "bulbul:v4-flash",
    canary: str = "",
    stt: bool = False,
) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "sarvam-doctor.toml"
    text = '[project]\nframework = "pipecat"\n\n'
    if stt:
        text += (
            "[stt]\n"
            "enabled = true\n"
            'model = "saaras:v4"\n'
            "sample_rate = 16000\n"
            'audio_fixture = "voice.wav"\n'
            'reference_transcript = "hello world"\n'
        )
    text += (
        "[tts]\n"
        "enabled = true\n"
        f'model = "{model}"\n'
        'voice = "simran_en_customer"\n'
        'test_text = "Hello."\n'
    )
    text += canary
    path.write_text(text, encoding="utf-8")
    return path


def _check(
    status: ProbeStatus = ProbeStatus.PASS,
    *,
    duration: int | None = 1000,
    error_kind: str | None = None,
    http_status: int | None = None,
    provider_error_code: str | None = None,
    message: str = "ok",
    metrics: dict[str, object] | None = None,
    check_id: str = "tts.realtime.audio",
) -> ProbeCheck:
    return ProbeCheck(
        check_id=check_id,
        service="tts",
        status=status,
        scope=ProbeScope.PIPECAT_TRANSPORT,
        model="bulbul:v4-flash",
        duration_ms=duration,
        http_status=http_status,
        provider_error_code=provider_error_code,
        error_kind=error_kind,
        message=message,
        metrics=dict(metrics or {}),
    )


def _report(checks: list[ProbeCheck], *, pipecat: str = "1.14.0") -> ProbeReport:
    return ProbeReport(
        checks=checks,
        selected_services=["tts"],
        pipecat_version=pipecat,
        pipecat_installed=True,
        timestamp="2026-01-01T00:00:00Z",
        tool_version="0.1.0",
    )


def _snapshot(
    checks: list[dict[str, object]],
    *,
    services: tuple[str, ...] = ("tts",),
    pipecat: str = "1.14.0",
    fixtures: dict[str, object] | None = None,
    identity: dict[str, object] | None = None,
    behaviour: dict[str, object] | None = None,
) -> Snapshot:
    return Snapshot(
        environment=environment_versions(pipecat, True),
        config_identity=identity or {"services": list(services)},
        fixtures=fixtures or {},
        checks=checks,
        behaviour=behaviour
        or {
            "reference_transcript": {"provided": False},
            "wer": None,
        },
        config={},
        timestamp="2026-01-01T00:00:00Z",
        tool_version="0.1.0",
        pipecat_version=pipecat,
        pipecat_installed=True,
    )


def _dict_check(
    status: str = "PASS",
    *,
    duration: int | None = 1000,
    error_kind: str | None = None,
    http_status: int | None = None,
    provider_error_code: str | None = None,
    metrics: dict[str, object] | None = None,
    check_id: str = "tts.realtime.audio",
) -> dict[str, object]:
    return {
        "check_id": check_id,
        "service": "tts",
        "status": status,
        "scope": "pipecat_transport",
        "model": "bulbul:v4-flash",
        "duration_ms": duration,
        "http_status": http_status,
        "provider_error_code": provider_error_code,
        "error_kind": error_kind,
        "message": "check message",
        "remediation": None,
        "metrics": dict(metrics or {}),
    }


def _setup_cli(tmp_path: Path, monkeypatch, state: dict[str, list[ProbeCheck]]):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SARVAM_API_KEY", "super-secret")
    _write_manifest(tmp_path)
    monkeypatch.setattr(
        "sarvam_doctor.canary.runner.create_environment",
        lambda: FakeEnvironment(),
    )
    monkeypatch.setattr(
        "sarvam_doctor.canary.runner.create_runtime",
        lambda: object(),
    )
    calls: list[list[str]] = []

    def fake_run_probe(manifest, services, *, api_key, environment, runtime):
        calls.append(list(services))
        return _report(list(state["checks"]))

    monkeypatch.setattr(
        "sarvam_doctor.canary.runner.run_probe", fake_run_probe
    )
    return calls


def test_wer_calculation():
    assert word_error_rate("hello world", "hello world") == 0.0
    assert word_error_rate("hello world", "hello word") == 0.5
    assert word_error_rate("hello world", "hello big world") == 0.5
    assert word_error_rate("", "anything") == 0.0
    assert word_error_rate("Hello, world!", "hello world") == 0.0


def test_romanized_hindi_variants_keep_raw_wer_and_normalize_separately():
    reference = "Bhaiyon behnon aur mitro mai bas itna hi kehna chahta hu"
    hypothesis = "Bhaiyon behnon. Aur mitron. Main bas itna hi kehna chahta hoon."

    raw = word_error_analysis(reference, hypothesis)
    normalized = word_error_analysis(reference, hypothesis, normalized=True)

    assert raw["wer"] == pytest.approx(3 / 11)
    assert raw["substitutions"] == 3
    assert raw["insertions"] == 0
    assert raw["deletions"] == 0
    assert normalized["wer"] == 0.0
    assert normalized["substitutions"] == 0
    assert normalized["insertions"] == 0
    assert normalized["deletions"] == 0
    assert ROMANIZED_HINDI_NORMALIZATION == "romanized_hindi_v1"


@pytest.mark.parametrize(
    "reference, hypothesis, expected",
    [
        ("hello world", "hello brave world", (0, 1, 0)),
        ("hello brave world", "hello world", (0, 0, 1)),
        ("hello world", "hello planet", (1, 0, 0)),
    ],
)
def test_word_error_analysis_reports_genuine_errors(
    reference, hypothesis, expected
):
    analysis = word_error_analysis(reference, hypothesis)
    assert (
        analysis["substitutions"],
        analysis["insertions"],
        analysis["deletions"],
    ) == expected


def test_canary_config_defaults_and_validation(tmp_path):
    path = _write_manifest(
        tmp_path,
        canary=(
            "\n[canary]\n"
            'baseline = "custom/baseline.json"\n'
            "repetitions = 3\n"
            "max_latency_increase_pct = 25\n"
            "min_latency_baseline_ms = 750\n"
            "max_wer = 0.2\n"
        ),
    )
    manifest = load_probe_manifest(path)
    assert manifest.canary.baseline == "custom/baseline.json"
    assert manifest.canary.repetitions == 3
    assert manifest.canary.max_latency_increase_pct == 25.0
    assert manifest.canary.min_latency_baseline_ms == 750
    assert manifest.canary.max_wer == 0.2

    defaults = load_probe_manifest(_write_manifest(tmp_path / "defaults"))
    assert defaults.canary.baseline == ".sarvam-doctor/baseline.json"
    assert defaults.canary.repetitions == 1
    assert defaults.canary.max_wer is None


@pytest.mark.parametrize(
    "canary, message",
    [
        ("\n[canary]\nrepetitions = 4\n", "at most 3"),
        ("\n[canary]\nrepetitions = 0\n", "at least 1"),
        ("\n[canary]\nmax_wer = 1.5\n", "at most 1"),
        ("\n[canary]\nmax_latency_increase_pct = -1\n", "at least 0"),
        ("\n[canary]\nunknown = true\n", "unknown key"),
    ],
)
def test_canary_config_rejects_invalid_values(tmp_path, canary, message):
    path = _write_manifest(tmp_path, canary=canary)
    with pytest.raises(ManifestError, match=message):
        load_probe_manifest(path)


def test_reference_transcript_is_parsed_without_leaking_text(tmp_path):
    path = _write_manifest(tmp_path, stt=True)
    (tmp_path / "voice.wav").write_bytes(b"not read by the manifest")
    manifest = load_probe_manifest(path)
    assert manifest.stt.reference_transcript == "hello world"
    summary = manifest.to_summary()["stt"]
    assert summary["reference_transcript_provided"] is True
    assert summary["reference_transcript_chars"] == len("hello world")
    assert "hello world" not in json.dumps(summary)


def test_baseline_round_trip_and_schema_rejection(tmp_path):
    path = _write_manifest(tmp_path)
    manifest = load_probe_manifest(path)
    report = _report(
        [
            _check(
                message='{"api-subscription-key": "super-secret"}',
            )
        ]
    )
    data = build_baseline(
        manifest, report, repetitions=1, api_key="super-secret"
    )
    baseline_path = tmp_path / ".sarvam-doctor" / "baseline.json"
    save_baseline(baseline_path, data)
    rendered = baseline_path.read_text(encoding="utf-8")
    assert "super-secret" not in rendered
    assert "<redacted>" in rendered

    loaded = load_baseline(baseline_path)
    assert loaded.schema_version == 1
    assert loaded.checks[0]["check_id"] == "tts.realtime.audio"
    assert loaded.data["repetitions"] == 1

    invalid = tmp_path / "invalid.json"
    invalid.write_text(
        json.dumps({"schema_version": 99, "checks": []}), encoding="utf-8"
    )
    with pytest.raises(BaselineError, match="schema_version 99"):
        load_baseline(invalid)

    missing = tmp_path / "missing-schema.json"
    missing.write_text(json.dumps({"checks": []}), encoding="utf-8")
    with pytest.raises(BaselineError, match="schema_version"):
        load_baseline(missing)


def test_pass_to_fail_is_a_contract_regression():
    baseline = _snapshot([_dict_check("PASS")])
    current = _snapshot(
        [
            _dict_check(
                "FAIL",
                error_kind="bad_request",
                http_status=400,
                provider_error_code="bad_request_error",
            )
        ]
    )
    result = compare_snapshots(
        baseline,
        current,
        CanarySection(),
        baseline_path="baseline.json",
    )
    assert result.baseline_status == "COMPARABLE"
    assert result.current_status == "FAIL"
    assert len(result.regressions) == 1
    regression = result.regressions[0]
    assert regression["classification"] == "CONTRACT_REGRESSION"
    assert regression["severity"] == "ERROR"
    assert result.has_regressions()


def test_fail_to_pass_is_an_improvement():
    baseline = _snapshot([_dict_check("FAIL", error_kind="bad_request")])
    current = _snapshot([_dict_check("PASS")])
    result = compare_snapshots(
        baseline,
        current,
        CanarySection(),
        baseline_path="baseline.json",
    )
    assert result.regressions == []
    assert result.improvements[0]["classification"] == "IMPROVEMENT"
    assert result.current_status == "PASS"


def test_transient_outage_is_infra_unavailable_not_a_regression():
    baseline = _snapshot([_dict_check("PASS")])
    current = _snapshot(
        [
            _dict_check(
                "FAIL",
                error_kind="server_error",
                http_status=503,
            )
        ]
    )
    result = compare_snapshots(
        baseline,
        current,
        CanarySection(),
        baseline_path="baseline.json",
    )
    assert result.regressions == []
    assert result.current_status == "INFRA_UNAVAILABLE"
    assert result.warnings[0]["classification"] == "INFRA_UNAVAILABLE"
    assert result.summary["infra_unavailable"] == 1


def test_latency_threshold_and_absolute_floor():
    exceeded = compare_snapshots(
        _snapshot([_dict_check("PASS", duration=1000)]),
        _snapshot([_dict_check("PASS", duration=1400)]),
        CanarySection(max_latency_increase_pct=30, min_latency_baseline_ms=500),
        baseline_path="baseline.json",
    )
    assert exceeded.regressions == []
    assert exceeded.warnings[0]["classification"] == "PERFORMANCE_WARNING"
    assert exceeded.warnings[0]["latency_change_pct"] == 40.0

    below_floor = compare_snapshots(
        _snapshot([_dict_check("PASS", duration=100)]),
        _snapshot([_dict_check("PASS", duration=1000)]),
        CanarySection(max_latency_increase_pct=30, min_latency_baseline_ms=500),
        baseline_path="baseline.json",
    )
    assert below_floor.warnings == []

    within_threshold = compare_snapshots(
        _snapshot([_dict_check("PASS", duration=1000)]),
        _snapshot([_dict_check("PASS", duration=1200)]),
        CanarySection(max_latency_increase_pct=30, min_latency_baseline_ms=500),
        baseline_path="baseline.json",
    )
    assert within_threshold.warnings == []


def test_wer_threshold_is_behaviour_regression():
    baseline = _snapshot(
        [_dict_check("PASS", check_id="stt.realtime.transcription", metrics={"wer": 0.05})],
        services=("stt",),
        behaviour={
            "reference_transcript": {"provided": True, "sha256": "abc"},
            "wer": 0.05,
        },
    )
    current = _snapshot(
        [_dict_check("PASS", check_id="stt.realtime.transcription", metrics={"wer": 0.25})],
        services=("stt",),
        behaviour={
            "reference_transcript": {"provided": True, "sha256": "abc"},
            "wer": 0.25,
        },
    )
    result = compare_snapshots(
        baseline,
        current,
        CanarySection(max_wer=0.15),
        baseline_path="baseline.json",
    )
    assert result.regressions[0]["classification"] == "BEHAVIOUR_REGRESSION"
    assert result.behaviour["status"] == "FAIL"
    assert result.behaviour["current_wer"] == 0.25


def test_behaviour_threshold_is_skipped_without_reference_or_max_wer():
    no_reference = compare_snapshots(
        _snapshot([]),
        _snapshot([]),
        CanarySection(max_wer=0.15),
        baseline_path="baseline.json",
    )
    assert no_reference.behaviour["status"] == "SKIP"
    assert no_reference.behaviour["reason"] == "no reference transcript"

    no_threshold = compare_snapshots(
        _snapshot(
            [],
            behaviour={
                "reference_transcript": {"provided": True, "sha256": "abc"},
                "wer": 0.05,
            },
        ),
        _snapshot(
            [],
            behaviour={
                "reference_transcript": {"provided": True, "sha256": "abc"},
                "wer": 0.05,
            },
        ),
        CanarySection(),
        baseline_path="baseline.json",
    )
    assert no_threshold.behaviour["status"] == "SKIP"
    assert no_threshold.behaviour["reason"] == "max_wer not configured"


def test_incomparable_baseline_for_config_fixture_and_pipecat_major():
    baseline = _snapshot(
        [_dict_check("PASS")],
        identity={"services": ["stt"], "stt": {"model": "saaras:v4"}},
        fixtures={"stt_audio": {"path": "voice.wav", "sha256": "aaa"}},
    )
    current = _snapshot(
        [_dict_check("PASS")],
        identity={"services": ["stt"], "stt": {"model": "saaras:v5"}},
        fixtures={"stt_audio": {"path": "voice.wav", "sha256": "bbb"}},
    )
    reasons = incomparable_reasons(baseline, current)
    assert any("stt.model" in reason for reason in reasons)
    assert any("stt_audio" in reason for reason in reasons)

    major = _snapshot(
        [_dict_check("PASS")],
        identity={"services": ["stt"], "stt": {"model": "saaras:v4"}},
        fixtures={"stt_audio": {"path": "voice.wav", "sha256": "aaa"}},
        pipecat="2.0.0",
    )
    reasons = incomparable_reasons(baseline, major)
    assert any("Pipecat major version" in reason for reason in reasons)

    result = compare_snapshots(
        baseline,
        current,
        CanarySection(),
        baseline_path="baseline.json",
    )
    assert result.baseline_status == "INCOMPARABLE"
    assert result.current_status == "INCOMPARABLE"
    assert result.checks == []
    assert result.incomparable_reasons


def test_disabled_service_fixture_changes_do_not_make_baseline_incomparable():
    baseline = _snapshot(
        [_dict_check("PASS")],
        identity={"services": ["tts"]},
        fixtures={
            "stt_audio": {"path": "voice.wav", "sha256": "aaa"},
            "tts_test_text": {"path": "text.txt", "sha256": "same"},
        },
    )
    current = _snapshot(
        [_dict_check("PASS")],
        identity={"services": ["tts"]},
        fixtures={
            "stt_audio": {"path": "voice.wav", "sha256": "bbb"},
            "tts_test_text": {"path": "text.txt", "sha256": "same"},
        },
    )

    assert incomparable_reasons(baseline, current) == []


def test_aggregate_repeated_runs_uses_median_and_worst_status():
    aggregated = aggregate_checks(
        [
            [_check(duration=100)],
            [_check(duration=300)],
            [_check(duration=200)],
        ]
    )
    assert aggregated[0].duration_ms == 200
    assert aggregated[0].status is ProbeStatus.PASS

    failed = aggregate_checks(
        [
            [_check(duration=100)],
            [_check(duration=300, status=ProbeStatus.FAIL, error_kind="bad_request")],
            [_check(duration=200)],
        ]
    )
    assert failed[0].status is ProbeStatus.FAIL
    assert failed[0].error_kind == "bad_request"


def test_canary_uses_probe_services_and_repetitions(tmp_path):
    path = _write_manifest(
        tmp_path, canary="\n[canary]\nrepetitions = 3\n"
    )
    manifest = load_probe_manifest(path)
    calls: list[list[str]] = []

    def fake_run_probe(manifest, services, *, api_key, environment, runtime):
        calls.append(list(services))
        duration = 100 if len(calls) == 1 else (300 if len(calls) == 2 else 200)
        return _report([_check(duration=duration)])

    import sarvam_doctor.canary.runner as runner

    original = runner.run_probe
    runner.run_probe = fake_run_probe
    try:
        result = run_canary(
            manifest,
            baseline_path=tmp_path / "baseline.json",
            record_baseline=True,
            api_key="secret",
            environment=FakeEnvironment(),
            runtime=object(),
            assume_yes=True,
        )
    finally:
        runner.run_probe = original

    assert calls == [["tts"], ["tts"], ["tts"]]
    assert result.recorded is True
    baseline = load_baseline(tmp_path / "baseline.json")
    assert baseline.checks[0]["duration_ms"] == 200
    assert baseline.data["repetitions"] == 3


def test_record_baseline_runs_all_enabled_services_and_keeps_stt_skips(
    tmp_path, monkeypatch
):
    manifest_path = tmp_path / "sarvam-doctor.toml"
    manifest_path.write_text(
        '[project]\nframework="pipecat"\n\n'
        "[stt]\nenabled=true\n"
        'model="saaras:v4"\nsample_rate=16000\n'
        'reference_transcript="hello world"\n\n'
        "[tts]\nenabled=true\n"
        'model="bulbul:v4-flash"\n'
        'voice="simran_en_customer"\n'
        'test_text="Hello."\n',
        encoding="utf-8",
    )
    manifest = load_probe_manifest(manifest_path)
    calls: list[list[str]] = []
    checks = [
        ProbeCheck(
            check_id="stt.dependency",
            service="stt",
            status=ProbeStatus.PASS,
            scope=ProbeScope.LOCAL_CONFIG,
            model="saaras:v4",
            message="dependency ok",
        ),
        ProbeCheck(
            check_id="stt.realtime.connection",
            service="stt",
            status=ProbeStatus.PASS,
            scope=ProbeScope.PIPECAT_TRANSPORT,
            model="saaras:v4",
            message="HANDSHAKE_ONLY: connection ok",
        ),
        ProbeCheck(
            check_id="stt.realtime.audio",
            service="stt",
            status=ProbeStatus.SKIP,
            scope=ProbeScope.PIPECAT_TRANSPORT,
            model="saaras:v4",
            message="no STT audio fixture is configured",
        ),
        ProbeCheck(
            check_id="stt.realtime.transcription",
            service="stt",
            status=ProbeStatus.SKIP,
            scope=ProbeScope.PIPECAT_TRANSPORT,
            model="saaras:v4",
            message="no STT audio fixture is configured",
        ),
    ]

    def fake_run_probe(manifest, services, *, api_key, environment, runtime):
        calls.append(list(services))
        return _report(checks)

    monkeypatch.setattr(
        "sarvam_doctor.canary.runner.run_probe", fake_run_probe
    )

    result = run_canary(
        manifest,
        baseline_path=tmp_path / "baseline.json",
        record_baseline=True,
        api_key="secret",
        environment=FakeEnvironment(),
        runtime=object(),
        assume_yes=True,
    )

    assert calls == [["stt", "tts"]]
    baseline = load_baseline(tmp_path / "baseline.json")
    statuses = {
        check["check_id"]: check["status"] for check in baseline.checks
    }
    assert statuses["stt.realtime.connection"] == "PASS"
    assert statuses["stt.realtime.audio"] == "SKIP"
    assert statuses["stt.realtime.transcription"] == "SKIP"
    assert result.behaviour["status"] == "SKIP"
    assert result.behaviour["reason"] == "no transcript produced by the probe"


def test_record_baseline_does_not_overwrite_without_confirmation(
    tmp_path, monkeypatch
):
    state = {"checks": [_check()]}
    calls = _setup_cli(tmp_path, monkeypatch, state)
    runner = CliRunner()

    first = runner.invoke(cli, ["canary", "--record-baseline"])
    assert first.exit_code == 0, first.output
    baseline_path = tmp_path / ".sarvam-doctor" / "baseline.json"
    original = baseline_path.read_text(encoding="utf-8")
    assert calls == [["tts"]]

    second = runner.invoke(cli, ["canary", "--record-baseline"])
    assert second.exit_code == 2
    assert "already exists" in second.output
    assert "--yes" in second.output
    assert baseline_path.read_text(encoding="utf-8") == original

    third = runner.invoke(cli, ["canary", "--record-baseline", "--yes"])
    assert third.exit_code == 0, third.output
    assert calls == [["tts"], ["tts"]]


def test_record_baseline_prompts_when_interactive(tmp_path, monkeypatch):
    state = {"checks": [_check()]}
    _setup_cli(tmp_path, monkeypatch, state)
    monkeypatch.setattr(
        "sarvam_doctor.canary.runner._is_interactive", lambda: True
    )
    runner = CliRunner()
    assert runner.invoke(cli, ["canary", "--record-baseline"]).exit_code == 0
    baseline_path = tmp_path / ".sarvam-doctor" / "baseline.json"
    original = baseline_path.read_text(encoding="utf-8")

    declined = runner.invoke(
        cli, ["canary", "--record-baseline"], input="n\n"
    )
    assert declined.exit_code == 2
    assert "not overwritten" in declined.output
    assert baseline_path.read_text(encoding="utf-8") == original

    accepted = runner.invoke(
        cli, ["canary", "--record-baseline"], input="y\n"
    )
    assert accepted.exit_code == 0, accepted.output


def test_canary_cli_json_regression_exits_one(tmp_path, monkeypatch):
    state = {"checks": [_check()]}
    _setup_cli(tmp_path, monkeypatch, state)
    runner = CliRunner()

    recorded = runner.invoke(cli, ["canary", "--record-baseline"])
    assert recorded.exit_code == 0, recorded.output

    state["checks"] = [
        _check(
            ProbeStatus.FAIL,
            error_kind="bad_request",
            http_status=400,
            provider_error_code="bad_request_error",
        )
    ]
    result = runner.invoke(cli, ["canary", "--format", "json"])
    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    assert payload["baseline_status"] == "COMPARABLE"
    assert payload["current_status"] == "FAIL"
    assert payload["regressions"][0]["classification"] == "CONTRACT_REGRESSION"
    assert "super-secret" not in result.output


def test_canary_cli_missing_baseline_exits_two(tmp_path, monkeypatch):
    state = {"checks": [_check()]}
    calls = _setup_cli(tmp_path, monkeypatch, state)
    result = CliRunner().invoke(cli, ["canary", "--format", "json"])
    assert result.exit_code == 2
    payload = json.loads(result.output)
    assert payload["baseline_status"] == "MISSING"
    assert payload["current_status"] == "NOT_RUN"
    assert "--record-baseline" in payload["message"]
    assert calls == []


def test_canary_does_not_run_probe_for_incomparable_baseline(
    tmp_path, monkeypatch
):
    state = {"checks": [_check()]}
    calls = _setup_cli(tmp_path, monkeypatch, state)
    runner = CliRunner()

    recorded = runner.invoke(cli, ["canary", "--record-baseline"])
    assert recorded.exit_code == 0, recorded.output
    assert len(calls) == 1

    _write_manifest(tmp_path, model="bulbul:v5")
    result = runner.invoke(cli, ["canary", "--format", "json"])
    assert result.exit_code == 2, result.output
    payload = json.loads(result.output)
    assert payload["baseline_status"] == "INCOMPARABLE"
    assert any("tts.model" in reason for reason in payload["incomparable_reasons"])
    assert len(calls) == 1


def test_canary_invalid_baseline_exits_two(tmp_path, monkeypatch):
    state = {"checks": [_check()]}
    _setup_cli(tmp_path, monkeypatch, state)
    baseline_path = tmp_path / ".sarvam-doctor" / "baseline.json"
    baseline_path.parent.mkdir(parents=True)
    baseline_path.write_text(
        json.dumps({"schema_version": 99, "checks": []}), encoding="utf-8"
    )
    result = CliRunner().invoke(cli, ["canary"])
    assert result.exit_code == 2
    assert "schema_version 99" in result.output


def test_canary_help_mentions_live_usage_and_safety():
    result = CliRunner().invoke(cli, ["canary", "--help"])
    assert result.exit_code == 0
    assert "may consume Sarvam credits" in result.output
    assert "--record-baseline" in result.output
    assert "--yes" in result.output


def test_baseline_and_report_contain_no_api_key_or_auth_header(tmp_path):
    path = _write_manifest(tmp_path)
    manifest = load_probe_manifest(path)
    secret = "super-secret"
    report = _report(
        [
            _check(
                message=f'authorization: Bearer {secret} api-subscription-key={secret}'
            )
        ]
    )
    data = build_baseline(manifest, report, repetitions=1, api_key=secret)
    baseline_path = tmp_path / "baseline.json"
    save_baseline(baseline_path, data)
    rendered = baseline_path.read_text(encoding="utf-8")
    assert secret not in rendered
    assert "<redacted>" in rendered

    baseline = _snapshot(
        [dict(data["checks"][0])],
        behaviour=data["behaviour"],
    )
    current = _snapshot(
        [
            _dict_check(
                "FAIL",
                error_kind="bad_request",
                http_status=400,
            )
        ]
    )
    result = compare_snapshots(
        baseline,
        current,
        CanarySection(),
        baseline_path=str(baseline_path),
        api_key=secret,
    )
    payload = format_canary_json(result)
    assert secret not in payload
    text = _render_text(result)
    assert secret not in text


def _render_text(result: CanaryResult) -> str:
    import io

    buffer = io.StringIO()
    format_canary_text(result, stream=buffer)
    return buffer.getvalue()


def test_resolve_baseline_path_relative_to_manifest(tmp_path):
    path = _write_manifest(tmp_path)
    manifest = load_probe_manifest(path)
    assert resolve_baseline_path(manifest) == (
        tmp_path / ".sarvam-doctor" / "baseline.json"
    )
    assert resolve_baseline_path(manifest, Path("custom.json")) == (
        tmp_path / "custom.json"
    )
