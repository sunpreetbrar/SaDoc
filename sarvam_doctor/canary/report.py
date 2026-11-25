"""Rendering of ``canary`` reports."""

from __future__ import annotations

import json
from typing import TextIO

import click

from .compare import CanaryResult

_SEVERITY_COLORS = {
    "ERROR": "red",
    "WARNING": "yellow",
    "INFO": "cyan",
}
_STATUS_COLORS = {
    "PASS": "green",
    "FAIL": "red",
    "WARN": "yellow",
    "SKIP": "bright_black",
    "INFRA_UNAVAILABLE": "yellow",
    "INCOMPARABLE": "red",
    "MISSING": "red",
    "NOT_RUN": "bright_black",
    "RECORDED": "green",
}


def format_canary_json(result: CanaryResult) -> str:
    """Render the canary result as indented JSON."""

    return json.dumps(result.to_dict(), indent=2)


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    if count == 1:
        return f"{count} {singular}"
    return f"{count} {plural or singular + 's'}"


def _config_line(identity: dict[str, object]) -> str:
    if not identity:
        return "<none>"
    services = identity.get("services") or []
    parts = [f"services={','.join(services) or '<none>'}"]
    for service in ("stt", "tts", "llm"):
        data = identity.get(service)
        if not isinstance(data, dict):
            continue
        model = data.get("model")
        if model:
            parts.append(f"{service}.model={model}")
        voice = data.get("voice")
        if voice:
            parts.append(f"{service}.voice={voice}")
    return "; ".join(parts)


def _error_text(error: dict[str, object] | None) -> str:
    if not error:
        return "-"
    parts: list[str] = []
    if error.get("http_status") is not None:
        parts.append(f"http={error['http_status']}")
    if error.get("provider_error_code"):
        parts.append(f"code={error['provider_error_code']}")
    if error.get("error_kind"):
        parts.append(f"kind={error['error_kind']}")
    return " ".join(parts) or "-"


def _latency_text(delta: dict[str, object]) -> str | None:
    latency = delta.get("latency")
    if not isinstance(latency, dict):
        return None
    baseline_ms = latency.get("baseline_ms")
    current_ms = latency.get("current_ms")
    if baseline_ms is None and current_ms is None:
        return None
    text = (
        f"{baseline_ms if baseline_ms is not None else '-'}ms -> "
        f"{current_ms if current_ms is not None else '-'}ms"
    )
    change = latency.get("change_pct")
    if isinstance(change, (int, float)):
        text += f" ({change:+.1f}%)"
    if latency.get("exceeded"):
        text += f" [threshold {latency.get('threshold_pct')}%]"
    return text


def _behaviour_line(behaviour: dict[str, object]) -> str | None:
    if not behaviour:
        return None
    status = str(behaviour.get("status") or "")
    reason = behaviour.get("reason")
    if not status:
        return None
    if status == "SKIP":
        return f"behaviour: SKIP ({reason or 'not run'})"
    if status == "RECORDED":
        return "behaviour: RECORDED"
    if reason:
        return f"behaviour: {status} ({reason})"
    return f"behaviour: {status}"


def _table_line(delta: dict[str, object]) -> str:
    baseline_status = str(delta.get("baseline_status") or "-")
    current_status = str(delta.get("current_status") or "-")
    classification = str(delta.get("classification") or "")
    severity = str(delta.get("severity") or "-")
    return (
        f"{str(delta.get('check_id') or ''):<32} "
        f"{baseline_status:<9} {current_status:<9} "
        f"{classification:<22} {severity}"
    )


def _print_delta_details(delta: dict[str, object], stream: TextIO) -> None:
    classification = delta.get("classification")
    if classification in {"UNCHANGED", "RECORDED"}:
        return
    severity = delta.get("severity")

    baseline_error = _error_text(
        delta.get("baseline_error") if isinstance(delta.get("baseline_error"), dict) else None
    )
    current_error = _error_text(
        delta.get("current_error") if isinstance(delta.get("current_error"), dict) else None
    )
    if baseline_error != "-" or current_error != "-":
        click.echo(f"     baseline error: {baseline_error}", file=stream)
        click.echo(f"     current error:  {current_error}", file=stream)

    latency = _latency_text(delta)
    if latency is not None:
        click.echo(f"     latency: {latency}", file=stream)

    message = delta.get("message")
    if message:
        click.echo(f"     {message}", file=stream)

    remediation = delta.get("remediation")
    if remediation and severity in {"ERROR", "WARNING"}:
        click.secho(f"     fix: {remediation}", dim=True, file=stream)


def format_canary_text(
    result: CanaryResult,
    stream: TextIO | None = None,
) -> None:
    """Write a compact human-readable canary report."""

    click.echo(f"sarvam-doctor canary {result.tool_version}", file=stream)
    click.echo(f"baseline: {result.baseline_path}", file=stream)
    if result.baseline_created_at:
        details = []
        if result.baseline_tool_version:
            details.append(f"tool {result.baseline_tool_version}")
        if result.baseline_pipecat_version:
            details.append(f"pipecat {result.baseline_pipecat_version}")
        suffix = f" ({', '.join(details)})" if details else ""
        click.echo(
            f"baseline created: {result.baseline_created_at}{suffix}",
            file=stream,
        )
    if result.current_pipecat_version:
        click.echo(f"pipecat: {result.current_pipecat_version}", file=stream)

    if result.baseline_config_identity:
        click.echo(
            f"baseline config: {_config_line(result.baseline_config_identity)}",
            file=stream,
        )
    if result.config_identity:
        click.echo(
            f"current config:  {_config_line(result.config_identity)}",
            file=stream,
        )

    click.echo(f"baseline status: {result.baseline_status}", file=stream)
    click.secho(
        f"current status: {result.current_status}",
        fg=_STATUS_COLORS.get(result.current_status),
        file=stream,
    )

    if result.incomparable_reasons:
        click.echo("", file=stream)
        click.echo("incomparable reasons:", file=stream)
        for reason in result.incomparable_reasons:
            click.echo(f"  - {reason}", file=stream)

    if result.message:
        click.echo("", file=stream)
        click.echo(result.message, file=stream)

    if result.checks:
        click.echo("", file=stream)
        click.echo(
            f"{'CHECK':<32} {'BASELINE':<9} {'CURRENT':<9} "
            f"{'CLASSIFICATION':<22} SEVERITY",
            file=stream,
        )
        for delta in result.checks:
            severity = str(delta.get("severity") or "")
            click.secho(
                _table_line(delta),
                fg=_SEVERITY_COLORS.get(severity),
                file=stream,
            )
            _print_delta_details(delta, stream)

    behaviour = _behaviour_line(result.behaviour)
    if behaviour:
        click.echo("", file=stream)
        click.echo(behaviour, file=stream)

    if result.summary:
        click.echo("", file=stream)
        if result.recorded:
            click.echo(
                "summary: "
                f"{_plural(result.summary.get('recorded', 0), 'check')} recorded",
                file=stream,
            )
        else:
            click.echo(
                "summary: "
                f"{_plural(result.summary.get('regressions', 0), 'regression')}, "
                f"{_plural(result.summary.get('warnings', 0), 'warning')}, "
                f"{_plural(result.summary.get('unchanged', 0), 'unchanged check')}",
                file=stream,
            )

    if result.baseline_status == "MISSING":
        click.secho("result: BASELINE MISSING", fg="red", file=stream)
    elif result.baseline_status == "INCOMPARABLE":
        click.secho("result: INCOMPARABLE", fg="red", file=stream)
    elif result.recorded:
        if result.current_status == "FAIL":
            click.secho(
                "result: BASELINE RECORDED (contains failing checks)",
                fg="yellow",
                file=stream,
            )
        else:
            click.secho("result: BASELINE RECORDED", fg="green", file=stream)
    elif result.regressions:
        click.secho("result: REGRESSION", fg="red", file=stream)
    elif result.current_status == "INFRA_UNAVAILABLE":
        click.secho(
            "result: INFRA_UNAVAILABLE (not treated as model drift)",
            fg="yellow",
            file=stream,
        )
    elif result.current_status == "FAIL":
        click.secho(
            "result: NO NEW REGRESSION (current checks still fail)",
            fg="yellow",
            file=stream,
        )
    elif result.warnings:
        click.secho("result: PASS with warnings", fg="yellow", file=stream)
    elif result.current_status == "SKIP":
        click.secho("result: SKIP", fg="bright_black", file=stream)
    else:
        click.secho("result: PASS", fg="green", file=stream)
