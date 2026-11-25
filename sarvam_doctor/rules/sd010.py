"""SD010 - legacy ``SarvamSTTService`` migration guidance."""

from __future__ import annotations

from ..models import Severity
from .base import (
    DOCS_URL,
    VERIFIED_AGAINST,
    Rule,
    RuleContext,
    make_finding,
)


def check(ctx: RuleContext):
    findings = []
    for service_call in ctx.facts.service_calls("SarvamSTTService"):
        findings.append(
            make_finding(
                RULE,
                ctx,
                service_call.call,
                service_call.service,
                (
                    "`SarvamSTTService` is the legacy Sarvam STT integration. "
                    "Use `SarvamRealtimeSTTService` for the current Pipecat "
                    "realtime API."
                ),
                remediation=(
                    "Migrate to `SarvamRealtimeSTTService` and move STT options "
                    "into `SarvamRealtimeSTTService.Settings(...)`."
                ),
            )
        )
    return findings


RULE = Rule(
    id="SD010_LEGACY_STT_SERVICE",
    title="Legacy Sarvam STT service",
    default_severity=Severity.WARN,
    description=(
        "The legacy ``SarvamSTTService`` integration is constructed. The "
        "current production guide uses ``SarvamRealtimeSTTService``."
    ),
    remediation="Migrate to ``SarvamRealtimeSTTService``.",
    docs_url=DOCS_URL,
    verified_against=VERIFIED_AGAINST,
    check=check,
)
