from __future__ import annotations

from pathlib import Path

from sarvam_doctor.engine import scan_files

from .conftest import FakePipecat, lint_source


def test_source_files_are_never_imported_or_executed(tmp_path):
    marker = tmp_path / "executed.txt"
    source = f"""
from pathlib import Path

Path({str(marker)!r}).write_text("executed")
raise RuntimeError("this module must never be imported")
"""

    result = lint_source(tmp_path, source)

    assert result.files_scanned == 1
    assert not marker.exists()
    assert result.read_errors == []


def test_scan_does_not_create_bytecode_for_scanned_files(tmp_path):
    lint_source(
        tmp_path,
        """
from pipecat.services.sarvam import SarvamLLMService

service = SarvamLLMService(api_key="key", model="sarvam-30b")
""",
    )

    assert not (tmp_path / "__pycache__").exists()


def test_syntax_errors_are_reported_not_raised(tmp_path):
    path = tmp_path / "broken.py"
    path.write_text("def broken(:\n    pass\n", encoding="utf-8")

    result = scan_files([path], FakePipecat(), root=tmp_path)

    assert result.files_scanned == 0
    assert len(result.parse_issues) == 1
    assert result.parse_issues[0].file == "broken.py"
    assert result.parse_issues[0].line == 1


def test_unreadable_file_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "bot.py"
    path.write_text("x = 1\n", encoding="utf-8")

    def fail_read(self, *args, **kwargs):
        raise OSError("denied")

    monkeypatch.setattr(Path, "read_text", fail_read)

    result = scan_files([path], FakePipecat(), root=tmp_path)

    assert result.files_scanned == 0
    assert result.read_errors
