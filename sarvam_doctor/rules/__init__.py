"""Stable rule registry."""

from __future__ import annotations

from . import sd001, sd002, sd003, sd004, sd005, sd006, sd007, sd008, sd009, sd010
from .base import Rule

RULES: tuple[Rule, ...] = (
    sd001.RULE,
    sd002.RULE,
    sd003.RULE,
    sd004.RULE,
    sd005.RULE,
    sd006.RULE,
    sd007.RULE,
    sd008.RULE,
    sd009.RULE,
    sd010.RULE,
)

RULES_BY_ID = {rule.id: rule for rule in RULES}

__all__ = ["RULES", "RULES_BY_ID", "Rule"]
