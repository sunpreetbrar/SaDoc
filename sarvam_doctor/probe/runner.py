"""Orchestration for the ``probe`` command.

The runner keeps all policy in one place: API-key resolution, service
selection, adapter dispatch, report assembly, and the distinction between a
missing local input (exit code 2) and an internal failure (exit code 3).
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from .adapters import (
    LLMAdapter,
    ProbeEnvironment,
    ProbeRuntime,
    STTAdapter,
    TTSAdapter,
)
from .audio import MissingInputError
from .environment import PipecatEnvironment
from .errors import redact_secrets
from .harness import PipecatRuntime
from .manifest import (
    LLMSection,
    ProbeManifest,
    ProbeUsageError,
    STTSection,
    TTSSection,
)
from .models import ProbeCheck, ProbeReport, ProbeScope, ProbeStatus

SERVICE_ORDER = ("stt", "tts", "llm")
DOTENV_FILENAME = ".env"


class ProbeInputError(Exception):
    """A required local input is missing or unusable (exit code 2)."""


def create_environment() -> PipecatEnvironment:
    """Create the Pipecat introspection adapter for a live probe."""

    return PipecatEnvironment()


def create_runtime() -> PipecatRuntime:
    """Create the live Pipecat harness for a probe."""

    return PipecatRuntime()


def parse_service_selection(
    only: str | None, enabled: Sequence[str]
) -> list[str]:
    """Resolve ``--only`` into an ordered, de-duplicated service list.

    Disabled services are deliberately kept in the result: selecting one with
    ``--only`` produces an explicit ``SKIP`` check rather than a usage error.
    """

    if only is None:
        return list(enabled)

    tokens = [token.strip().lower() for token in only.split(",") if token.strip()]
    if not tokens:
        raise ProbeUsageError(
            "`--only` must name at least one service: stt, tts, or llm"
        )

    unknown = [token for token in tokens if token not in SERVICE_ORDER]
    if unknown:
        names = ", ".join(unknown)
        raise ProbeUsageError(
            f"unknown service(s) in `--only`: {names}; choose from stt, tts, llm"
        )

    selected: list[str] = []
    for token in tokens:
        if token not in selected:
            selected.append(token)
    return selected


def _read_dotenv(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProbeInputError(f"cannot read dotenv file {path}: {exc}") from exc

    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        else:
            # Strip an unquoted trailing comment.
            marker = value.find(" #")
            if marker != -1:
                value = value[:marker].rstrip()
        values[key] = value
    return values


def resolve_api_key(
    *,
    dotenv: bool = False,
    environ: Mapping[str, str] | None = None,
    dotenv_path: Path | None = None,
) -> str:
    """Return ``SARVAM_API_KEY`` without ever echoing its value.

    The key comes from the process environment. A local ``.env`` file is read
    only when the caller explicitly enables dotenv support.
    """

    source = os.environ if environ is None else environ
    key = (source.get("SARVAM_API_KEY") or "").strip()
    if key:
        return key

    if dotenv:
        path = dotenv_path or (Path.cwd() / DOTENV_FILENAME)
        if path.is_file():
            values = _read_dotenv(path)
            key = (values.get("SARVAM_API_KEY") or "").strip()
            if key:
                return key
            raise ProbeInputError(
                f"SARVAM_API_KEY is not set in {path}. Add it to the file or "
                "export it in the environment."
            )
        raise ProbeInputError(
            f"SARVAM_API_KEY is not set and no dotenv file was found at {path}. "
            "Export the variable or create the file."
        )

    raise ProbeInputError(
        "SARVAM_API_KEY is not set. Export it in the environment, or pass "
        "`--dotenv` to read it from ./.env. The key is never accepted as a "
        "command-line argument."
    )


def _timestamp() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _disabled_check(service: str, model: str | None) -> ProbeCheck:
    return ProbeCheck(
        check_id=f"{service}.selection",
        service=service,
        status=ProbeStatus.SKIP,
        scope=ProbeScope.LOCAL_CONFIG,
        model=model,
        duration_ms=0,
        message=(
            f"`{service}` was selected with `--only` but is disabled in the "
            "manifest, so no live check was run."
        ),
        remediation=(
            f"Set `[{service}].enabled = true` in sarvam-doctor.toml if this "
            "service should be probed."
        ),
    )


def _adapter_for(
    service: str,
    environment: ProbeEnvironment,
    runtime: ProbeRuntime,
) -> STTAdapter | TTSAdapter | LLMAdapter:
    if service == "stt":
        return STTAdapter(environment, runtime)
    if service == "tts":
        return TTSAdapter(environment, runtime)
    return LLMAdapter(environment, runtime)


def run_probe(
    manifest: ProbeManifest,
    services: Sequence[str],
    *,
    api_key: str,
    environment: ProbeEnvironment | None = None,
    runtime: ProbeRuntime | None = None,
) -> ProbeReport:
    """Run the selected checks and return a complete report.

    ``MissingInputError`` is converted into :class:`ProbeInputError` so the CLI
    can exit with code 2. Unexpected failures are allowed to propagate and are
    treated as internal tool failures (exit code 3) by the CLI.
    """

    requested = list(services)
    if not requested:
        raise ProbeInputError(
            "no services are enabled in the manifest; enable at least one of "
            "`[stt]`, `[tts]`, or `[llm]`."
        )

    env = environment or create_environment()
    live_runtime = runtime or create_runtime()

    sections: dict[str, STTSection | TTSSection | LLMSection] = {
        "stt": manifest.stt,
        "tts": manifest.tts,
        "llm": manifest.llm,
    }

    checks: list[ProbeCheck] = []
    for service in requested:
        section = sections[service]
        if not section.enabled:
            checks.append(_disabled_check(service, section.model))
            continue
        adapter = _adapter_for(service, env, live_runtime)
        try:
            checks.extend(adapter.run(section, api_key))
        except MissingInputError as exc:
            raise ProbeInputError(
                redact_secrets(str(exc), api_key)
            ) from exc

    return ProbeReport(
        checks=checks,
        manifest_summary=manifest.to_summary(),
        selected_services=requested,
        pipecat_version=env.version,
        pipecat_installed=env.installed,
        timestamp=_timestamp(),
        tool_version=__version__,
    )
