"""Scan orchestration."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

from .facts import collect_facts
from .introspection import PipecatInfo, version_tuple
from .models import Finding, Severity
from .rules import RULES
from .rules.base import RuleContext


@dataclass
class ParseIssue:
    file: str
    line: int | None
    message: str

    def to_dict(self) -> dict[str, object]:
        return {"file": self.file, "line": self.line, "message": self.message}


@dataclass
class ScanResult:
    files_scanned: int = 0
    findings: list[Finding] = field(default_factory=list)
    parse_issues: list[ParseIssue] = field(default_factory=list)
    read_errors: list[str] = field(default_factory=list)
    pipecat_version: str | None = None
    pipecat_version_source: str = "unknown"

    def summary(self) -> dict[str, int]:
        counts = {severity.value.lower(): 0 for severity in Severity}
        for finding in self.findings:
            counts[finding.severity.value.lower()] += 1
        return counts

    def has_errors(self) -> bool:
        return any(finding.severity is Severity.ERROR for finding in self.findings)


def display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def scan_files(
    files: list[Path],
    pipecat: PipecatInfo | object,
    *,
    root: Path | None = None,
    config_pipecat_version: str | None = None,
) -> ScanResult:
    """Parse and lint ``files`` without importing them."""
    root = root or Path.cwd()
    result = ScanResult()

    installed_version = getattr(pipecat, "version", None)
    if installed_version:
        result.pipecat_version = installed_version
        result.pipecat_version_source = "installed"
    elif config_pipecat_version:
        result.pipecat_version = config_pipecat_version
        result.pipecat_version_source = "config"
    else:
        result.pipecat_version_source = "unknown"

    effective_version = version_tuple(result.pipecat_version)

    for path in files:
        try:
            source = path.read_text(encoding="utf-8")
        except OSError as exc:
            result.read_errors.append(f"cannot read {path}: {exc}")
            continue
        except UnicodeDecodeError as exc:
            result.parse_issues.append(
                ParseIssue(display_path(path, root), None, f"not valid UTF-8: {exc}")
            )
            continue

        try:
            tree = ast.parse(source, filename=str(path))
        except SyntaxError as exc:
            result.parse_issues.append(
                ParseIssue(
                    display_path(path, root),
                    exc.lineno,
                    exc.msg or "syntax error",
                )
            )
            continue

        result.files_scanned += 1
        facts = collect_facts(tree)
        context = RuleContext(
            path=display_path(path, root),
            tree=tree,
            facts=facts,
            pipecat=pipecat,
            version=effective_version,
            version_source=result.pipecat_version_source,
        )

        for rule in RULES:
            result.findings.extend(rule.check(context))

    deduped: dict[tuple, Finding] = {}
    for finding in result.findings:
        key = (
            finding.rule_id,
            finding.file,
            finding.line,
            finding.column,
            finding.symbol,
            finding.message,
        )
        deduped.setdefault(key, finding)

    result.findings = sorted(deduped.values(), key=Finding.sort_key)
    return result
