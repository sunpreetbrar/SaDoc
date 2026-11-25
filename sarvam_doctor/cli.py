"""Command-line interface."""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stdout
from pathlib import Path

import click

from . import __version__
from .canary.baseline import BaselineError
from .canary.report import format_canary_json, format_canary_text
from .canary.runner import (
    CanaryUsageError,
    resolve_baseline_path,
    run_canary,
)
from .config import ConfigError, load_config
from .discovery import DEFAULT_EXCLUDED, DiscoveryError, discover_python_files
from .engine import scan_files
from .introspection import PipecatInfo
from .probe.errors import redact_secrets
from .probe.manifest import (
    ManifestError,
    ProbeUsageError,
    load_probe_manifest,
)
from .probe.report import format_probe_json, format_probe_text
from .probe.runner import (
    ProbeInputError,
    create_environment,
    create_runtime,
    parse_service_selection,
    resolve_api_key,
    run_probe,
)
from .report import format_json, format_text

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2
EXIT_INTERNAL = 3


def _fail(message: str) -> None:
    click.secho(f"error: {message}", fg="red", err=True)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(version=__version__, prog_name="sarvam-doctor")
def cli() -> None:
    """Static checks for Sarvam + Pipecat voice agents."""


@cli.command()
@click.argument(
    "paths",
    nargs=-1,
    type=click.Path(path_type=Path),
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"], case_sensitive=False),
    default="text",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--config",
    "config_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Path to sarvam-doctor.toml (defaults to ./sarvam-doctor.toml).",
)
def lint(paths: tuple[Path, ...], output_format: str, config_path: Path | None) -> None:
    """Lint Python sources for common Sarvam + Pipecat configuration mistakes.

    PATH arguments override scan paths from the configuration file. With no
    arguments and no configuration, the current directory is scanned.
    """
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        _fail(str(exc))
        raise SystemExit(EXIT_USAGE)

    scan_paths: list[Path]
    if paths:
        scan_paths = [Path(path).expanduser() for path in paths]
    elif config.paths:
        scan_paths = [
            (config.base_dir / path).expanduser() for path in config.paths
        ]
    else:
        scan_paths = [Path.cwd()]

    excludes = config.excludes(DEFAULT_EXCLUDED)

    try:
        files = discover_python_files(scan_paths, excludes)
    except DiscoveryError as exc:
        _fail(str(exc))
        raise SystemExit(EXIT_USAGE)

    result = scan_files(
        files,
        PipecatInfo(),
        root=Path.cwd(),
        config_pipecat_version=config.pipecat_version,
    )

    if result.read_errors:
        for error in result.read_errors:
            _fail(error)
        raise SystemExit(EXIT_USAGE)

    if output_format.lower() == "json":
        click.echo(format_json(result))
    else:
        format_text(result)

    if result.parse_issues:
        raise SystemExit(EXIT_USAGE)
    raise SystemExit(EXIT_FINDINGS if result.has_errors() else EXIT_OK)


@cli.command()
@click.option(
    "--config",
    "config_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Required probe manifest (defaults to ./sarvam-doctor.toml).",
)
@click.option(
    "--only",
    "only_services",
    default=None,
    help="Comma-separated services to select: stt,tts,llm.",
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"], case_sensitive=False),
    default="text",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--output",
    "output_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Write the report to this file instead of standard output.",
)
@click.option(
    "--dotenv",
    is_flag=True,
    help="Explicitly allow reading SARVAM_API_KEY from ./.env.",
)
def probe(
    config_path: Path | None,
    only_services: str | None,
    output_format: str,
    output_path: Path | None,
    dotenv: bool,
) -> None:
    """Run live Sarvam checks through the declared Pipecat services.

    This command makes real network requests and may consume Sarvam credits.
    It is deliberately separate from ``lint`` and ordinary unit tests.
    """
    try:
        manifest = load_probe_manifest(config_path)
        selected = parse_service_selection(
            only_services, manifest.enabled_services()
        )
        api_key = resolve_api_key(dotenv=dotenv)
        # Third-party Pipecat components may print diagnostics directly to
        # stdout. Keep stdout reserved for the requested report format.
        with redirect_stdout(sys.stderr):
            report = run_probe(
                manifest,
                selected,
                api_key=api_key,
                environment=create_environment(),
                runtime=create_runtime(),
            )
        if output_format.lower() == "json":
            rendered = format_probe_json(report)
        else:
            buffer = io.StringIO()
            format_probe_text(report, stream=buffer)
            rendered = buffer.getvalue()

        if output_path is not None:
            try:
                output_path.expanduser().write_text(rendered + "\n", encoding="utf-8")
            except OSError as exc:
                _fail(f"cannot write report to {output_path}: {exc}")
                raise SystemExit(EXIT_USAGE)
        else:
            click.echo(rendered)
        if report.provider_checks_incomplete():
            raise SystemExit(EXIT_USAGE)
        raise SystemExit(EXIT_FINDINGS if report.has_failures() else EXIT_OK)
    except (ManifestError, ProbeUsageError, ProbeInputError) as exc:
        _fail(str(exc))
        raise SystemExit(EXIT_USAGE)
    except Exception as exc:
        key = locals().get("api_key")
        _fail(f"internal probe error: {redact_secrets(str(exc), key)}")
        raise SystemExit(EXIT_INTERNAL)


@cli.command()
@click.option(
    "--config",
    "config_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Required probe manifest (defaults to ./sarvam-doctor.toml).",
)
@click.option(
    "--baseline",
    "baseline_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help=(
        "Baseline JSON path. Relative paths resolve from the manifest "
        "directory (default: .sarvam-doctor/baseline.json)."
    ),
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"], case_sensitive=False),
    default="text",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--output",
    "output_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Write the report to this file instead of standard output.",
)
@click.option(
    "--record-baseline",
    is_flag=True,
    help=(
        "Run the checks and save them as the baseline. Existing baselines are "
        "never overwritten without confirmation."
    ),
)
@click.option(
    "--yes",
    "assume_yes",
    is_flag=True,
    help="Confirm baseline overwrite in a non-interactive environment.",
)
@click.option(
    "--dotenv",
    is_flag=True,
    help="Explicitly allow reading SARVAM_API_KEY from ./.env.",
)
def canary(
    config_path: Path | None,
    baseline_path: Path | None,
    output_format: str,
    output_path: Path | None,
    record_baseline: bool,
    assume_yes: bool,
    dotenv: bool,
) -> None:
    """Run a small, stable set of live checks and compare with a baseline.

    This command makes real network requests and may consume Sarvam credits.
    It reuses the ``probe`` adapters and only runs services enabled in the
    manifest. ``--record-baseline`` is the only operation that writes a
    baseline.
    """
    api_key = None
    try:
        manifest = load_probe_manifest(config_path)
        resolved_baseline = resolve_baseline_path(manifest, baseline_path)
        api_key = resolve_api_key(dotenv=dotenv)
        result = run_canary(
            manifest,
            baseline_path=resolved_baseline,
            record_baseline=record_baseline,
            api_key=api_key,
            assume_yes=assume_yes,
        )

        if output_format.lower() == "json":
            rendered = format_canary_json(result)
        else:
            buffer = io.StringIO()
            format_canary_text(result, stream=buffer)
            rendered = buffer.getvalue()

        if output_path is not None:
            try:
                output_path.expanduser().write_text(
                    rendered + "\n", encoding="utf-8"
                )
            except OSError as exc:
                _fail(f"cannot write report to {output_path}: {exc}")
                raise SystemExit(EXIT_USAGE)
        else:
            click.echo(rendered)

        if result.baseline_status in {"MISSING", "INCOMPARABLE"}:
            raise SystemExit(EXIT_USAGE)
        raise SystemExit(EXIT_FINDINGS if result.has_regressions() else EXIT_OK)
    except (
        ManifestError,
        ProbeUsageError,
        ProbeInputError,
        BaselineError,
        CanaryUsageError,
    ) as exc:
        _fail(str(exc))
        raise SystemExit(EXIT_USAGE)
    except Exception as exc:
        _fail(f"internal canary error: {redact_secrets(str(exc), api_key)}")
        raise SystemExit(EXIT_INTERNAL)


def main() -> None:
    """Console-script entry point."""
    cli(prog_name="sarvam-doctor")


if __name__ == "__main__":  # pragma: no cover
    sys.exit(cli(prog_name="sarvam-doctor"))
