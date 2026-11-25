"""Python file discovery with the documented default exclusions."""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_EXCLUDED = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "build",
        "dist",
        ".tox",
        "__pycache__",
    }
)


class DiscoveryError(Exception):
    """Raised when a requested path cannot be scanned."""


def _raise_walk_error(error: OSError) -> None:
    raise error


def discover_python_files(
    paths: list[Path | str],
    excludes: frozenset[str] | set[str] = DEFAULT_EXCLUDED,
) -> list[Path]:
    """Return deduplicated ``.py`` files under the requested paths.

    Directories are pruned by name using ``excludes``. Symlinks are not
    followed, which also prevents directory loops.
    """
    exclude_set = set(excludes)
    found: list[Path] = []

    for raw in paths:
        path = Path(raw).expanduser()
        if not path.exists():
            raise DiscoveryError(f"path does not exist: {path}")
        if path.is_file():
            if path.suffix == ".py":
                found.append(path)
            continue
        if not path.is_dir():
            raise DiscoveryError(f"not a file or directory: {path}")

        try:
            for dirpath, dirnames, filenames in os.walk(
                path, onerror=_raise_walk_error
            ):
                dirnames[:] = sorted(
                    name for name in dirnames if name not in exclude_set
                )
                for filename in sorted(filenames):
                    if filename.endswith(".py"):
                        found.append(Path(dirpath) / filename)
        except OSError as exc:
            raise DiscoveryError(f"cannot read {path}: {exc}") from exc

    seen: set[str] = set()
    unique: list[Path] = []
    for path in found:
        key = os.path.normcase(os.path.realpath(path))
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)

    unique.sort(key=lambda item: os.path.normcase(str(item)))
    return unique
