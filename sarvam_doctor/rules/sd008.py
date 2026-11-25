"""SD008 - literal sample-rate mismatch between services and pipeline."""

from __future__ import annotations

import ast

from ..facts import call_kwargs, literal_number
from ..models import Severity
from .base import (
    DOCS_URL,
    VERIFIED_AGAINST,
    Rule,
    RuleContext,
    make_finding,
)


def _single_literal(values: list[float]) -> float | None:
    distinct = set(values)
    if len(distinct) == 1:
        return next(iter(distinct))
    return None


def _literal_kwarg(call: ast.Call, name: str) -> float | None:
    kwargs, _ = call_kwargs(call)
    return literal_number(kwargs.get(name))


def _check_pair(ctx: RuleContext, node, service: str, label: str, left, right):
    if left is None or right is None or left == right:
        return None
    return make_finding(
        RULE,
        ctx,
        node,
        service,
        (
            f"The configured {label} sample rate ({_fmt(left)}) differs from "
            f"the pipeline sample rate ({_fmt(right)}); Pipecat does not "
            "automatically correct every STT/TTS sample-rate mismatch."
        ),
        remediation=(
            "Align the service sample rate with the pipeline/transport sample "
            "rate, or configure an explicit resampler."
        ),
    )


def _fmt(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)


def check(ctx: RuleContext):
    findings = []

    pipeline_in = _single_literal(
        [
            rate
            for rate in (
                _literal_kwarg(call, "audio_in_sample_rate")
                for call in ctx.facts.pipeline_params
            )
            if rate is not None
        ]
    )
    pipeline_out = _single_literal(
        [
            rate
            for rate in (
                _literal_kwarg(call, "audio_out_sample_rate")
                for call in ctx.facts.pipeline_params
            )
            if rate is not None
        ]
    )
    transport_out = _single_literal(
        [
            rate
            for rate in (
                _literal_kwarg(call, "audio_out_sample_rate")
                for _, call in ctx.facts.transports
            )
            if rate is not None
        ]
    )
    transport_in = _single_literal(
        [
            rate
            for rate in (
                _literal_kwarg(call, "audio_in_sample_rate")
                for _, call in ctx.facts.transports
            )
            if rate is not None
        ]
    )

    for service_call in ctx.facts.service_calls("SarvamRealtimeSTTService"):
        rate = literal_number(service_call.all_kwargs().get("sample_rate"))
        finding = _check_pair(
            ctx,
            service_call.call,
            service_call.service,
            "STT input",
            rate,
            pipeline_in if pipeline_in is not None else transport_in,
        )
        if finding is not None:
            findings.append(finding)

    for service_call in ctx.facts.service_calls("SarvamTTSService"):
        rate = literal_number(service_call.all_kwargs().get("sample_rate"))
        finding = _check_pair(
            ctx,
            service_call.call,
            service_call.service,
            "TTS output",
            rate,
            transport_out if transport_out is not None else pipeline_out,
        )
        if finding is not None:
            findings.append(finding)

    return findings


RULE = Rule(
    id="SD008_SAMPLE_RATE_MISMATCH",
    title="Service/pipeline sample-rate mismatch",
    default_severity=Severity.WARN,
    description=(
        "A literal service sample rate differs from the configured pipeline or "
        "transport sample rate."
    ),
    remediation=(
        "Align the STT/TTS sample rate with the pipeline/transport sample rate."
    ),
    docs_url=DOCS_URL,
    verified_against=VERIFIED_AGAINST,
    check=check,
)
