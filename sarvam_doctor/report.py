"""Terminal and JSON rendering."""

from __future__ import annotations

import json
from typing import TextIO

import click

from . import __version__
from .engine import ScanResult
from .models import Severity

_COLORS = {
    Severity.ERROR: "red",
    Severity.WARN: "yellow",
    Severity.INFO: "cyan",
    Severity.SKIP: "bright_black",
}


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    if count == 1:
        return f"{count} {singular}"
    return f"{count} {plural or singular + 's'}"


def format_text(result: ScanResult, stream: TextIO | None = None) -> None:
    for finding in result.findings:
        click.secho(
            f"{finding.file}:{finding.line}: "
            f"{finding.severity.value.lower()}[{finding.rule_id}] "
            f"{finding.symbol}: {finding.message}",
            fg=_COLORS.get(finding.severity),
            err=False,
            file=stream,
        )
        click.secho(
            f"    fix: {finding.remediation}",
            dim=True,
            err=False,
            file=stream,
        )

    for issue in result.parse_issues:
        location = issue.file if issue.line is None else f"{issue.file}:{issue.line}"
        click.secho(
            f"{location}: warning: could not parse file: {issue.message}",
            fg="yellow",
            err=False,
            file=stream,
        )

    if result.findings:
        click.echo("", file=stream)

    counts = result.summary()
    click.echo(
        (
            f"{_plural(counts['error'], 'error')}, "
            f"{_plural(counts['warn'], 'warning')}, "
            f"{_plural(counts['info'], 'info')}, "
            f"{_plural(counts['skip'], 'skipped')} - "
            f"{_plural(result.files_scanned, 'file')} scanned"
        ),
        file=stream,
    )

    if result.pipecat_version:
        click.echo(
            f"Pipecat {result.pipecat_version} "
            f"({result.pipecat_version_source})",
            file=stream,
        )
    else:
        click.echo(
            "Pipecat not detected; version-dependent checks are skipped.",
            file=stream,
        )


def build_json_payload(result: ScanResult) -> dict[str, object]:
    return {
        "tool": "sarvam-doctor",
        "version": __version__,
        "pipecat_version": result.pipecat_version,
        "pipecat_version_source": result.pipecat_version_source,
        "pipecat_installed": result.pipecat_version_source == "installed",
        "files_scanned": result.files_scanned,
        "findings": [finding.to_dict() for finding in result.findings],
        "parse_errors": [issue.to_dict() for issue in result.parse_issues],
        "summary": result.summary(),
    }


def format_json(result: ScanResult) -> str:
    return json.dumps(build_json_payload(result), indent=2)
