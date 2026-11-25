from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from sarvam_doctor.engine import scan_files
from sarvam_doctor.models import Severity


class FakePipecat:
    """Small stand-in for ``PipecatInfo`` with controllable signatures."""

    def __init__(
        self,
        version: str | None = "1.14.0",
        *,
        fields: dict[str, frozenset[str]] | None = None,
        ctor: dict[str, frozenset[str]] | None = None,
        var_keyword: bool = True,
    ) -> None:
        self.version = version
        self._fields = fields or {}
        self._ctor = ctor or {}
        self._var_keyword = var_keyword

    def settings_fields(self, service: str):
        return self._fields.get(service)

    def ctor_params(self, service: str):
        return self._ctor.get(service)

    def has_var_keyword(self, service: str):
        return self._var_keyword


def lint_source(
    tmp_path: Path,
    source: str,
    pipecat: FakePipecat | None = None,
    *,
    name: str = "bot.py",
    config_version: str | None = None,
):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return scan_files(
        [path],
        pipecat or FakePipecat(),
        root=tmp_path,
        config_pipecat_version=config_version,
    )


def rule_ids(result) -> list[str]:
    return [finding.rule_id for finding in result.findings]


def findings_for(result, rule_id: str):
    return [finding for finding in result.findings if finding.rule_id == rule_id]


def severities_for(result, rule_id: str) -> list[Severity]:
    return [finding.severity for finding in findings_for(result, rule_id)]
