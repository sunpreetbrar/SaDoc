"""Comparison rules for ``canary``.

Contract drift is the reliable signal: a check that passed in the baseline and
now fails is a regression. Performance and behaviour thresholds are applied
only when the baseline and current configuration are comparable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .. import __version__
from ..introspection import version_tuple
from ..probe.errors import redact_secrets
from ..probe.manifest import CanarySection, ProbeManifest
from ..probe.models import ProbeReport
from .baseline import (
    Baseline,
    build_config_identity,
    build_fixture_hashes,
    check_record,
    environment_versions,
    sha256_text,
    utc_timestamp,
)

TRANSIENT_KINDS = frozenset(
    {
        "server_error",
        "timeout",
        "connection",
        "connection_closed",
        "account_rate_limit",
        "model_rate_limit",
        "insufficient_quota",
        "seat_budget",
    }
)
TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})
IMPROVEMENT_CLASSIFICATIONS = frozenset(
    {"IMPROVEMENT", "BEHAVIOUR_IMPROVEMENT"}
)


@dataclass
class Snapshot:
    """A baseline or current canary snapshot."""

    environment: dict[str, Any]
    config_identity: dict[str, Any]
    fixtures: dict[str, Any]
    checks: list[dict[str, Any]]
    behaviour: dict[str, Any]
    config: dict[str, Any] = field(default_factory=dict)
    timestamp: str = ""
    tool_version: str = __version__
    pipecat_version: str | None = None
    pipecat_installed: bool = False


@dataclass
class CanaryResult:
    baseline_status: str
    current_status: str
    baseline_path: str
    baseline_created_at: str | None = None
    baseline_tool_version: str | None = None
    baseline_pipecat_version: str | None = None
    baseline_config_identity: dict[str, Any] = field(default_factory=dict)
    current_pipecat_version: str | None = None
    config: dict[str, Any] = field(default_factory=dict)
    config_identity: dict[str, Any] = field(default_factory=dict)
    environment: dict[str, Any] = field(default_factory=dict)
    canary: dict[str, Any] = field(default_factory=dict)
    incomparable_reasons: list[str] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    regressions: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    improvements: list[dict[str, Any]] = field(default_factory=list)
    behaviour: dict[str, Any] = field(default_factory=dict)
    summary: dict[str, int] = field(default_factory=dict)
    message: str = ""
    recorded: bool = False
    timestamp: str = ""
    tool_version: str = __version__

    def has_regressions(self) -> bool:
        return bool(self.regressions)

    def to_dict(self) -> dict[str, object]:
        return {
            "tool": "sarvam-doctor",
            "version": self.tool_version,
            "command": "canary",
            "timestamp": self.timestamp,
            "baseline_status": self.baseline_status,
            "current_status": self.current_status,
            "baseline": {
                "path": self.baseline_path,
                "created_at": self.baseline_created_at,
                "tool_version": self.baseline_tool_version,
                "pipecat_version": self.baseline_pipecat_version,
                "config_identity": self.baseline_config_identity,
            },
            "current_pipecat_version": self.current_pipecat_version,
            "config": self.config,
            "config_identity": self.config_identity,
            "environment": self.environment,
            "canary": self.canary,
            "incomparable_reasons": self.incomparable_reasons,
            "checks": self.checks,
            "regressions": self.regressions,
            "warnings": self.warnings,
            "improvements": self.improvements,
            "behaviour": self.behaviour,
            "summary": self.summary,
            "message": self.message,
            "recorded": self.recorded,
        }


def _display(value: object) -> str:
    if isinstance(value, str):
        return value if len(value) <= 24 else value[:12] + "..."
    if isinstance(value, (dict, list)):
        text = json.dumps(value, sort_keys=True, ensure_ascii=False)
        return text if len(text) <= 80 else text[:77] + "..."
    return repr(value)


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _major(environment: dict[str, Any]) -> int | None:
    major = environment.get("pipecat_major")
    if isinstance(major, int) and not isinstance(major, bool):
        return major
    version = environment.get("pipecat_ai")
    parsed = version_tuple(version if isinstance(version, str) else None)
    return parsed[0] if parsed else None


def _diff_config(
    expected: object,
    actual: object,
    prefix: str = "config_identity",
) -> list[str]:
    if expected == actual:
        return []
    if isinstance(expected, dict) and isinstance(actual, dict):
        reasons: list[str] = []
        for key in sorted(set(expected) | set(actual)):
            if key.endswith("_sha256"):
                # Fixture hashes are reported explicitly with their fixture.
                continue
            path = f"{prefix}.{key}"
            if key not in expected:
                reasons.append(f"`{path}` is new in the current configuration")
            elif key not in actual:
                reasons.append(f"`{path}` was removed from the current configuration")
            else:
                reasons.extend(_diff_config(expected[key], actual[key], path))
        return reasons
    return [
        f"`{prefix}` changed from {_display(expected)} to {_display(actual)}"
    ]


def incomparable_reasons(baseline: Snapshot, current: Snapshot) -> list[str]:
    """Return reasons why the baseline cannot be compared to the current run."""

    reasons: list[str] = []
    baseline_major = _major(baseline.environment)
    current_major = _major(current.environment)
    if baseline_major != current_major:
        reasons.append(
            "Pipecat major version changed from "
            f"{baseline_major!r} to {current_major!r}; re-record the baseline "
            "after upgrading"
        )

    reasons.extend(_diff_config(baseline.config_identity, current.config_identity))

    services = set(current.config_identity.get("services") or [])
    fixture_keys: list[str] = []
    if "stt" in services:
        fixture_keys.extend(["stt_audio", "stt_reference_transcript"])
    if "tts" in services:
        fixture_keys.append("tts_test_text")
    if "llm" in services:
        fixture_keys.append("llm_test_prompt")

    for key in fixture_keys:
        before = baseline.fixtures.get(key)
        after = current.fixtures.get(key)
        if before != after:
            reasons.append(
                f"fixture `{key}` changed from {_display(before)} to "
                f"{_display(after)}"
            )
    return _dedupe(reasons)


def _error_summary(check: dict[str, Any] | None) -> dict[str, Any] | None:
    if not check:
        return None
    return {
        "http_status": check.get("http_status"),
        "provider_error_code": check.get("provider_error_code"),
        "error_kind": check.get("error_kind"),
    }


def _error_signature(check: dict[str, Any]) -> tuple[object, object, object]:
    return (
        check.get("http_status"),
        check.get("provider_error_code"),
        check.get("error_kind"),
    )


def _is_transient(check: dict[str, Any] | None) -> bool:
    if not check:
        return False
    if check.get("error_kind") in TRANSIENT_KINDS:
        return True
    status = check.get("http_status")
    return isinstance(status, int) and status in TRANSIENT_STATUSES


def _latency(
    baseline: dict[str, Any] | None,
    current: dict[str, Any] | None,
    canary: CanarySection,
) -> dict[str, Any]:
    baseline_ms = baseline.get("duration_ms") if baseline else None
    current_ms = current.get("duration_ms") if current else None
    result: dict[str, Any] = {
        "baseline_ms": baseline_ms,
        "current_ms": current_ms,
        "change_pct": None,
        "threshold_pct": canary.max_latency_increase_pct,
        "floor_ms": canary.min_latency_baseline_ms,
        "exceeded": False,
        "reason": "",
    }
    if not isinstance(baseline_ms, int) or not isinstance(current_ms, int):
        result["reason"] = "no comparable latency"
        return result
    if baseline_ms < canary.min_latency_baseline_ms:
        result["reason"] = "baseline below min_latency_baseline_ms"
        return result
    if baseline_ms <= 0:
        result["reason"] = "baseline latency is zero"
        return result

    change_pct = ((current_ms - baseline_ms) / baseline_ms) * 100.0
    result["change_pct"] = round(change_pct, 1)
    if change_pct > canary.max_latency_increase_pct:
        result["exceeded"] = True
        result["reason"] = (
            f"latency increased {change_pct:.1f}% "
            f"(threshold {canary.max_latency_increase_pct:g}%)"
        )
    else:
        result["reason"] = "within latency threshold"
    return result


def _classify(
    baseline: dict[str, Any] | None,
    current: dict[str, Any] | None,
    latency: dict[str, Any],
) -> tuple[str, str | None, str, str | None]:
    baseline_status = baseline.get("status") if baseline else None
    current_status = current.get("status") if current else None

    if baseline is None:
        return (
            "NEW_CHECK",
            "INFO",
            "Check has no baseline entry; it was not compared.",
            None,
        )
    if current is None:
        return (
            "CHECK_MISSING",
            "WARNING",
            "The current probe did not produce this baseline check.",
            "Re-run the probe or inspect whether the installed Pipecat version changed.",
        )

    if baseline_status == current_status:
        if baseline_status in {"FAIL", "WARN"} and _error_signature(
            baseline
        ) != _error_signature(current):
            if _is_transient(current):
                return (
                    "INFRA_UNAVAILABLE",
                    "WARNING",
                    "Provider/account availability changed; this is not treated "
                    "as model drift.",
                    current.get("remediation"),
                )
            return (
                "CONTRACT_CHANGE",
                "WARNING",
                "The provider error classification changed since the baseline.",
                current.get("remediation"),
            )
        if latency["exceeded"]:
            return (
                "PERFORMANCE_WARNING",
                "WARNING",
                f"Latency threshold exceeded: {latency['reason']}.",
                "Investigate service, network, or model latency. Re-record only "
                "after confirming the change is acceptable.",
            )
        return (
            "UNCHANGED",
            None,
            str(current.get("message") or ""),
            current.get("remediation"),
        )

    if baseline_status == "PASS" and current_status == "FAIL":
        if _is_transient(current):
            return (
                "INFRA_UNAVAILABLE",
                "WARNING",
                "A previously passing check failed with a provider, network, or "
                "account error; this is not treated as model drift.",
                current.get("remediation"),
            )
        return (
            "CONTRACT_REGRESSION",
            "ERROR",
            "A previously passing check now fails.",
            current.get("remediation")
            or "Inspect the failure; the baseline configuration worked before.",
        )

    if baseline_status == "PASS" and current_status in {"WARN", "SKIP"}:
        return (
            "STATUS_CHANGE",
            "WARNING",
            f"Previously passing check is now {current_status}.",
            current.get("remediation"),
        )

    if baseline_status == "FAIL" and current_status == "PASS":
        return ("IMPROVEMENT", "INFO", "Previously failing check now passes.", None)

    if baseline_status == "FAIL" and current_status in {"WARN", "SKIP"}:
        return (
            "STATUS_CHANGE",
            "INFO",
            f"Previously failing check is now {current_status}.",
            current.get("remediation"),
        )

    if baseline_status == "WARN" and current_status == "FAIL":
        if _is_transient(current):
            return (
                "INFRA_UNAVAILABLE",
                "WARNING",
                "A warning check failed with a provider, network, or account "
                "error; this is not treated as model drift.",
                current.get("remediation"),
            )
        return (
            "STATUS_REGRESSION",
            "WARNING",
            "A warning check now fails.",
            current.get("remediation"),
        )

    if baseline_status == "WARN" and current_status == "PASS":
        return ("IMPROVEMENT", "INFO", "Warning check now passes.", None)

    if baseline_status == "SKIP" and current_status == "PASS":
        return ("IMPROVEMENT", "INFO", "Previously skipped check now passes.", None)

    if baseline_status == "SKIP" and current_status == "FAIL":
        if _is_transient(current):
            return (
                "INFRA_UNAVAILABLE",
                "WARNING",
                "A skipped check failed with a provider, network, or account "
                "error; this is not treated as model drift.",
                current.get("remediation"),
            )
        return (
            "STATUS_CHANGE",
            "WARNING",
            "A previously skipped check now fails.",
            current.get("remediation"),
        )

    return (
        "STATUS_CHANGE",
        "INFO",
        f"Status changed from {baseline_status} to {current_status}.",
        current.get("remediation"),
    )


def _delta(
    check_id: str,
    service: str,
    baseline: dict[str, Any] | None,
    current: dict[str, Any] | None,
    classification: str,
    severity: str | None,
    message: str,
    remediation: str | None,
    latency: dict[str, Any],
    *,
    api_key: str | None = None,
) -> dict[str, Any]:
    metrics = dict((current or baseline or {}).get("metrics") or {})
    return {
        "check_id": check_id,
        "service": service,
        "baseline_status": baseline.get("status") if baseline else None,
        "current_status": current.get("status") if current else None,
        "classification": classification,
        "severity": severity,
        "baseline_duration_ms": latency.get("baseline_ms"),
        "current_duration_ms": latency.get("current_ms"),
        "latency_change_pct": latency.get("change_pct"),
        "latency": latency,
        "baseline_error": _error_summary(baseline),
        "current_error": _error_summary(current),
        "message": redact_secrets(str(message or ""), api_key),
        "remediation": (
            redact_secrets(str(remediation), api_key) if remediation else None
        ),
        "metrics": metrics,
    }


def _as_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _compare_behaviour(
    baseline: Snapshot,
    current: Snapshot,
    canary: CanarySection,
    *,
    api_key: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    reference = current.behaviour.get("reference_transcript") or {}
    provided = bool(reference.get("provided"))
    baseline_wer = _as_number(baseline.behaviour.get("wer"))
    current_wer = _as_number(current.behaviour.get("wer"))
    baseline_normalized_wer = _as_number(
        baseline.behaviour.get("normalized_wer")
    )
    current_normalized_wer = _as_number(
        current.behaviour.get("normalized_wer")
    )

    summary: dict[str, Any] = {
        "reference_transcript_provided": provided,
        "baseline_wer": baseline_wer,
        "current_wer": current_wer,
        "max_wer": canary.max_wer,
        "baseline_normalized_wer": baseline_normalized_wer,
        "current_normalized_wer": current_normalized_wer,
    }

    if not provided:
        summary.update({"status": "SKIP", "reason": "no reference transcript"})
        return summary, None
    if canary.max_wer is None:
        summary.update({"status": "SKIP", "reason": "max_wer not configured"})
        return summary, None
    if current_wer is None:
        summary.update(
            {"status": "SKIP", "reason": "no transcript produced by the probe"}
        )
        return summary, None

    if current_wer > canary.max_wer:
        if baseline_wer is not None and baseline_wer > canary.max_wer:
            classification = "BEHAVIOUR_WARNING"
            severity = "WARNING"
            message = (
                f"WER {current_wer:.3f} still exceeds max_wer "
                f"{canary.max_wer:.3f}; the baseline also exceeded it."
            )
            remediation = (
                "Investigate the fixture or model before trusting a new baseline."
            )
        else:
            classification = "BEHAVIOUR_REGRESSION"
            severity = "ERROR"
            message = (
                f"WER {current_wer:.3f} exceeds max_wer "
                f"{canary.max_wer:.3f}."
            )
            remediation = (
                "Check the fixture, reference transcript, and model. Re-record "
                "only after confirming the change is acceptable."
            )
        status = "FAIL"
    elif baseline_wer is not None and baseline_wer > canary.max_wer:
        classification = "BEHAVIOUR_IMPROVEMENT"
        severity = "INFO"
        message = (
            f"WER improved from {baseline_wer:.3f} to {current_wer:.3f} "
            f"(max_wer {canary.max_wer:.3f})."
        )
        remediation = None
        status = "PASS"
    else:
        classification = "UNCHANGED"
        severity = None
        message = (
            f"WER {current_wer:.3f} is within max_wer "
            f"{canary.max_wer:.3f}."
        )
        remediation = None
        status = "PASS"

    baseline_status = (
        None
        if baseline_wer is None
        else ("PASS" if baseline_wer <= canary.max_wer else "FAIL")
    )
    delta = {
        "check_id": "stt.behaviour.wer",
        "service": "stt",
        "baseline_status": baseline_status,
        "current_status": status,
        "classification": classification,
        "severity": severity,
        "baseline_duration_ms": None,
        "current_duration_ms": None,
        "latency_change_pct": None,
        "latency": {
            "baseline_ms": None,
            "current_ms": None,
            "change_pct": None,
            "threshold_pct": canary.max_latency_increase_pct,
            "floor_ms": canary.min_latency_baseline_ms,
            "exceeded": False,
            "reason": "not a latency check",
        },
        "baseline_error": None,
        "current_error": None,
        "message": redact_secrets(message, api_key),
        "remediation": (
            redact_secrets(remediation, api_key) if remediation else None
        ),
        "metrics": {
            "baseline_wer": baseline_wer,
            "current_wer": current_wer,
            "max_wer": canary.max_wer,
        },
    }
    summary.update(
        {
            "status": status,
            "reason": message,
            "classification": classification,
            "severity": severity,
        }
    )
    return summary, delta


def _overall_status(checks: list[dict[str, Any]]) -> str:
    statuses = [check.get("status") for check in checks]
    if "FAIL" in statuses:
        return "FAIL"
    if "WARN" in statuses:
        return "WARN"
    if statuses and all(status == "SKIP" for status in statuses):
        return "SKIP"
    return "PASS"


def snapshot_from_baseline(baseline: Baseline) -> Snapshot:
    environment = baseline.environment
    version = environment.get("pipecat_ai")
    return Snapshot(
        environment=environment,
        config_identity=baseline.config_identity,
        fixtures=baseline.fixtures,
        checks=baseline.checks,
        behaviour=baseline.behaviour,
        config=dict(baseline.data.get("config") or {}),
        timestamp=baseline.created_at,
        tool_version=baseline.tool_version,
        pipecat_version=version if isinstance(version, str) else None,
        pipecat_installed=bool(environment.get("pipecat_installed", False)),
    )


def snapshot_from_report(
    manifest: ProbeManifest,
    report: ProbeReport,
    *,
    api_key: str | None = None,
) -> Snapshot:
    fixtures = build_fixture_hashes(manifest)
    return Snapshot(
        environment=environment_versions(
            report.pipecat_version, report.pipecat_installed
        ),
        config_identity=build_config_identity(manifest, fixtures),
        fixtures=fixtures,
        checks=[check_record(check, api_key) for check in report.checks],
        behaviour=_behaviour_from_report(manifest, report),
        config=manifest.to_summary(),
        timestamp=report.timestamp,
        tool_version=report.tool_version,
        pipecat_version=report.pipecat_version,
        pipecat_installed=report.pipecat_installed,
    )


def _behaviour_from_report(
    manifest: ProbeManifest, report: ProbeReport
) -> dict[str, Any]:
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
        "normalized_wer": normalized_wer,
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


def preflight_snapshot(manifest: ProbeManifest, environment: Any) -> Snapshot:
    fixtures = build_fixture_hashes(manifest)
    reference = manifest.stt.reference_transcript
    return Snapshot(
        environment=environment_versions(environment.version, environment.installed),
        config_identity=build_config_identity(manifest, fixtures),
        fixtures=fixtures,
        checks=[],
        behaviour={
            "reference_transcript": {
                "provided": reference is not None,
                "sha256": sha256_text(reference),
                "chars": len(reference or ""),
            },
            "wer": None,
            "normalized_wer": None,
        },
        config=manifest.to_summary(),
        timestamp=utc_timestamp(),
        tool_version=__version__,
        pipecat_version=environment.version,
        pipecat_installed=environment.installed,
    )


def missing_baseline_result(
    baseline_path: str,
    current: Snapshot,
    canary: CanarySection,
) -> CanaryResult:
    return CanaryResult(
        baseline_status="MISSING",
        current_status="NOT_RUN",
        baseline_path=baseline_path,
        current_pipecat_version=current.pipecat_version,
        config=current.config,
        config_identity=current.config_identity,
        environment=current.environment,
        canary=canary.to_dict(),
        behaviour=current.behaviour,
        summary={
            "checks": 0,
            "regressions": 0,
            "warnings": 0,
            "improvements": 0,
            "unchanged": 0,
            "infra_unavailable": 0,
        },
        message=(
            f"Baseline not found at {baseline_path}. Run "
            "`sarvam-doctor canary --record-baseline` once to create it, then "
            "re-run `sarvam-doctor canary` for normal comparisons."
        ),
        timestamp=current.timestamp,
    )


def recorded_result(
    baseline_path: str,
    baseline_data: dict[str, Any],
    current: Snapshot,
) -> CanaryResult:
    checks: list[dict[str, Any]] = []
    for check in current.checks:
        checks.append(
            {
                "check_id": check.get("check_id"),
                "service": check.get("service"),
                "baseline_status": None,
                "current_status": check.get("status"),
                "classification": "RECORDED",
                "severity": None,
                "baseline_duration_ms": None,
                "current_duration_ms": check.get("duration_ms"),
                "latency_change_pct": None,
                "latency": {
                    "baseline_ms": None,
                    "current_ms": check.get("duration_ms"),
                    "change_pct": None,
                    "threshold_pct": None,
                    "floor_ms": None,
                    "exceeded": False,
                    "reason": "baseline recording",
                },
                "baseline_error": None,
                "current_error": _error_summary(check),
                "message": check.get("message") or "",
                "remediation": check.get("remediation"),
                "metrics": dict(check.get("metrics") or {}),
            }
        )

    environment = dict(baseline_data.get("environment") or {})
    version = environment.get("pipecat_ai")
    behaviour = dict(current.behaviour)
    if behaviour.get("reference_transcript", {}).get("provided"):
        if behaviour.get("wer") is not None:
            behaviour["status"] = "RECORDED"
        else:
            behaviour.update(
                {
                    "status": "SKIP",
                    "reason": "no transcript produced by the probe",
                }
            )
    else:
        behaviour.update({"status": "SKIP", "reason": "no reference transcript"})

    return CanaryResult(
        baseline_status="RECORDED",
        current_status=_overall_status(current.checks),
        baseline_path=baseline_path,
        baseline_created_at=str(baseline_data.get("created_at") or ""),
        baseline_tool_version=str(baseline_data.get("tool_version") or ""),
        baseline_pipecat_version=version if isinstance(version, str) else None,
        baseline_config_identity=dict(
            baseline_data.get("config_identity") or {}
        ),
        current_pipecat_version=current.pipecat_version,
        config=current.config,
        config_identity=current.config_identity,
        environment=current.environment,
        canary=dict(baseline_data.get("canary") or {}),
        checks=checks,
        behaviour=behaviour,
        summary={
            "checks": len(checks),
            "recorded": len(checks),
            "regressions": 0,
            "warnings": 0,
            "improvements": 0,
            "unchanged": 0,
            "infra_unavailable": 0,
        },
        message=f"Baseline recorded to {baseline_path}.",
        recorded=True,
        timestamp=utc_timestamp(),
    )


def compare_snapshots(
    baseline: Snapshot,
    current: Snapshot,
    canary: CanarySection,
    *,
    baseline_path: str,
    api_key: str | None = None,
) -> CanaryResult:
    reasons = incomparable_reasons(baseline, current)
    if reasons:
        return CanaryResult(
            baseline_status="INCOMPARABLE",
            current_status="INCOMPARABLE",
            baseline_path=baseline_path,
            baseline_created_at=baseline.timestamp or None,
            baseline_tool_version=baseline.tool_version or None,
            baseline_pipecat_version=baseline.pipecat_version,
            baseline_config_identity=baseline.config_identity,
            current_pipecat_version=current.pipecat_version,
            config=current.config,
            config_identity=current.config_identity,
            environment=current.environment,
            canary=canary.to_dict(),
            incomparable_reasons=reasons,
            behaviour=current.behaviour,
            summary={
                "checks": 0,
                "regressions": 0,
                "warnings": 0,
                "improvements": 0,
                "unchanged": 0,
                "infra_unavailable": 0,
            },
            message=(
                "The baseline was recorded for a different configuration and "
                "was not compared. Re-record it intentionally after confirming "
                "the change."
            ),
            timestamp=current.timestamp,
        )

    baseline_checks = {
        str(check["check_id"]): check for check in baseline.checks
    }
    current_checks = {
        str(check["check_id"]): check for check in current.checks
    }
    order = [str(check["check_id"]) for check in baseline.checks]
    order.extend(
        check_id
        for check_id in current_checks
        if check_id not in baseline_checks
    )

    deltas: list[dict[str, Any]] = []
    for check_id in order:
        before = baseline_checks.get(check_id)
        after = current_checks.get(check_id)
        latency = _latency(before, after, canary)
        classification, severity, message, remediation = _classify(
            before, after, latency
        )
        service = str(
            (after or before or {}).get("service") or check_id.split(".", 1)[0]
        )
        deltas.append(
            _delta(
                check_id,
                service,
                before,
                after,
                classification,
                severity,
                message,
                remediation,
                latency,
                api_key=api_key,
            )
        )

    behaviour, behaviour_delta = _compare_behaviour(
        baseline, current, canary, api_key=api_key
    )
    if behaviour_delta is not None:
        deltas.append(behaviour_delta)

    regressions = [
        delta for delta in deltas if delta.get("severity") == "ERROR"
    ]
    warnings = [
        delta for delta in deltas if delta.get("severity") == "WARNING"
    ]
    improvements = [
        delta
        for delta in deltas
        if delta.get("classification") in IMPROVEMENT_CLASSIFICATIONS
    ]

    if regressions:
        current_status = "FAIL"
    elif any(
        delta.get("classification") == "INFRA_UNAVAILABLE" for delta in deltas
    ):
        current_status = "INFRA_UNAVAILABLE"
    elif any(delta.get("current_status") == "FAIL" for delta in deltas):
        current_status = "FAIL"
    elif warnings or any(
        delta.get("current_status") == "WARN" for delta in deltas
    ):
        current_status = "WARN"
    elif deltas and all(
        delta.get("current_status") in {None, "SKIP", "MISSING"}
        for delta in deltas
    ):
        current_status = "SKIP"
    else:
        current_status = "PASS"

    summary = {
        "checks": len(deltas),
        "regressions": len(regressions),
        "warnings": len(warnings),
        "improvements": len(improvements),
        "unchanged": sum(
            1 for delta in deltas if delta.get("classification") == "UNCHANGED"
        ),
        "infra_unavailable": sum(
            1
            for delta in deltas
            if delta.get("classification") == "INFRA_UNAVAILABLE"
        ),
    }

    return CanaryResult(
        baseline_status="COMPARABLE",
        current_status=current_status,
        baseline_path=baseline_path,
        baseline_created_at=baseline.timestamp or None,
        baseline_tool_version=baseline.tool_version or None,
        baseline_pipecat_version=baseline.pipecat_version,
        baseline_config_identity=baseline.config_identity,
        current_pipecat_version=current.pipecat_version,
        config=current.config,
        config_identity=current.config_identity,
        environment=current.environment,
        canary=canary.to_dict(),
        checks=deltas,
        regressions=regressions,
        warnings=warnings,
        improvements=improvements,
        behaviour=behaviour,
        summary=summary,
        message=(
            "Confirmed regression detected."
            if regressions
            else "No confirmed regression."
        ),
        timestamp=current.timestamp,
    )
