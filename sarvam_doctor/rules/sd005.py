"""SD005 - ``reasoning_effort=None`` with ``sarvam-105b``."""

from __future__ import annotations

from ..facts import is_none_constant, literal_str
from ..models import Severity
from .base import (
    DOCS_URL,
    VERIFIED_AGAINST,
    Rule,
    RuleContext,
    make_finding,
)


def _check_kwargs(ctx: RuleContext, kwargs, symbol: str):
    model = literal_str(kwargs.get("model"))
    reasoning = kwargs.get("reasoning_effort")
    if model != "sarvam-105b" or not is_none_constant(reasoning):
        return None
    return make_finding(
        RULE,
        ctx,
        reasoning,
        symbol,
        (
            "`reasoning_effort=None` omits the parameter. If this is a voice "
            "agent and you intend to disable reasoning, use the string `\"none\"`."
        ),
        remediation='Use `reasoning_effort="none"` to explicitly disable reasoning.',
    )


def check(ctx: RuleContext):
    findings = []
    for service_call in ctx.facts.service_calls("SarvamLLMService"):
        finding = _check_kwargs(
            ctx, service_call.all_kwargs(), service_call.service
        )
        if finding is not None:
            findings.append(finding)

    for settings_call in ctx.facts.standalone_settings:
        if settings_call.service != "SarvamLLMService":
            continue
        finding = _check_kwargs(
            ctx, settings_call.kwargs, settings_call.service
        )
        if finding is not None:
            findings.append(finding)
    return findings


RULE = Rule(
    id="SD005_REASONING_NONE",
    title="reasoning_effort=None with sarvam-105b",
    default_severity=Severity.WARN,
    description=(
        "``SarvamLLMService`` uses ``sarvam-105b`` and explicitly sets "
        "``reasoning_effort=None``."
    ),
    remediation=(
        'If reasoning should be disabled, use the string ``"none"`` rather than '
        "``None``."
    ),
    docs_url=DOCS_URL,
    verified_against=VERIFIED_AGAINST,
    check=check,
)
