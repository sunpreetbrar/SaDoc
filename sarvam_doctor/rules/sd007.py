"""SD007 - literal TTS parameter ranges."""

from __future__ import annotations

from ..facts import literal_number
from ..models import Severity
from .base import (
    DOCS_URL,
    VERIFIED_AGAINST,
    Rule,
    RuleContext,
    make_finding,
)

# name -> (minimum, maximum); ``None`` means unbounded on that side.
RANGES: dict[str, tuple[float | None, float | None]] = {
    "pace": (0.5, 2.0),
    "pitch": (-0.5, 0.5),
    "loudness": (0.1, 2.5),
    "min_buffer_size": (30.0, None),
}


def _format_number(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)


def _check_kwargs(ctx: RuleContext, kwargs):
    findings = []
    for name, (minimum, maximum) in RANGES.items():
        node = kwargs.get(name)
        if node is None:
            continue
        value = literal_number(node)
        if value is None:
            continue
        if minimum is not None and value < minimum:
            out_of_range = True
        elif maximum is not None and value > maximum:
            out_of_range = True
        else:
            out_of_range = False
        if not out_of_range:
            continue

        if maximum is None:
            expected = f"must be at least {_format_number(minimum)}"
        else:
            expected = (
                f"must be between {_format_number(minimum)} and "
                f"{_format_number(maximum)}"
            )
        findings.append(
            make_finding(
                RULE,
                ctx,
                node,
                "SarvamTTSService",
                (
                    f"`{name}={_format_number(value)}` is outside the documented "
                    f"range for the Sarvam TTS service; `{name}` {expected}."
                ),
                remediation=f"Set `{name}` within the documented range.",
            )
        )
    return findings


def check(ctx: RuleContext):
    findings = []
    for service_call in ctx.facts.service_calls("SarvamTTSService"):
        findings.extend(_check_kwargs(ctx, service_call.all_kwargs()))

    for settings_call in ctx.facts.standalone_settings:
        if settings_call.service != "SarvamTTSService":
            continue
        findings.extend(_check_kwargs(ctx, settings_call.kwargs))
    return findings


RULE = Rule(
    id="SD007_TTS_RANGE",
    title="TTS parameter out of range",
    default_severity=Severity.ERROR,
    description=(
        "A literal ``pace``, ``pitch``, ``loudness``, or ``min_buffer_size`` "
        "value is outside the documented range."
    ),
    remediation=(
        "Use a value inside the documented range: pace 0.5-2.0, pitch -0.5-0.5, "
        "loudness 0.1-2.5, min_buffer_size >= 30."
    ),
    docs_url=DOCS_URL,
    verified_against=VERIFIED_AGAINST,
    check=check,
)
