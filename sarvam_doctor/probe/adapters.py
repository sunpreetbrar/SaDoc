"""Service adapters shared by ``probe`` and (later) ``canary``.

Each adapter owns the exact request behaviour for one Sarvam service. The
runtime is injected so adapters stay offline-testable.
"""

from __future__ import annotations

from typing import Any, Protocol

from ..introspection import version_at_least, version_tuple
from ..wer import (
    ROMANIZED_HINDI_NORMALIZATION,
    normalize_words,
    word_error_analysis,
)
from .audio import (
    AudioFixture,
    AudioFixtureError,
    MissingInputError,
    load_audio_fixture,
)
from .environment import (
    DependencyError,
    DependencyUnavailable,
    PreparedService,
)
from .errors import ProviderError, redact_secrets
from .harness import LLMOutcome, STTOutcome, TTSOutcome
from .manifest import LLMSection, STTSection, TTSSection
from .models import ProbeCheck, ProbeScope, ProbeStatus


class ProbeEnvironment(Protocol):
    version: str | None
    installed: bool

    def prepare_service(
        self, service: str, values: dict[str, object]
    ) -> PreparedService: ...


class ProbeRuntime(Protocol):
    def run_stt(
        self,
        prepared: PreparedService,
        *,
        api_key: str,
        sample_rate: int,
        pcm: bytes,
        timeout_s: float,
        connect_only: bool = False,
    ) -> STTOutcome: ...

    def run_tts(
        self,
        prepared: PreparedService,
        *,
        api_key: str,
        text: str,
        sample_rate: int | None,
        timeout_s: float,
    ) -> TTSOutcome: ...

    def run_llm(
        self,
        prepared: PreparedService,
        *,
        api_key: str,
        prompt: str,
        max_tokens: int,
        timeout_s: float,
    ) -> LLMOutcome: ...


def _check(
    *,
    check_id: str,
    service: str,
    status: ProbeStatus,
    scope: ProbeScope,
    model: str | None,
    message: str,
    duration_ms: int | None = None,
    error: ProviderError | None = None,
    remediation: str | None = None,
    metrics: dict[str, object] | None = None,
) -> ProbeCheck:
    return ProbeCheck(
        check_id=check_id,
        service=service,
        status=status,
        scope=scope,
        model=model,
        duration_ms=duration_ms,
        http_status=error.http_status if error else None,
        provider_error_code=error.provider_error_code if error else None,
        request_id=error.request_id if error else None,
        message=message,
        remediation=remediation or (error.remediation if error else None),
        error_kind=error.kind if error else None,
        metrics=dict(metrics or {}),
    )


def _retry_note(outcome: STTOutcome | TTSOutcome | LLMOutcome) -> str:
    if outcome.retries:
        return (
            " One bounded retry was attempted "
            f"(total attempts: {outcome.retries + 1})."
        )
    return ""


def _with_retry(call: Any) -> Any:
    first = call()
    if first.error is not None and first.error.retryable:
        second = call()
        second.retries = first.retries + 1
        return second
    return first


def _dependency_check(
    service: str,
    model: str | None,
    prepared: PreparedService,
) -> ProbeCheck:
    version = prepared.version
    parsed = version_tuple(version)
    if parsed is not None and not version_at_least(parsed, (1, 14)):
        return _check(
            check_id=f"{service}.dependency",
            service=service,
            status=ProbeStatus.WARN,
            scope=ProbeScope.LOCAL_CONFIG,
            model=model,
            message=(
                f"{prepared.service} loaded from Pipecat {version}, which is "
                "older than the verified 1.14 release; the live check will "
                "still use the installed API."
            ),
            duration_ms=0,
            remediation="Upgrade to Pipecat 1.14 or newer for verified behaviour.",
        )
    return _check(
        check_id=f"{service}.dependency",
        service=service,
        status=ProbeStatus.PASS,
        scope=ProbeScope.LOCAL_CONFIG,
        model=model,
        message=(
            f"{prepared.service} loaded from Pipecat {version or 'unknown'}; "
            "the declared settings were accepted."
        ),
        duration_ms=0,
    )


def _dependency_skip(
    service: str,
    model: str | None,
    exc: Exception,
    *,
    api_key: str,
) -> ProbeCheck:
    return _check(
        check_id=f"{service}.dependency",
        service=service,
        status=ProbeStatus.SKIP,
        scope=ProbeScope.LOCAL_CONFIG,
        model=model,
        message=redact_secrets(str(exc), api_key),
        duration_ms=0,
        remediation=(
            "Install `pipecat-ai[sarvam]` in the same environment that runs "
            "sarvam-doctor, then re-run the probe."
        ),
    )


def _dependency_fail(
    service: str,
    model: str | None,
    exc: Exception,
    *,
    api_key: str,
) -> ProbeCheck:
    return _check(
        check_id=f"{service}.dependency",
        service=service,
        status=ProbeStatus.FAIL,
        scope=ProbeScope.LOCAL_CONFIG,
        model=model,
        message=redact_secrets(str(exc), api_key),
        duration_ms=0,
        remediation=(
            "Fix the declared service, model, voice, or settings, or upgrade "
            "the installed Pipecat release."
        ),
    )


def _transport_skips(
    service: str,
    model: str | None,
    reason: str,
    check_ids: list[str],
) -> list[ProbeCheck]:
    return [
        _check(
            check_id=check_id,
            service=service,
            status=ProbeStatus.SKIP,
            scope=ProbeScope.PIPECAT_TRANSPORT,
            model=model,
            message=reason,
            duration_ms=0,
        )
        for check_id in check_ids
    ]


def _runtime_failure_checks(
    service: str,
    model: str | None,
    exc: Exception,
    transport_ids: list[str],
    *,
    api_key: str,
) -> list[ProbeCheck]:
    if isinstance(exc, DependencyUnavailable):
        status = ProbeStatus.SKIP
        remediation = (
            "Install `pipecat-ai[sarvam]` in the environment that runs "
            "sarvam-doctor, then re-run the probe."
        )
    else:
        status = ProbeStatus.FAIL
        remediation = (
            "Fix the installed Pipecat version or the declared service "
            "configuration before re-running the probe."
        )
    return [
        _check(
            check_id=f"{service}.harness",
            service=service,
            status=status,
            scope=ProbeScope.LOCAL_CONFIG,
            model=model,
            message=redact_secrets(str(exc), api_key),
            duration_ms=0,
            remediation=remediation,
        )
    ] + _transport_skips(
        service,
        model,
        "Skipped because the Pipecat test harness could not start.",
        transport_ids,
    )


def _fixture_check(config: STTSection, fixture: AudioFixture | None, error: str | None) -> ProbeCheck:
    if error is not None:
        return _check(
            check_id="stt.fixture",
            service="stt",
            status=ProbeStatus.FAIL,
            scope=ProbeScope.LOCAL_CONFIG,
            model=config.model,
            message=error,
            duration_ms=0,
            remediation=(
                "Provide a short, non-sensitive mono 16-bit PCM WAV fixture at "
                "the configured sample rate."
            ),
        )
    assert fixture is not None
    return _check(
        check_id="stt.fixture",
        service="stt",
        status=ProbeStatus.PASS,
        scope=ProbeScope.LOCAL_CONFIG,
        model=config.model,
        message=(
            "Fixture is mono 16-bit PCM at "
            f"{fixture.sample_rate} Hz ({fixture.duration_ms} ms)."
        ),
        duration_ms=0,
    )


def _stt_metrics(config: STTSection, outcome: STTOutcome) -> dict[str, object]:
    """Return diagnostics and safe behavioural metrics for the STT check."""

    metrics: dict[str, object] = {
        "audio_bytes_read": outcome.audio_bytes_read,
        "audio_bytes_queued": outcome.audio_bytes_queued,
        "audio_bytes_expected": outcome.audio_bytes_expected,
        "audio_bytes_transmitted": outcome.audio_bytes_transmitted,
        "audio_bytes_pending": outcome.audio_bytes_pending,
        "audio_frames": outcome.audio_frames,
        "audio_input_frame_sizes": list(outcome.audio_input_frame_sizes),
        "audio_frame_sizes": list(outcome.audio_frame_sizes),
        "audio_transmission_chunks": outcome.audio_transmission_chunks,
        "first_audio_transmission_ms": outcome.first_audio_transmission_ms,
        "last_audio_transmission_ms": outcome.last_audio_transmission_ms,
        "audio_delivery_complete": outcome.audio_delivery_complete,
        "end_signal_sent": outcome.end_signal_sent,
        "end_signal_elapsed_ms": outcome.end_signal_elapsed_ms,
        "vad_events": list(outcome.vad_events),
        "finalized_transcription_events": outcome.finalized_transcription_events,
        "completion_event_received": outcome.completion_observed,
        "transcription_events": list(outcome.transcription_events),
    }
    reference = config.reference_transcript
    if reference is not None and outcome.transcript:
        raw = word_error_analysis(reference, outcome.transcript)
        metrics.update(
            {
                "wer": round(float(raw["wer"]), 6),
                "reference_words": len(normalize_words(reference)),
                "hypothesis_words": len(normalize_words(outcome.transcript)),
                "wer_substitutions": raw["substitutions"],
                "wer_insertions": raw["insertions"],
                "wer_deletions": raw["deletions"],
                "wer_alignment": raw["alignment"],
            }
        )
        if config.normalization == ROMANIZED_HINDI_NORMALIZATION:
            normalized = word_error_analysis(
                reference, outcome.transcript, normalized=True
            )
            metrics.update(
                {
                    "normalized_wer": round(float(normalized["wer"]), 6),
                    "normalized_wer_substitutions": normalized["substitutions"],
                    "normalized_wer_insertions": normalized["insertions"],
                    "normalized_wer_deletions": normalized["deletions"],
                    "normalized_wer_alignment": normalized["alignment"],
                    "normalization": ROMANIZED_HINDI_NORMALIZATION,
                }
            )
    return metrics


class STTAdapter:
    def __init__(self, environment: ProbeEnvironment, runtime: ProbeRuntime) -> None:
        self.environment = environment
        self.runtime = runtime

    def run(self, config: STTSection, api_key: str) -> list[ProbeCheck]:
        checks: list[ProbeCheck] = []
        assert config.sample_rate is not None

        fixture: AudioFixture | None = None
        fixture_error: str | None = None
        if config.audio_fixture is not None:
            try:
                fixture = load_audio_fixture(
                    config.audio_fixture, config.sample_rate
                )
            except MissingInputError:
                raise
            except AudioFixtureError as exc:
                fixture_error = redact_secrets(str(exc), api_key)

        try:
            prepared = self.environment.prepare_service(
                config.service, config.settings_values()
            )
        except DependencyUnavailable as exc:
            checks.append(_dependency_skip("stt", config.model, exc, api_key=api_key))
            if fixture is not None or fixture_error is not None:
                checks.append(_fixture_check(config, fixture, fixture_error))
            checks.extend(
                _transport_skips(
                    "stt",
                    config.model,
                    "Skipped because the Pipecat dependency is unavailable.",
                    [
                        "stt.realtime.connection",
                        "stt.realtime.audio",
                        "stt.realtime.transcription",
                    ],
                )
            )
            return checks
        except DependencyError as exc:
            checks.append(_dependency_fail("stt", config.model, exc, api_key=api_key))
            if fixture is not None or fixture_error is not None:
                checks.append(_fixture_check(config, fixture, fixture_error))
            checks.extend(
                _transport_skips(
                    "stt",
                    config.model,
                    "Skipped because the Pipecat service configuration is invalid.",
                    [
                        "stt.realtime.connection",
                        "stt.realtime.audio",
                        "stt.realtime.transcription",
                    ],
                )
            )
            return checks

        checks.append(_dependency_check("stt", config.model, prepared))
        if config.audio_fixture is not None:
            checks.append(_fixture_check(config, fixture, fixture_error))

        if config.audio_fixture is not None and fixture is None:
            checks.extend(
                _transport_skips(
                    "stt",
                    config.model,
                    "Skipped because the audio fixture is invalid.",
                    [
                        "stt.realtime.connection",
                        "stt.realtime.audio",
                        "stt.realtime.transcription",
                    ],
                )
            )
            return checks

        try:
            outcome = _with_retry(
                lambda: self.runtime.run_stt(
                    prepared,
                    api_key=api_key,
                    sample_rate=config.sample_rate,
                    pcm=fixture.pcm if fixture is not None else b"",
                    timeout_s=config.timeout_s,
                    connect_only=fixture is None,
                )
            )
        except (DependencyUnavailable, DependencyError) as exc:
            checks.extend(
                _runtime_failure_checks(
                    "stt",
                    config.model,
                    exc,
                    [
                        "stt.realtime.connection",
                        "stt.realtime.audio",
                        "stt.realtime.transcription",
                    ],
                    api_key=api_key,
                )
            )
            return checks

        if outcome.connected:
            checks.append(
                _check(
                    check_id="stt.realtime.connection",
                    service="stt",
                    status=ProbeStatus.PASS,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=(
                        (
                            "HANDSHAKE_ONLY: connected to the Sarvam realtime STT "
                            "WebSocket and authenticated; audio and transcription "
                            "were not run because no audio fixture is configured."
                        )
                        if fixture is None
                        else (
                            "Connected to the Sarvam realtime STT WebSocket and "
                            "authenticated."
                        )
                    )
                    + _retry_note(outcome),
                    duration_ms=outcome.connect_ms,
                )
            )
        elif outcome.error is not None:
            checks.append(
                _check(
                    check_id="stt.realtime.connection",
                    service="stt",
                    status=ProbeStatus.FAIL,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=outcome.error.message + _retry_note(outcome),
                    duration_ms=outcome.connect_ms,
                    error=outcome.error,
                )
            )
        else:
            checks.append(
                _check(
                    check_id="stt.realtime.connection",
                    service="stt",
                    status=ProbeStatus.FAIL,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message="The realtime STT service did not connect.",
                    duration_ms=outcome.connect_ms,
                )
            )

        if not outcome.connected:
            reason = "Skipped because the realtime connection did not succeed."
            if fixture is None:
                reason += (
                    " No STT audio fixture is configured, so audio and "
                    "transcription cannot be verified."
                )
            checks.extend(
                _transport_skips(
                    "stt",
                    config.model,
                    reason,
                    ["stt.realtime.audio", "stt.realtime.transcription"],
                )
            )
            return checks

        if fixture is None:
            checks.extend(
                _transport_skips(
                    "stt",
                    config.model,
                    (
                        "Skipped because no STT audio fixture is configured; "
                        "audio verification requires a local WAV fixture."
                    ),
                    ["stt.realtime.audio"],
                )
            )
            checks.extend(
                _transport_skips(
                    "stt",
                    config.model,
                    (
                        "Skipped because no STT audio fixture is configured; "
                        "transcription and WER verification require a local WAV "
                        "fixture."
                    ),
                    ["stt.realtime.transcription"],
                )
            )
            return checks

        audio_metrics = {
            "audio_bytes_read": outcome.audio_bytes_read,
            "audio_bytes_queued": outcome.audio_bytes_queued,
            "audio_bytes_expected": outcome.audio_bytes_expected,
            "audio_bytes_transmitted": outcome.audio_bytes_transmitted,
            "audio_bytes_pending": outcome.audio_bytes_pending,
            "audio_frames": outcome.audio_frames,
            "audio_input_frame_sizes": list(outcome.audio_input_frame_sizes),
            "audio_frame_sizes": list(outcome.audio_frame_sizes),
            "audio_transmission_chunks": outcome.audio_transmission_chunks,
            "first_audio_transmission_ms": outcome.first_audio_transmission_ms,
            "last_audio_transmission_ms": outcome.last_audio_transmission_ms,
            "audio_delivery_complete": outcome.audio_delivery_complete,
            "end_signal_sent": outcome.end_signal_sent,
            "end_signal_elapsed_ms": outcome.end_signal_elapsed_ms,
            "vad_events": list(outcome.vad_events),
        }
        if outcome.audio_sent:
            checks.append(
                _check(
                    check_id="stt.realtime.audio",
                    service="stt",
                    status=ProbeStatus.PASS,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=(
                        "The complete fixture audio stream was transmitted to "
                        f"the realtime service ({outcome.audio_bytes_transmitted} "
                        "bytes)."
                    ),
                    duration_ms=outcome.audio_ms,
                    metrics=audio_metrics,
                )
            )
        else:
            error = outcome.error
            checks.append(
                _check(
                    check_id="stt.realtime.audio",
                    service="stt",
                    status=ProbeStatus.FAIL,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=(
                        error.message if error else "Audio was not accepted by the service."
                    ),
                    duration_ms=outcome.audio_ms,
                    error=error,
                    metrics=audio_metrics,
                )
            )
            checks.extend(
                _transport_skips(
                    "stt",
                    config.model,
                    "Skipped because audio delivery failed.",
                    ["stt.realtime.transcription"],
                )
            )
            return checks

        metrics = _stt_metrics(config, outcome)
        if outcome.transcript_chars > 0:
            metrics["transcript"] = outcome.transcript
            prefix = (
                "Complete final transcript received "
                if outcome.completion_observed
                else "Final transcript received, but stream completion "
                "was not observed "
            )
            message = (
                prefix
                + f"({outcome.transcript_chars} characters): "
                f"{outcome.transcript!r}."
                + _retry_note(outcome)
            )
            if "wer" in metrics:
                message += (
                    " WER "
                    f"{float(metrics['wer']):.3f} against the configured "
                    "reference transcript."
                )
            if "normalized_wer" in metrics:
                message += (
                    " Normalized WER "
                    f"{float(metrics['normalized_wer']):.3f} using "
                    f"{metrics['normalization']}."
                )
            checks.append(
                _check(
                    check_id="stt.realtime.transcription",
                    service="stt",
                    status=(
                        ProbeStatus.PASS
                        if outcome.completion_observed
                        else ProbeStatus.WARN
                    ),
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=message,
                    duration_ms=outcome.total_ms,
                    remediation=(
                        None
                        if outcome.completion_observed
                        else "Increase `timeout_s` and inspect transcription_events."
                    ),
                    metrics=metrics,
                )
            )
        else:
            error = outcome.error
            checks.append(
                _check(
                    check_id="stt.realtime.transcription",
                    service="stt",
                    status=ProbeStatus.FAIL,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=(
                        error.message
                        if error
                        else "No final transcript was received."
                    )
                    + _retry_note(outcome),
                    duration_ms=outcome.total_ms,
                    error=error,
                    metrics=metrics,
                )
            )
        return checks


class TTSAdapter:
    def __init__(self, environment: ProbeEnvironment, runtime: ProbeRuntime) -> None:
        self.environment = environment
        self.runtime = runtime

    def run(self, config: TTSSection, api_key: str) -> list[ProbeCheck]:
        checks: list[ProbeCheck] = []
        assert config.test_text is not None

        try:
            prepared = self.environment.prepare_service(
                config.service, config.settings_values()
            )
        except DependencyUnavailable as exc:
            checks.append(_dependency_skip("tts", config.model, exc, api_key=api_key))
            checks.extend(
                _transport_skips(
                    "tts",
                    config.model,
                    "Skipped because the Pipecat dependency is unavailable.",
                    ["tts.realtime.connection", "tts.realtime.audio"],
                )
            )
            return checks
        except DependencyError as exc:
            checks.append(_dependency_fail("tts", config.model, exc, api_key=api_key))
            checks.extend(
                _transport_skips(
                    "tts",
                    config.model,
                    "Skipped because the Pipecat service configuration is invalid.",
                    ["tts.realtime.connection", "tts.realtime.audio"],
                )
            )
            return checks

        checks.append(_dependency_check("tts", config.model, prepared))

        try:
            outcome = _with_retry(
                lambda: self.runtime.run_tts(
                    prepared,
                    api_key=api_key,
                    text=config.test_text,
                    sample_rate=config.sample_rate,
                    timeout_s=config.timeout_s,
                )
            )
        except (DependencyUnavailable, DependencyError) as exc:
            checks.extend(
                _runtime_failure_checks(
                    "tts",
                    config.model,
                    exc,
                    ["tts.realtime.connection", "tts.realtime.audio"],
                    api_key=api_key,
                )
            )
            return checks

        if outcome.connected:
            checks.append(
                _check(
                    check_id="tts.realtime.connection",
                    service="tts",
                    status=ProbeStatus.PASS,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=(
                        "Connected to the Sarvam TTS WebSocket and sent the "
                        "declared configuration." + _retry_note(outcome)
                    ),
                    duration_ms=outcome.connect_ms,
                )
            )
        elif outcome.error is not None:
            checks.append(
                _check(
                    check_id="tts.realtime.connection",
                    service="tts",
                    status=ProbeStatus.FAIL,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=outcome.error.message + _retry_note(outcome),
                    duration_ms=outcome.connect_ms,
                    error=outcome.error,
                )
            )
        else:
            checks.append(
                _check(
                    check_id="tts.realtime.connection",
                    service="tts",
                    status=ProbeStatus.FAIL,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message="The TTS WebSocket service did not connect.",
                    duration_ms=outcome.connect_ms,
                )
            )

        if not outcome.connected:
            checks.extend(
                _transport_skips(
                    "tts",
                    config.model,
                    "Skipped because the WebSocket connection did not succeed.",
                    ["tts.realtime.audio"],
                )
            )
            return checks

        audio_metrics = {
            "audio_frames": outcome.audio_frames,
            "audio_bytes": outcome.audio_bytes,
            "audio_duration_ms": outcome.audio_duration_ms,
            "audio_sample_rate": outcome.audio_sample_rate,
            "audio_channels": outcome.audio_channels,
            "completion_event_received": outcome.completed,
        }
        if outcome.audio_wav_path:
            audio_metrics["audio_wav_path"] = outcome.audio_wav_path

        if outcome.audio_bytes > 0 and outcome.completed:
            checks.append(
                _check(
                    check_id="tts.realtime.audio",
                    service="tts",
                    status=ProbeStatus.PASS,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=(
                        "Synthesis produced non-empty audio "
                        f"({outcome.audio_bytes} bytes in "
                        f"{outcome.audio_frames} frames, "
                        f"{outcome.audio_duration_ms} ms) and completed."
                        + _retry_note(outcome)
                    ),
                    duration_ms=outcome.total_ms,
                    metrics=audio_metrics,
                )
            )
        elif outcome.audio_bytes > 0:
            checks.append(
                _check(
                    check_id="tts.realtime.audio",
                    service="tts",
                    status=ProbeStatus.WARN,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=(
                        "Synthesis produced non-empty audio "
                        f"({outcome.audio_bytes} bytes in "
                        f"{outcome.audio_frames} frames, "
                        f"{outcome.audio_duration_ms} ms), but the completion "
                        "event was not observed before the timeout "
                        "(completion_event_received=false)."
                        + _retry_note(outcome)
                    ),
                    duration_ms=outcome.total_ms,
                    remediation="Increase `timeout_s` if the service is slow to finish.",
                    metrics=audio_metrics,
                )
            )
        else:
            error = outcome.error
            checks.append(
                _check(
                    check_id="tts.realtime.audio",
                    service="tts",
                    status=ProbeStatus.FAIL,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=(
                        error.message if error else "No audio was produced."
                    )
                    + _retry_note(outcome),
                    duration_ms=outcome.total_ms,
                    error=error,
                    metrics=audio_metrics,
                )
            )
        return checks


class LLMAdapter:
    def __init__(self, environment: ProbeEnvironment, runtime: ProbeRuntime) -> None:
        self.environment = environment
        self.runtime = runtime

    def run(self, config: LLMSection, api_key: str) -> list[ProbeCheck]:
        checks: list[ProbeCheck] = []

        try:
            prepared = self.environment.prepare_service(
                config.service, config.settings_values()
            )
        except DependencyUnavailable as exc:
            checks.append(_dependency_skip("llm", config.model, exc, api_key=api_key))
            checks.extend(
                _transport_skips(
                    "llm",
                    config.model,
                    "Skipped because the Pipecat dependency is unavailable.",
                    ["llm.inference"],
                )
            )
            return checks
        except DependencyError as exc:
            checks.append(_dependency_fail("llm", config.model, exc, api_key=api_key))
            checks.extend(
                _transport_skips(
                    "llm",
                    config.model,
                    "Skipped because the Pipecat service configuration is invalid.",
                    ["llm.inference"],
                )
            )
            return checks

        checks.append(_dependency_check("llm", config.model, prepared))

        try:
            outcome = _with_retry(
                lambda: self.runtime.run_llm(
                    prepared,
                    api_key=api_key,
                    prompt=config.test_prompt,
                    max_tokens=config.max_tokens,
                    timeout_s=config.timeout_s,
                )
            )
        except (DependencyUnavailable, DependencyError) as exc:
            checks.extend(
                _runtime_failure_checks(
                    "llm",
                    config.model,
                    exc,
                    ["llm.inference"],
                    api_key=api_key,
                )
            )
            return checks

        if outcome.response_chars > 0:
            checks.append(
                _check(
                    check_id="llm.inference",
                    service="llm",
                    status=ProbeStatus.PASS,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=(
                        "The LLM returned a response "
                        f"({outcome.response_chars} characters): "
                        f"{outcome.response!r}."
                        + _retry_note(outcome)
                    ),
                    duration_ms=outcome.total_ms,
                    metrics={
                        "response": outcome.response,
                        "response_chars": outcome.response_chars,
                        "completion_received": True,
                    },
                )
            )
        else:
            error = outcome.error
            checks.append(
                _check(
                    check_id="llm.inference",
                    service="llm",
                    status=ProbeStatus.FAIL,
                    scope=ProbeScope.PIPECAT_TRANSPORT,
                    model=config.model,
                    message=(
                        error.message if error else "The LLM returned no response."
                    )
                    + _retry_note(outcome),
                    duration_ms=outcome.total_ms,
                    error=error,
                    metrics={"completion_received": False},
                )
            )
        return checks
