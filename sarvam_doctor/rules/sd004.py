"""SD004 - dict passed to ``TTSUpdateSettingsFrame``."""

from __future__ import annotations

import ast

from ..models import Severity
from .base import (
    DOCS_URL,
    VERIFIED_AGAINST,
    Rule,
    RuleContext,
    make_finding,
)


def _contains_dict(call: ast.Call) -> bool:
    if any(isinstance(argument, ast.Dict) for argument in call.args):
        return True
    for keyword in call.keywords:
        if keyword.arg in ("delta", "settings") and isinstance(
            keyword.value, ast.Dict
        ):
            return True
    return False


def check(ctx: RuleContext):
    findings = []
    for call in ctx.facts.tts_updates:
        if not _contains_dict(call):
            continue
        findings.append(
            make_finding(
                RULE,
                ctx,
                call,
                "TTSUpdateSettingsFrame",
                (
                    "A plain dict is passed to `TTSUpdateSettingsFrame` instead "
                    "of a typed Settings object through `delta=`."
                ),
                remediation=(
                    "Use `TTSUpdateSettingsFrame(delta=SarvamTTSService.Settings(...))`."
                ),
            )
        )
    return findings


RULE = Rule(
    id="SD004_TTS_DICT_UPDATE",
    title="Untyped dict in TTSUpdateSettingsFrame",
    default_severity=Severity.WARN,
    description=(
        "A dict is passed to ``TTSUpdateSettingsFrame`` instead of a typed "
        "``Settings`` object via ``delta=``."
    ),
    remediation=(
        "Pass ``delta=SarvamTTSService.Settings(...)`` so Pipecat validates the "
        "update."
    ),
    docs_url=DOCS_URL,
    verified_against=VERIFIED_AGAINST,
    check=check,
)
