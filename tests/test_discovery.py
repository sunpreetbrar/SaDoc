from __future__ import annotations

from pathlib import Path

import pytest

from sarvam_doctor.discovery import (
    DEFAULT_EXCLUDED,
    DiscoveryError,
    discover_python_files,
)


def _write(path: Path, text: str = "x = 1\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_default_exclusions_are_pruned(tmp_path):
    _write(tmp_path / "app" / "bot.py")
    _write(tmp_path / "app" / "nested" / "helper.py")
    for excluded in DEFAULT_EXCLUDED:
        _write(tmp_path / excluded / "ignored.py")
    _write(tmp_path / "notes.txt")

    files = discover_python_files([tmp_path])

    assert files == [
        tmp_path / "app" / "bot.py",
        tmp_path / "app" / "nested" / "helper.py",
    ]


def test_custom_exclusions_are_applied(tmp_path):
    _write(tmp_path / "app" / "bot.py")
    _write(tmp_path / "generated" / "out.py")

    files = discover_python_files([tmp_path], DEFAULT_EXCLUDED | {"generated"})

    assert files == [tmp_path / "app" / "bot.py"]


def test_explicit_file_is_scanned(tmp_path):
    file_path = tmp_path / "single.py"
    _write(file_path)

    assert discover_python_files([file_path]) == [file_path]


def test_explicit_non_python_file_is_ignored(tmp_path):
    file_path = tmp_path / "notes.txt"
    _write(file_path)

    assert discover_python_files([file_path]) == []


def test_duplicate_paths_are_deduplicated(tmp_path):
    _write(tmp_path / "app" / "bot.py")

    files = discover_python_files([tmp_path, tmp_path / "app"])

    assert files == [tmp_path / "app" / "bot.py"]


def test_missing_path_raises(tmp_path):
    with pytest.raises(DiscoveryError):
        discover_python_files([tmp_path / "missing"])
