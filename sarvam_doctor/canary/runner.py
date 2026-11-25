"""Orchestration for ``canary``.

The runner deliberately reuses :func:`sarvam_doctor.probe.runner.run_probe`
and the probe adapters. It only adds repeated sampling, baseline storage, and
comparison; it never implements a second set of API requests.
"""

from __future__ import annotations

import statistics
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import click

from ..probe.manifest import ProbeManifest
from ..probe.models import ProbeCheck, ProbeReport, ProbeStatus
from ..probe.runner import (
    create_environment,
    create_runtime,
    run_probe,
)
from .baseline import (
    BaselineMissingError,
    build_baseline,
    load_baseline,
    save_baseline,
)
from .compare import (
    CanaryResult,
    compare_snapshots,
    incomparable_reasons,
    missing_baseline_result,
    preflight_snapshot,
    recorded_result,
    snapshot_from_baseline,
    snapshot_from_report,
)

_STATUS_PRIORITY = {
    ProbeStatus.SKIP: 0,
    ProbeStatus.PASS: 1,
    ProbeStatus.WARN: 2,
    ProbeStatus.FAIL: 3,
}


class CanaryUsageError(Exception):
    """Raised for an unsafe or invalid canary operation (exit code 2)."""


def _is_interactive() -> bool:
    try:
        return sys.stdin.isatty()
    except Exception:  # pragma: no cover - defensive
        return False


def ensure_overwrite_allowed(path: Path, *, assume_yes: bool) -> None:
    """Never overwrite an existing baseline without an explicit decision."""

    if assume_yes or not path.exists():
        return
    if not _is_interactive():
        raise CanaryUsageError(
            f"baseline already exists: {path}. Pass `--yes` to overwrite it "
            "in a non-interactive environment."
        )
    if not click.confirm(
        f"Baseline already exists at {path}. Overwrite it?",
        default=False,
    ):
        raise CanaryUsageError("baseline was not overwritten.")


def resolve_baseline_path(
    manifest: ProbeManifest,
    override: Path | None = None,
) -> Path:
    """Resolve the baseline path relative to the manifest directory."""

    raw = override if override is not None else Path(manifest.canary.baseline)
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = manifest.base_dir / path
    return path


def _median_metrics(
    group: Sequence[ProbeCheck],
    representative: ProbeCheck,
) -> dict[str, object]:
    keys: set[str] = set()
    for check in group:
        keys.update(check.metrics)

    metrics: dict[str, object] = {}
    for key in keys:
        values = [check.metrics[key] for check in group if key in check.metrics]
        if values and all(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            for value in values
        ):
            metrics[key] = statistics.median(values)
        elif key in representative.metrics:
            metrics[key] = representative.metrics[key]
        elif values:
            metrics[key] = values[0]
    return metrics


def aggregate_checks(
    runs: Sequence[Sequence[ProbeCheck]],
) -> list[ProbeCheck]:
    """Aggregate repeated probe runs by check ID.

    The worst status wins (so one failed sample cannot hide behind a pass),
    while latency and numeric metrics use the median.
    """

    order: list[str] = []
    groups: dict[str, list[ProbeCheck]] = {}
    for run in runs:
        for check in run:
            if check.check_id not in groups:
                order.append(check.check_id)
                groups[check.check_id] = []
            groups[check.check_id].append(check)

    aggregated: list[ProbeCheck] = []
    for check_id in order:
        group = groups[check_id]
        representative = max(
            group,
            key=lambda check: _STATUS_PRIORITY[check.status],
        )
        durations = [
            check.duration_ms
            for check in group
            if check.duration_ms is not None
        ]
        duration = int(round(statistics.median(durations))) if durations else None
        aggregated.append(
            replace(
                representative,
                duration_ms=duration,
                metrics=_median_metrics(group, representative),
            )
        )
    return aggregated


def aggregate_reports(reports: Sequence[ProbeReport]) -> ProbeReport:
    if not reports:
        raise CanaryUsageError("no probe runs were available to aggregate")
    first = reports[0]
    return replace(
        first,
        checks=aggregate_checks([report.checks for report in reports]),
    )


def _run_probe_repeated(
    manifest: ProbeManifest,
    *,
    api_key: str,
    environment: Any,
    runtime: Any,
    repetitions: int,
) -> ProbeReport:
    services = manifest.enabled_services()
    reports = [
        run_probe(
            manifest,
            services,
            api_key=api_key,
            environment=environment,
            runtime=runtime,
        )
        for _ in range(repetitions)
    ]
    return aggregate_reports(reports)


def run_canary(
    manifest: ProbeManifest,
    *,
    baseline_path: Path,
    record_baseline: bool,
    api_key: str,
    environment: Any | None = None,
    runtime: Any | None = None,
    assume_yes: bool = False,
) -> CanaryResult:
    """Record or compare a canary baseline.

    Live network calls happen only in this function, and only after the
    baseline has been validated as comparable (or after an explicit record).
    """

    env = environment or create_environment()
    repetitions = manifest.canary.repetitions

    if record_baseline:
        ensure_overwrite_allowed(baseline_path, assume_yes=assume_yes)
        report = _run_probe_repeated(
            manifest,
            api_key=api_key,
            environment=env,
            runtime=runtime or create_runtime(),
            repetitions=repetitions,
        )
        data = build_baseline(
            manifest,
            report,
            repetitions=repetitions,
            api_key=api_key,
        )
        save_baseline(baseline_path, data)
        current = snapshot_from_report(manifest, report, api_key=api_key)
        return recorded_result(str(baseline_path), data, current)

    try:
        baseline = load_baseline(baseline_path)
    except BaselineMissingError:
        current = preflight_snapshot(manifest, env)
        return missing_baseline_result(
            str(baseline_path), current, manifest.canary
        )

    baseline_snapshot = snapshot_from_baseline(baseline)
    current_preflight = preflight_snapshot(manifest, env)
    if incomparable_reasons(baseline_snapshot, current_preflight):
        # Do not spend API credits on a comparison that cannot be trusted.
        return compare_snapshots(
            baseline_snapshot,
            current_preflight,
            manifest.canary,
            baseline_path=str(baseline_path),
            api_key=api_key,
        )

    report = _run_probe_repeated(
        manifest,
        api_key=api_key,
        environment=env,
        runtime=runtime or create_runtime(),
        repetitions=repetitions,
    )
    current = snapshot_from_report(manifest, report, api_key=api_key)
    return compare_snapshots(
        baseline_snapshot,
        current,
        manifest.canary,
        baseline_path=str(baseline_path),
        api_key=api_key,
    )
