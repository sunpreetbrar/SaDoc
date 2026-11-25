"""Rule registry primitives."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Callable, Iterable

from ..facts import FileFacts, STATIC_SETTINGS_FIELDS
from ..models import Finding, Severity

DOCS_URL = "https://docs.sarvam.ai/api/integration/pipecat-production-guide"
VERIFIED_AGAINST = "2026-11-21"


@dataclass
class RuleContext:
    path: str
    tree: ast.Module
    facts: FileFacts
    pipecat: object
    version: tuple[int, ...] | None
    version_source: str


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    default_severity: Severity
    description: str
    remediation: str
    docs_url: str
    verified_against: str
    check: Callable[[RuleContext], Iterable[Finding]]


def make_finding(
    rule: Rule,
    ctx: RuleContext,
    node: ast.AST,
    symbol: str,
    message: str,
    *,
    severity: Severity | None = None,
    remediation: str | None = None,
) -> Finding:
    return Finding(
        rule_id=rule.id,
        severity=severity or rule.default_severity,
        file=ctx.path,
        line=getattr(node, "lineno", 0),
        column=getattr(node, "col_offset", 0),
        symbol=symbol,
        message=message,
        remediation=remediation or rule.remediation,
        docs_url=rule.docs_url,
        verified_against=rule.verified_against,
    )


def settings_fields(
    ctx: RuleContext, service: str
) -> tuple[frozenset[str], bool]:
    """Return known Settings fields and whether they came from introspection.

    The boolean is ``False`` when the static, version-agnostic fallback is used.
    """
    installed = ctx.pipecat.settings_fields(service)  # type: ignore[attr-defined]
    if installed is not None:
        return installed, True
    return STATIC_SETTINGS_FIELDS.get(service, frozenset()), False
