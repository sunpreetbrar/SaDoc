"""Rendering of ``probe`` reports.

The JSON payload follows the documented result contract. The text renderer is
intentionally terse: one line per check, an indented explanation, and an
optional remediation.
"""

from __future__ import annotations

import json
from typing import TextIO

import click

from .models import ProbeCheck, ProbeReport, ProbeStatus

_STATUS_COLORS = {
    ProbeStatus.PASS: "green",
    ProbeStatus.FAIL: "red",
    ProbeStatus.WARN: "yellow",
    ProbeStatus.SKIP: "bright_black",
}


def build_probe_payload(report: ProbeReport) -> dict[str, object]:
    """Return the JSON-serialisable top-level probe payload."""

    return report.to_dict()


def format_probe_json(report: ProbeReport) -> str:
    """Render the report as indented JSON."""

    return json.dumps(build_probe_payload(report), indent=2)


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    if count == 1:
        return f"{count} {singular}"
    return f"{count} {plural or singular + 's'}"


def _check_line(check: ProbeCheck) -> str:
    line = f"{check.status.value:<4} {check.check_id} [{check.scope.value}]"
    if check.model:
        line += f" model={check.model}"
    if check.http_status is not None:
        line += f" http={check.http_status}"
    if check.provider_error_code:
        line += f" code={check.provider_error_code}"
    if check.duration_ms is not None:
        line += f" {check.duration_ms}ms"
    return line


def format_probe_text(report: ProbeReport, stream: TextIO | None = None) -> None:
    """Write a human-readable report to ``stream`` (stdout by default)."""

    click.echo(f"sarvam-doctor probe {report.tool_version}", file=stream)
    click.echo(f"timestamp: {report.timestamp}", file=stream)
    if report.pipecat_installed:
        click.echo(f"pipecat: {report.pipecat_version or 'unknown'}", file=stream)
    else:
        click.echo("pipecat: not installed", file=stream)

    project = report.manifest_summary.get("project")
    if isinstance(project, dict):
        name = project.get("name") or "<unnamed>"
        framework = project.get("framework") or "unknown"
        click.echo(f"project: {name} ({framework})", file=stream)

    click.echo(
        "services: " + (", ".join(report.selected_services) or "<none>"),
        file=stream,
    )
    click.echo("", file=stream)

    if not report.checks:
        click.echo("No checks were run.", file=stream)

    for check in report.checks:
        click.secho(
            _check_line(check),
            fg=_STATUS_COLORS.get(check.status),
            file=stream,
        )
        if check.message:
            click.echo(f"     {check.message}", file=stream)
        if check.request_id:
            click.echo(f"     request_id: {check.request_id}", file=stream)
        if check.remediation:
            click.secho(f"     fix: {check.remediation}", dim=True, file=stream)

    counts = report.summary()
    click.echo("", file=stream)
    click.echo(
        (
            f"summary: {_plural(counts['pass'], 'passed', 'passed')}, "
            f"{_plural(counts['fail'], 'failed')}, "
            f"{_plural(counts['warn'], 'warning')}, "
            f"{_plural(counts['skip'], 'skipped')}"
        ),
        file=stream,
    )
    if report.has_failures():
        click.secho("result: FAIL", fg="red", file=stream)
    elif report.has_warnings():
        click.secho("result: PASS with warnings", fg="yellow", file=stream)
    else:
        click.secho("result: PASS", fg="green", file=stream)
