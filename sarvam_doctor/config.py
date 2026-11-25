"""Optional ``sarvam-doctor.toml`` project configuration."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_FILENAME = "sarvam-doctor.toml"


class ConfigError(Exception):
    """Raised for missing, unreadable, or invalid configuration."""


@dataclass
class Config:
    paths: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    project_name: str | None = None
    pipecat_version: str | None = None
    base_dir: Path = field(default_factory=Path.cwd)

    def excludes(self, defaults: frozenset[str]) -> frozenset[str]:
        return frozenset(defaults | set(self.exclude))


def _string_list(value: object, key: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(
        isinstance(item, str) for item in value
    ):
        raise ConfigError(f"`{key}` must be a list of strings")
    return list(value)


def load_config(path: Path | None = None) -> Config:
    """Load configuration.

    With no explicit ``path``, ``sarvam-doctor.toml`` in the current directory is
    used when present; otherwise an empty configuration is returned.
    """
    if path is None:
        candidate = Path.cwd() / CONFIG_FILENAME
        if not candidate.is_file():
            return Config()
        path = candidate
    else:
        path = path.expanduser()
        if not path.is_file():
            raise ConfigError(f"config file not found: {path}")

    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc

    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError(f"invalid configuration in {path}")

    scan = data.get("scan", {})
    if not isinstance(scan, dict):
        raise ConfigError("`scan` must be a table")
    project = data.get("project", {})
    if not isinstance(project, dict):
        raise ConfigError("`project` must be a table")

    project_name = project.get("name")
    if project_name is not None and not isinstance(project_name, str):
        raise ConfigError("`project.name` must be a string")

    pipecat_version = project.get("pipecat_version")
    if pipecat_version is not None and not isinstance(pipecat_version, str):
        raise ConfigError("`project.pipecat_version` must be a string")

    return Config(
        paths=_string_list(scan.get("paths"), "scan.paths"),
        exclude=_string_list(scan.get("exclude"), "scan.exclude"),
        project_name=project_name,
        pipecat_version=pipecat_version,
        base_dir=path.parent,
    )
