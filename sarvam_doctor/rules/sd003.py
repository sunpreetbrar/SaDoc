"""SD003 - deprecated/removed ``language_code`` on realtime STT Settings."""

from __future__ import annotations

from ..introspection import version_at_least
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
    for settings_call in ctx.facts.settings:
        if settings_call.service != "SarvamRealtimeSTTService":
            continue
        value = settings_call.kwargs.get("language_code")
        if value is None:
            continue

        if ctx.version is None:
            severity = Severity.SKIP
            message = (
                "`language_code` is version-dependent: deprecated in Pipecat "
                "1.13 and removed in 2.0. The installed Pipecat version is "
                "unknown, so this check was skipped. Prefer `language`."
            )
        elif version_at_least(ctx.version, (2, 0)):
            severity = Severity.ERROR
            message = (
                "`language_code` was removed for "
                "`SarvamRealtimeSTTService.Settings` in Pipecat 2.0. Use "
                "`language` instead."
            )
        elif version_at_least(ctx.version, (1, 13)):
            severity = Severity.WARN
            message = (
                "`language_code` is deprecated for "
                "`SarvamRealtimeSTTService.Settings` since Pipecat 1.13. Use "
                "`language` instead."
            )
        else:
            continue

        findings.append(
            make_finding(
                RULE,
                ctx,
                value,
                settings_call.service,
                message,
                severity=severity,
                remediation="Rename `language_code=...` to `language=...`.",
            )
        )
    return findings


RULE = Rule(
    id="SD003_STT_LANGUAGE_CODE",
    title="Deprecated realtime STT language_code",
    default_severity=Severity.WARN,
    description=(
        "``language_code`` is used as a ``SarvamRealtimeSTTService.Settings`` "
        "field. It is deprecated since Pipecat 1.13 and removed in 2.0."
    ),
    remediation="Use ``language`` instead of ``language_code``.",
    docs_url=DOCS_URL,
    verified_against=VERIFIED_AGAINST,
    check=check,
)
