"""Shared result types for the ``probe`` command."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ProbeStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    WARN = "WARN"
    SKIP = "SKIP"


class ProbeScope(str, Enum):
    PIPECAT_TRANSPORT = "pipecat_transport"
    API_LEVEL = "api_level"
    LOCAL_CONFIG = "local_config"


@dataclass(frozen=True)
class ProbeCheck:
    """A single probe result.

    The field names intentionally mirror the documented JSON contract.
    """

    check_id: str
    service: str
    status: ProbeStatus
    scope: ProbeScope
    model: str | None = None
    duration_ms: int | None = None
    http_status: int | None = None
    provider_error_code: str | None = None
    request_id: str | None = None
    message: str = ""
    remediation: str | None = None
    # Safe, non-sensitive measurements (for example WER). These are additive
    # to the documented probe contract and are reused by ``canary``.
    error_kind: str | None = None
    metrics: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "check_id": self.check_id,
            "service": self.service,
            "status": self.status.value,
            "scope": self.scope.value,
            "model": self.model,
            "duration_ms": self.duration_ms,
            "http_status": self.http_status,
            "provider_error_code": self.provider_error_code,
            "request_id": self.request_id,
            "message": self.message,
            "remediation": self.remediation,
            "error_kind": self.error_kind,
            "metrics": dict(self.metrics),
        }


@dataclass
class ProbeReport:
    checks: list[ProbeCheck] = field(default_factory=list)
    manifest_summary: dict[str, object] = field(default_factory=dict)
    selected_services: list[str] = field(default_factory=list)
    pipecat_version: str | None = None
    pipecat_installed: bool = False
    timestamp: str = ""
    tool_version: str = ""

    def summary(self) -> dict[str, int]:
        counts = {status.value.lower(): 0 for status in ProbeStatus}
        for check in self.checks:
            counts[check.status.value.lower()] += 1
        return counts

    def has_failures(self) -> bool:
        return any(check.status is ProbeStatus.FAIL for check in self.checks)

    def has_warnings(self) -> bool:
        return any(check.status is ProbeStatus.WARN for check in self.checks)

    def provider_checks_incomplete(self) -> bool:
        """Whether no selected provider check actually ran."""
        provider_scopes = {
            ProbeScope.PIPECAT_TRANSPORT,
            ProbeScope.API_LEVEL,
        }
        return bool(self.selected_services) and not any(
            check.scope in provider_scopes and check.status is not ProbeStatus.SKIP
            for check in self.checks
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "tool": "sarvam-doctor",
            "version": self.tool_version,
            "command": "probe",
            "timestamp": self.timestamp,
            "pipecat_version": self.pipecat_version,
            "pipecat_installed": self.pipecat_installed,
            "selected_services": list(self.selected_services),
            "manifest": self.manifest_summary,
            "checks": [check.to_dict() for check in self.checks],
            "summary": self.summary(),
        }
