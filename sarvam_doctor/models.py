"""Shared data models for findings and scan results."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Severity(str, Enum):
    ERROR = "ERROR"
    WARN = "WARN"
    INFO = "INFO"
    SKIP = "SKIP"


@dataclass(frozen=True)
class Finding:
    """A single lint finding.

    The field names intentionally mirror the documented JSON contract.
    """

    rule_id: str
    severity: Severity
    file: str
    line: int
    column: int
    symbol: str
    message: str
    remediation: str
    docs_url: str
    verified_against: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity.value,
            "file": self.file,
            "line": self.line,
            "column": self.column,
            "symbol": self.symbol,
            "message": self.message,
            "remediation": self.remediation,
            "docs_url": self.docs_url,
            "verified_against": self.verified_against,
        }

    def sort_key(self) -> tuple[str, int, str, int]:
        return (self.file, self.line, self.rule_id, self.column)
