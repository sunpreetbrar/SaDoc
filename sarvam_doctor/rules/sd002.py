"""SD002 - retired Sarvam LLM model names."""

from __future__ import annotations

from ..facts import literal_str
from ..models import Severity
from .base import (
    DOCS_URL,
    VERIFIED_AGAINST,
    Rule,
    RuleContext,
    make_finding,
)

RETIRED_MODELS = frozenset(
    {
        "sarvam-30b",
        "sarvam-30b-16k",
        "sarvam-105b-32k",
        "sarvam-m",
    }
)


def _check_kwargs(ctx: RuleContext, kwargs, node, symbol: str):
    model = literal_str(kwargs.get("model"))
    if model not in RETIRED_MODELS:
        return None
    return make_finding(
        RULE,
        ctx,
        kwargs.get("model"),
        symbol,
        (
            f"`{model}` is a retired Sarvam LLM model name rejected by the "
            "current Pipecat Sarvam LLM integration. Select a currently "
            "supported model."
        ),
        remediation=f"Replace `model=\"{model}\"` with a currently supported model name.",
    )


def check(ctx: RuleContext):
    findings = []
    for service_call in ctx.facts.service_calls("SarvamLLMService"):
        finding = _check_kwargs(
            ctx,
            service_call.all_kwargs(),
            service_call.call,
            service_call.service,
        )
        if finding is not None:
            findings.append(finding)

    for settings_call in ctx.facts.standalone_settings:
        if settings_call.service != "SarvamLLMService":
            continue
        finding = _check_kwargs(
            ctx, settings_call.kwargs, settings_call.call, settings_call.service
        )
        if finding is not None:
            findings.append(finding)
    return findings


RULE = Rule(
    id="SD002_RETIRED_LLM_MODEL",
    title="Retired Sarvam LLM model",
    default_severity=Severity.ERROR,
    description=(
        "A retired Sarvam LLM model name is passed to ``SarvamLLMService``."
    ),
    remediation=(
        "Choose a model that the current Pipecat Sarvam LLM integration "
        "supports."
    ),
    docs_url=DOCS_URL,
    verified_against=VERIFIED_AGAINST,
    check=check,
)
