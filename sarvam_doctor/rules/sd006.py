"""SD006 - implicit TTS model selection."""

from __future__ import annotations

from ..models import Severity
from .base import (
    DOCS_URL,
    VERIFIED_AGAINST,
    Rule,
    RuleContext,
    make_finding,
)

MESSAGE = (
    "TTS model is implicit (currently documented default: `bulbul:v3`). Set "
    "it explicitly to make model/voice behaviour reproducible."
)


def _finding(ctx: RuleContext, node):
    return make_finding(
        RULE,
        ctx,
        node,
        "SarvamTTSService",
        MESSAGE,
        remediation='Add `model="bulbul:v3"` (or another supported model) to '
        "`SarvamTTSService.Settings(...)`.",
    )


def check(ctx: RuleContext):
    findings = []
    for service_call in ctx.facts.service_calls("SarvamTTSService"):
        settings_call = service_call.settings
        if settings_call is None:
            continue
        if "model" in service_call.all_kwargs():
            continue
        # ``**kwargs`` may supply the model dynamically; do not guess.
        if service_call.has_starstar or settings_call.has_starstar:
            continue
        findings.append(_finding(ctx, settings_call.call))

    for settings_call in ctx.facts.standalone_settings:
        if settings_call.service != "SarvamTTSService":
            continue
        if "model" in settings_call.kwargs or settings_call.has_starstar:
            continue
        findings.append(_finding(ctx, settings_call.call))
    return findings


RULE = Rule(
    id="SD006_TTS_MODEL_IMPLICIT",
    title="Implicit TTS model",
    default_severity=Severity.INFO,
    description=(
        "``SarvamTTSService.Settings`` omits ``model``, so Pipecat's documented "
        "default is selected."
    ),
    remediation="Set ``model`` explicitly in ``SarvamTTSService.Settings``.",
    docs_url=DOCS_URL,
    verified_against=VERIFIED_AGAINST,
    check=check,
)
