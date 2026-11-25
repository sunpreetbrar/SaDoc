"""SD009 - removed ``allow_interruptions`` on ``PipelineParams``."""

from __future__ import annotations

from ..facts import call_kwargs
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
    for call in ctx.facts.pipeline_params:
        kwargs, has_starstar = call_kwargs(call)
        value = kwargs.get("allow_interruptions")
        if value is None:
            continue
        findings.append(
            make_finding(
                RULE,
                ctx,
                value,
                "PipelineParams",
                (
                    "`allow_interruptions` does not configure interruption "
                    "behaviour in current Pipecat. Configure the turn-start "
                    "strategy instead."
                ),
                remediation=(
                    "Remove `allow_interruptions` from `PipelineParams` and use a "
                    "turn-start strategy on the context/aggregator."
                ),
            )
        )
    return findings


RULE = Rule(
    id="SD009_REMOVED_PIPECAT_ARGUMENT",
    title="Removed PipelineParams argument",
    default_severity=Severity.WARN,
    description=(
        "``allow_interruptions`` is passed to ``PipelineParams``, which current "
        "Pipecat ignores or has removed."
    ),
    remediation=(
        "Configure interruption behaviour through Pipecat's turn-start strategy."
    ),
    docs_url=DOCS_URL,
    verified_against=VERIFIED_AGAINST,
    check=check,
)
