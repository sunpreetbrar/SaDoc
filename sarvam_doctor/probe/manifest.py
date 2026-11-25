"""Loading and validation of the probe manifest.

The manifest is a small, explicit description of the services a project uses.
Only declared and enabled services are ever probed.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..wer import ROMANIZED_HINDI_NORMALIZATION

MANIFEST_FILENAME = "sarvam-doctor.toml"

SUPPORTED_SERVICES: dict[str, str] = {
    "stt": "SarvamRealtimeSTTService",
    "tts": "SarvamTTSService",
    "llm": "SarvamLLMService",
}

STT_SAMPLE_RATES = frozenset({8000, 16000})
MAX_TTS_TEXT_CHARS = 2500
MAX_LLM_TOKENS = 512
DEFAULT_TIMEOUT_S = 30.0

CANARY_DEFAULT_BASELINE = ".sarvam-doctor/baseline.json"
CANARY_MAX_REPETITIONS = 3
CANARY_MAX_LATENCY_INCREASE_PCT = 1000.0
CANARY_MAX_MIN_LATENCY_MS = 600_000


class ManifestError(Exception):
    """Raised for a missing, unreadable, or invalid probe manifest."""


class ProbeUsageError(Exception):
    """Raised for an invalid CLI selection (for example ``--only``)."""


@dataclass(frozen=True)
class ProjectSection:
    framework: str
    name: str | None = None


@dataclass(frozen=True)
class STTSection:
    enabled: bool = False
    service: str = SUPPORTED_SERVICES["stt"]
    model: str | None = None
    sample_rate: int | None = None
    audio_fixture: Path | None = None
    audio_fixture_display: str | None = None
    language: str | None = None
    language_code: str | None = None
    timeout_s: float = DEFAULT_TIMEOUT_S
    # Optional, non-sensitive reference transcript for the canary WER metric.
    reference_transcript: str | None = None
    normalization: str | None = None

    def settings_values(self) -> dict[str, object]:
        values: dict[str, object] = {}
        if self.model is not None:
            values["model"] = self.model
        if self.language is not None:
            values["language"] = self.language
        elif self.language_code is not None:
            # Pipecat 1.13+ prefers ``language``; older releases expose
            # ``language_code``. The environment keeps whichever is supported.
            values["language"] = self.language_code
            values["language_code"] = self.language_code
        return values


@dataclass(frozen=True)
class TTSSection:
    enabled: bool = False
    service: str = SUPPORTED_SERVICES["tts"]
    model: str | None = None
    voice: str | None = None
    language_code: str | None = "en-IN"
    test_text: str | None = None
    sample_rate: int | None = None
    timeout_s: float = DEFAULT_TIMEOUT_S

    def settings_values(self) -> dict[str, object]:
        values: dict[str, object] = {}
        if self.model is not None:
            values["model"] = self.model
        if self.voice is not None:
            values["voice"] = self.voice
        if self.language_code is not None:
            values["language"] = self.language_code
        return values


@dataclass(frozen=True)
class LLMSection:
    enabled: bool = False
    service: str = SUPPORTED_SERVICES["llm"]
    model: str | None = None
    reasoning_effort: str | None = None
    test_prompt: str = "Reply with the word READY."
    max_tokens: int = 16
    timeout_s: float = DEFAULT_TIMEOUT_S

    def settings_values(self) -> dict[str, object]:
        values: dict[str, object] = {}
        if self.model is not None:
            values["model"] = self.model
        if self.reasoning_effort is not None:
            # Preserve the developer's value exactly; do not turn "none" into
            # Python None or otherwise "fix" the setting behind their back.
            values["reasoning_effort"] = self.reasoning_effort
        return values


@dataclass(frozen=True)
class CanarySection:
    baseline: str = CANARY_DEFAULT_BASELINE
    repetitions: int = 1
    max_latency_increase_pct: float = 30.0
    min_latency_baseline_ms: int = 500
    max_wer: float | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "baseline": self.baseline,
            "repetitions": self.repetitions,
            "max_latency_increase_pct": self.max_latency_increase_pct,
            "min_latency_baseline_ms": self.min_latency_baseline_ms,
            "max_wer": self.max_wer,
        }


@dataclass(frozen=True)
class ProbeManifest:
    path: Path
    base_dir: Path
    project: ProjectSection
    stt: STTSection = field(default_factory=STTSection)
    tts: TTSSection = field(default_factory=TTSSection)
    llm: LLMSection = field(default_factory=LLMSection)
    canary: CanarySection = field(default_factory=CanarySection)

    def enabled_services(self) -> list[str]:
        enabled: list[str] = []
        if self.stt.enabled:
            enabled.append("stt")
        if self.tts.enabled:
            enabled.append("tts")
        if self.llm.enabled:
            enabled.append("llm")
        return enabled

    def to_summary(self) -> dict[str, object]:
        """Return a sanitised summary suitable for logs and JSON output."""

        return {
            "project": {
                "name": self.project.name,
                "framework": self.project.framework,
            },
            "stt": {
                "enabled": self.stt.enabled,
                "service": self.stt.service,
                "model": self.stt.model,
                "sample_rate": self.stt.sample_rate,
                "audio_fixture": self.stt.audio_fixture_display,
                "language": self.stt.language or self.stt.language_code,
                "reference_transcript_provided": (
                    self.stt.reference_transcript is not None
                ),
                "reference_transcript_chars": len(
                    self.stt.reference_transcript or ""
                ),
                "normalization": self.stt.normalization,
            },
            "tts": {
                "enabled": self.tts.enabled,
                "service": self.tts.service,
                "model": self.tts.model,
                "voice": self.tts.voice,
                "language_code": self.tts.language_code,
                "test_text_chars": len(self.tts.test_text or ""),
            },
            "llm": {
                "enabled": self.llm.enabled,
                "service": self.llm.service,
                "model": self.llm.model,
                "reasoning_effort": self.llm.reasoning_effort,
                "test_prompt_chars": len(self.llm.test_prompt),
                "max_tokens": self.llm.max_tokens,
            },
        }


def _table(
    data: dict[str, object],
    key: str,
    allowed: frozenset[str],
    *,
    required: bool = False,
) -> dict[str, object]:
    if key not in data:
        if required:
            raise ManifestError(f"missing required `[{key}]` table")
        return {}
    value = data[key]
    if not isinstance(value, dict):
        raise ManifestError(f"`{key}` must be a table")
    unknown = set(value) - allowed
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ManifestError(f"unknown key(s) in `[{key}]`: {names}")
    return value


def _string(
    table: dict[str, object],
    key: str,
    *,
    default: str | None = None,
    required: bool = False,
) -> str | None:
    value = table.get(key, default)
    if value is None:
        if required:
            raise ManifestError(f"`{key}` is required")
        return None
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"`{key}` must be a non-empty string")
    return value


def _bool(table: dict[str, object], key: str, *, default: bool = False) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        raise ManifestError(f"`{key}` must be true or false")
    return value


def _int(
    table: dict[str, object],
    key: str,
    *,
    default: int | None = None,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int | None:
    value = table.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManifestError(f"`{key}` must be an integer")
    if minimum is not None and value < minimum:
        raise ManifestError(f"`{key}` must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ManifestError(f"`{key}` must be at most {maximum}")
    return value


def _number(
    table: dict[str, object],
    key: str,
    *,
    default: float | None = None,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float | None:
    value = table.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ManifestError(f"`{key}` must be a number")
    number = float(value)
    if minimum is not None and number < minimum:
        raise ManifestError(f"`{key}` must be at least {minimum:g}")
    if maximum is not None and number > maximum:
        raise ManifestError(f"`{key}` must be at most {maximum:g}")
    return number


def _timeout(table: dict[str, object]) -> float:
    value = table.get("timeout_s", DEFAULT_TIMEOUT_S)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ManifestError("`timeout_s` must be a number")
    timeout = float(value)
    if not 5.0 <= timeout <= 120.0:
        raise ManifestError("`timeout_s` must be between 5 and 120 seconds")
    return timeout


def _service(table: dict[str, object], kind: str) -> str:
    value = _string(table, "service", default=SUPPORTED_SERVICES[kind])
    assert value is not None
    expected = SUPPORTED_SERVICES[kind]
    if value != expected:
        raise ManifestError(
            f"`[{kind}].service` must be `{expected}` in this version; got `{value}`"
        )
    return value


def _resolve_fixture(
    table: dict[str, object], base_dir: Path
) -> tuple[Path | None, str | None]:
    display = _string(table, "audio_fixture")
    if display is None:
        return None, None
    candidate = Path(display).expanduser()
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    return candidate, display.replace("\\", "/")


def _load_stt(table: dict[str, object], base_dir: Path) -> STTSection:
    enabled = _bool(table, "enabled")
    service = _service(table, "stt")
    model = _string(table, "model", required=enabled)
    sample_rate = _int(table, "sample_rate")
    fixture, fixture_display = _resolve_fixture(table, base_dir)
    language = _string(table, "language")
    language_code = _string(table, "language_code")
    reference_transcript = _string(table, "reference_transcript")
    normalization = _string(table, "normalization")
    if normalization is not None and normalization != ROMANIZED_HINDI_NORMALIZATION:
        raise ManifestError(
            f"`normalization` must be `{ROMANIZED_HINDI_NORMALIZATION}`"
        )
    timeout = _timeout(table)

    if enabled:
        if sample_rate is None:
            raise ManifestError("`sample_rate` is required when STT is enabled")
        if sample_rate not in STT_SAMPLE_RATES:
            allowed = ", ".join(str(rate) for rate in sorted(STT_SAMPLE_RATES))
            raise ManifestError(f"`sample_rate` must be one of: {allowed}")
        if fixture is None:
            raise ManifestError("`audio_fixture` is required when STT is enabled")

    return STTSection(
        enabled=enabled,
        service=service,
        model=model,
        sample_rate=sample_rate,
        audio_fixture=fixture,
        audio_fixture_display=fixture_display,
        language=language,
        language_code=language_code,
        timeout_s=timeout,
        reference_transcript=reference_transcript,
        normalization=normalization,
    )


def _load_tts(table: dict[str, object]) -> TTSSection:
    enabled = _bool(table, "enabled")
    service = _service(table, "tts")
    model = _string(table, "model", required=enabled)
    voice = _string(table, "voice", required=enabled)
    language_code = _string(table, "language_code", default="en-IN")
    test_text = _string(table, "test_text", required=enabled)
    sample_rate = _int(table, "sample_rate", minimum=1)
    timeout = _timeout(table)

    if enabled and test_text is not None and len(test_text) > MAX_TTS_TEXT_CHARS:
        raise ManifestError(
            f"`test_text` must be at most {MAX_TTS_TEXT_CHARS} characters"
        )

    return TTSSection(
        enabled=enabled,
        service=service,
        model=model,
        voice=voice,
        language_code=language_code,
        test_text=test_text,
        sample_rate=sample_rate,
        timeout_s=timeout,
    )


def _load_llm(table: dict[str, object]) -> LLMSection:
    enabled = _bool(table, "enabled")
    service = _service(table, "llm")
    model = _string(table, "model", required=enabled)
    reasoning_effort = _string(table, "reasoning_effort")
    test_prompt = _string(
        table, "test_prompt", default="Reply with the word READY.", required=enabled
    )
    max_tokens = _int(
        table,
        "max_tokens",
        default=16,
        minimum=1,
        maximum=MAX_LLM_TOKENS,
    )
    timeout = _timeout(table)

    assert test_prompt is not None
    assert max_tokens is not None

    return LLMSection(
        enabled=enabled,
        service=service,
        model=model,
        reasoning_effort=reasoning_effort,
        test_prompt=test_prompt,
        max_tokens=max_tokens,
        timeout_s=timeout,
    )


def _load_canary(table: dict[str, object]) -> CanarySection:
    baseline = _string(table, "baseline", default=CANARY_DEFAULT_BASELINE)
    assert baseline is not None
    repetitions = _int(
        table,
        "repetitions",
        default=1,
        minimum=1,
        maximum=CANARY_MAX_REPETITIONS,
    )
    max_latency_increase_pct = _number(
        table,
        "max_latency_increase_pct",
        default=30.0,
        minimum=0.0,
        maximum=CANARY_MAX_LATENCY_INCREASE_PCT,
    )
    min_latency_baseline_ms = _int(
        table,
        "min_latency_baseline_ms",
        default=500,
        minimum=0,
        maximum=CANARY_MAX_MIN_LATENCY_MS,
    )
    max_wer = _number(table, "max_wer", minimum=0.0, maximum=1.0)

    assert repetitions is not None
    assert max_latency_increase_pct is not None
    assert min_latency_baseline_ms is not None

    return CanarySection(
        baseline=baseline,
        repetitions=repetitions,
        max_latency_increase_pct=max_latency_increase_pct,
        min_latency_baseline_ms=min_latency_baseline_ms,
        max_wer=max_wer,
    )


def load_probe_manifest(path: Path | None = None) -> ProbeManifest:
    """Load and validate ``sarvam-doctor.toml`` for probing.

    With no explicit ``path``, ``sarvam-doctor.toml`` in the current directory
    is required. Unlike ``lint`` configuration, a probe manifest is mandatory.
    """

    if path is None:
        path = Path.cwd() / MANIFEST_FILENAME
    else:
        path = path.expanduser()

    if not path.is_file():
        raise ManifestError(f"probe manifest not found: {path}")

    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ManifestError(f"cannot read probe manifest {path}: {exc}") from exc

    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ManifestError(f"invalid TOML in {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ManifestError(f"invalid probe manifest in {path}")

    allowed_root = frozenset(
        {"project", "stt", "tts", "llm", "scan", "canary"}
    )
    unknown_root = set(data) - allowed_root
    if unknown_root:
        names = ", ".join(sorted(unknown_root))
        raise ManifestError(f"unknown top-level key(s): {names}")

    project_table = _table(
        data,
        "project",
        frozenset({"name", "framework", "pipecat_version"}),
        required=True,
    )
    framework = _string(project_table, "framework", required=True)
    assert framework is not None
    if framework != "pipecat":
        raise ManifestError(
            f"`project.framework` must be `pipecat` in this version; got `{framework}`"
        )
    project = ProjectSection(
        framework=framework,
        name=_string(project_table, "name"),
    )

    if not any(key in data for key in ("stt", "tts", "llm")):
        raise ManifestError(
            "manifest must declare at least one of `[stt]`, `[tts]`, or `[llm]`"
        )

    stt_table = _table(
        data,
        "stt",
        frozenset(
            {
                "enabled",
                "service",
                "model",
                "sample_rate",
                "audio_fixture",
                "language",
                "language_code",
                "timeout_s",
                "reference_transcript",
                "normalization",
            }
        ),
    )
    tts_table = _table(
        data,
        "tts",
        frozenset(
            {
                "enabled",
                "service",
                "model",
                "voice",
                "language_code",
                "test_text",
                "sample_rate",
                "timeout_s",
            }
        ),
    )
    llm_table = _table(
        data,
        "llm",
        frozenset(
            {
                "enabled",
                "service",
                "model",
                "reasoning_effort",
                "test_prompt",
                "max_tokens",
                "timeout_s",
            }
        ),
    )

    canary_table = _table(
        data,
        "canary",
        frozenset(
            {
                "baseline",
                "repetitions",
                "max_latency_increase_pct",
                "min_latency_baseline_ms",
                "max_wer",
            }
        ),
    )

    return ProbeManifest(
        path=path,
        base_dir=path.parent,
        project=project,
        stt=_load_stt(stt_table, path.parent),
        tts=_load_tts(tts_table),
        llm=_load_llm(llm_table),
        canary=_load_canary(canary_table),
    )
