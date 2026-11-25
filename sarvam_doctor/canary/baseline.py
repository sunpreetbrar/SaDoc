"""Versioned, sanitised baseline storage for ``canary``.

A baseline is a JSON snapshot of the current probe results plus the identity
of the configuration that produced them. It deliberately contains no API key,
auth header, raw audio, or transcript.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import __version__
from ..introspection import version_tuple
from ..probe.errors import redact_secrets
from ..probe.manifest import ProbeManifest
from ..probe.models import ProbeCheck, ProbeReport
from ..rules.base import VERIFIED_AGAINST

BASELINE_SCHEMA_VERSION = 1
SUPPORTED_STATUSES = frozenset({"PASS", "FAIL", "WARN", "SKIP"})


class BaselineError(Exception):
    """Raised for an unreadable, invalid, or unsupported baseline."""


class BaselineMissingError(BaselineError):
    """Raised when no baseline file exists yet."""


@dataclass(frozen=True)
class Baseline:
    path: Path
    data: dict[str, Any]

    @property
    def schema_version(self) -> int:
        return int(self.data["schema_version"])

    @property
    def created_at(self) -> str:
        return str(self.data.get("created_at") or "")

    @property
    def tool_version(self) -> str:
        return str(self.data.get("tool_version") or "")

    @property
    def checks(self) -> list[dict[str, Any]]:
        return list(self.data.get("checks") or [])

    @property
    def config_identity(self) -> dict[str, Any]:
        return dict(self.data.get("config_identity") or {})

    @property
    def environment(self) -> dict[str, Any]:
        return dict(self.data.get("environment") or {})

    @property
    def fixtures(self) -> dict[str, Any]:
        return dict(self.data.get("fixtures") or {})

    @property
    def behaviour(self) -> dict[str, Any]:
        return dict(self.data.get("behaviour") or {})

    @property
    def canary(self) -> dict[str, Any]:
        return dict(self.data.get("canary") or {})


def utc_timestamp() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str | None:
    try:
        return _sha256_bytes(path.read_bytes())
    except OSError:
        return None


def sha256_text(text: str | None) -> str | None:
    if text is None:
        return None
    return _sha256_bytes(text.encode("utf-8"))


def _distribution_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None
    except Exception:  # pragma: no cover - defensive
        return None


def environment_versions(
    pipecat_version: str | None,
    pipecat_installed: bool,
) -> dict[str, object]:
    """Return the dependency identity used for comparability checks."""

    parsed = version_tuple(pipecat_version)
    return {
        "python": platform.python_version(),
        "pipecat_ai": pipecat_version,
        "pipecat_installed": bool(pipecat_installed),
        "pipecat_major": parsed[0] if parsed else None,
        "click": _distribution_version("click"),
    }


def build_fixture_hashes(manifest: ProbeManifest) -> dict[str, object]:
    """Return hashes of every repository-owned probe input.

    No fixture contents, audio, or transcript text is stored.
    """

    stt_path = manifest.stt.audio_fixture
    stt_hash = _sha256_file(stt_path) if stt_path is not None else None
    reference = manifest.stt.reference_transcript

    return {
        "stt_audio": {
            "path": manifest.stt.audio_fixture_display,
            "sha256": stt_hash,
            "exists": stt_hash is not None,
        },
        "stt_reference_transcript": {
            "provided": reference is not None,
            "sha256": sha256_text(reference),
            "chars": len(reference or ""),
        },
        "tts_test_text": {
            "sha256": sha256_text(manifest.tts.test_text),
            "chars": len(manifest.tts.test_text or ""),
        },
        "llm_test_prompt": {
            "sha256": sha256_text(manifest.llm.test_prompt),
            "chars": len(manifest.llm.test_prompt or ""),
        },
    }


def build_config_identity(
    manifest: ProbeManifest,
    fixtures: dict[str, object] | None = None,
) -> dict[str, object]:
    """Return the sanitised configuration values that must match a baseline."""

    fixtures = fixtures or build_fixture_hashes(manifest)
    stt_fixture = fixtures.get("stt_audio", {})
    reference = fixtures.get("stt_reference_transcript", {})
    tts_text = fixtures.get("tts_test_text", {})
    llm_prompt = fixtures.get("llm_test_prompt", {})

    identity: dict[str, object] = {"services": manifest.enabled_services()}

    if manifest.stt.enabled:
        identity["stt"] = {
            "service": manifest.stt.service,
            "model": manifest.stt.model,
            "sample_rate": manifest.stt.sample_rate,
            "language": manifest.stt.language or manifest.stt.language_code,
            "audio_fixture": manifest.stt.audio_fixture_display,
            "audio_fixture_sha256": stt_fixture.get("sha256"),
            "reference_transcript_sha256": reference.get("sha256"),
            "normalization": manifest.stt.normalization,
        }
    if manifest.tts.enabled:
        identity["tts"] = {
            "service": manifest.tts.service,
            "model": manifest.tts.model,
            "voice": manifest.tts.voice,
            "language_code": manifest.tts.language_code,
            "test_text_sha256": tts_text.get("sha256"),
        }
    if manifest.llm.enabled:
        identity["llm"] = {
            "service": manifest.llm.service,
            "model": manifest.llm.model,
            "reasoning_effort": manifest.llm.reasoning_effort,
            "test_prompt_sha256": llm_prompt.get("sha256"),
            "max_tokens": manifest.llm.max_tokens,
        }
    return identity


def check_record(check: ProbeCheck, api_key: str | None = None) -> dict[str, object]:
    data = check.to_dict()
    data["message"] = redact_secrets(str(data.get("message") or ""), api_key)
    remediation = data.get("remediation")
    if remediation:
        data["remediation"] = redact_secrets(str(remediation), api_key)
    return data


def build_behaviour_baseline(
    manifest: ProbeManifest,
    report: ProbeReport,
) -> dict[str, object]:
    """Return the safe behaviour summary for a baseline."""

    reference = manifest.stt.reference_transcript
    transcription = next(
        (
            check
            for check in report.checks
            if check.check_id == "stt.realtime.transcription"
        ),
        None,
    )
    wer = transcription.metrics.get("wer") if transcription else None
    normalized_wer = (
        transcription.metrics.get("normalized_wer") if transcription else None
    )
    return {
        "reference_transcript": {
            "provided": reference is not None,
            "sha256": sha256_text(reference),
            "chars": len(reference or ""),
        },
        "wer": wer,
        "wer_substitutions": (
            transcription.metrics.get("wer_substitutions")
            if transcription
            else None
        ),
        "wer_insertions": (
            transcription.metrics.get("wer_insertions") if transcription else None
        ),
        "wer_deletions": (
            transcription.metrics.get("wer_deletions")
            if transcription
            else None
        ),
        "normalized_wer": normalized_wer,
        "normalized_wer_substitutions": (
            transcription.metrics.get("normalized_wer_substitutions")
            if transcription
            else None
        ),
        "normalized_wer_insertions": (
            transcription.metrics.get("normalized_wer_insertions")
            if transcription
            else None
        ),
        "normalized_wer_deletions": (
            transcription.metrics.get("normalized_wer_deletions")
            if transcription
            else None
        ),
    }


def build_baseline(
    manifest: ProbeManifest,
    report: ProbeReport,
    *,
    repetitions: int,
    api_key: str | None = None,
) -> dict[str, object]:
    """Build a versioned, sanitised baseline payload."""

    fixtures = build_fixture_hashes(manifest)
    return {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "tool": "sarvam-doctor",
        "tool_version": __version__,
        "created_at": utc_timestamp(),
        "command": "canary",
        "environment": environment_versions(
            report.pipecat_version, report.pipecat_installed
        ),
        "config": manifest.to_summary(),
        "config_identity": build_config_identity(manifest, fixtures),
        "fixtures": fixtures,
        "canary": manifest.canary.to_dict(),
        "behaviour": build_behaviour_baseline(manifest, report),
        "rule_set_verified_against": VERIFIED_AGAINST,
        "repetitions": repetitions,
        "checks": [check_record(check, api_key) for check in report.checks],
    }


def save_baseline(path: Path, data: dict[str, object]) -> None:
    """Atomically write a baseline, creating parent directories if needed."""

    path = path.expanduser()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        rendered = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    except (OSError, TypeError, ValueError) as exc:
        raise BaselineError(f"cannot prepare baseline {path}: {exc}") from exc

    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(rendered, encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise BaselineError(f"cannot write baseline {path}: {exc}") from exc


def _validate_check(check: object, index: int) -> dict[str, Any]:
    if not isinstance(check, dict):
        raise BaselineError(f"baseline check #{index + 1} is not an object")
    check_id = check.get("check_id")
    if not isinstance(check_id, str) or not check_id.strip():
        raise BaselineError(f"baseline check #{index + 1} has no check_id")
    status = check.get("status")
    if status not in SUPPORTED_STATUSES:
        raise BaselineError(
            f"baseline check `{check_id}` has unsupported status {status!r}"
        )
    return dict(check)


def load_baseline(path: Path) -> Baseline:
    """Load and validate a version-1 baseline."""

    path = path.expanduser()
    if not path.is_file():
        raise BaselineMissingError(f"baseline not found: {path}")

    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BaselineError(f"cannot read baseline {path}: {exc}") from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BaselineError(f"invalid baseline JSON in {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise BaselineError(f"baseline in {path} must be a JSON object")

    schema = data.get("schema_version")
    if isinstance(schema, bool) or not isinstance(schema, int):
        raise BaselineError(
            f"baseline in {path} has no valid schema_version; re-record it"
        )
    if schema != BASELINE_SCHEMA_VERSION:
        raise BaselineError(
            f"baseline schema_version {schema} is not supported by "
            f"sarvam-doctor {__version__} (supported: "
            f"{BASELINE_SCHEMA_VERSION}); upgrade the tool or re-record the "
            "baseline"
        )

    for key in ("created_at", "tool_version", "environment", "config_identity"):
        if key not in data:
            raise BaselineError(f"baseline in {path} is missing `{key}`")

    if not isinstance(data.get("created_at"), str):
        raise BaselineError("baseline `created_at` must be a string")
    if not isinstance(data.get("tool_version"), str):
        raise BaselineError("baseline `tool_version` must be a string")
    if not isinstance(data.get("environment"), dict):
        raise BaselineError("baseline `environment` must be an object")
    if (
        not isinstance(data.get("config_identity"), dict)
        or not data["config_identity"]
    ):
        raise BaselineError("baseline `config_identity` must be a non-empty object")
    if not isinstance(data.get("checks"), list):
        raise BaselineError("baseline `checks` must be a list")

    data["checks"] = [
        _validate_check(check, index)
        for index, check in enumerate(data["checks"])
    ]
    for check in data["checks"]:
        check["message"] = redact_secrets(str(check.get("message") or ""))
        if check.get("remediation"):
            check["remediation"] = redact_secrets(str(check["remediation"]))

    return Baseline(path=path, data=data)
