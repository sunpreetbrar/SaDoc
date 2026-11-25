"""Validation of the STT smoke-test audio fixture."""

from __future__ import annotations

import hashlib
import wave
from dataclasses import dataclass
from pathlib import Path

MAX_FIXTURE_BYTES = 10 * 1024 * 1024
MAX_FIXTURE_SECONDS = 30.0


class MissingInputError(Exception):
    """Raised when a required local input (file, key, manifest) is missing."""


class AudioFixtureError(Exception):
    """Raised when a fixture exists but is not a usable PCM WAV file."""


@dataclass(frozen=True)
class AudioFixture:
    path: Path
    sample_rate: int
    channels: int
    sample_width: int
    frames: int
    duration_ms: int
    pcm: bytes
    sha256: str

    @property
    def size_bytes(self) -> int:
        return len(self.pcm)


def load_audio_fixture(
    path: Path,
    expected_sample_rate: int,
    *,
    max_seconds: float = MAX_FIXTURE_SECONDS,
) -> AudioFixture:
    """Read and validate a mono 16-bit PCM WAV fixture.

    A missing or unreadable file raises :class:`MissingInputError` (exit code
    2). A file that exists but has the wrong shape raises
    :class:`AudioFixtureError` (a failing ``local_config`` check).
    """

    path = path.expanduser()
    if not path.is_file():
        raise MissingInputError(f"audio fixture not found: {path}")

    try:
        size = path.stat().st_size
    except OSError as exc:
        raise MissingInputError(f"cannot read audio fixture {path}: {exc}") from exc

    if size <= 0:
        raise AudioFixtureError(f"audio fixture is empty: {path}")
    if size > MAX_FIXTURE_BYTES:
        raise AudioFixtureError(
            f"audio fixture is larger than {MAX_FIXTURE_BYTES // (1024 * 1024)} MB: {path}"
        )

    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise MissingInputError(f"cannot read audio fixture {path}: {exc}") from exc

    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            frames = handle.getnframes()
            compression = handle.getcomptype()
            pcm = handle.readframes(frames)
    except (wave.Error, EOFError) as exc:
        raise AudioFixtureError(f"audio fixture is not a readable WAV file: {exc}") from exc
    except OSError as exc:
        raise MissingInputError(f"cannot read audio fixture {path}: {exc}") from exc

    if compression != "NONE":
        raise AudioFixtureError(
            f"audio fixture must be uncompressed PCM, not {compression!r}"
        )
    if channels != 1:
        raise AudioFixtureError(
            f"audio fixture must be mono (1 channel), got {channels}"
        )
    if sample_width != 2:
        raise AudioFixtureError(
            f"audio fixture must be 16-bit PCM, got {sample_width * 8}-bit"
        )
    if sample_rate != expected_sample_rate:
        raise AudioFixtureError(
            "audio fixture sample rate "
            f"({sample_rate} Hz) does not match the configured rate "
            f"({expected_sample_rate} Hz)"
        )
    if frames <= 0:
        raise AudioFixtureError("audio fixture contains no audio frames")

    expected_bytes = frames * channels * sample_width
    if len(pcm) != expected_bytes:
        raise AudioFixtureError(
            "audio fixture data is truncated or malformed "
            f"({len(pcm)} bytes for {frames} frames)"
        )

    duration_s = frames / float(sample_rate)
    if duration_s > max_seconds:
        raise AudioFixtureError(
            f"audio fixture is longer than {max_seconds:g} seconds "
            f"({duration_s:.1f}s); use a short, non-sensitive recording"
        )

    return AudioFixture(
        path=path,
        sample_rate=sample_rate,
        channels=channels,
        sample_width=sample_width,
        frames=frames,
        duration_ms=int(round(duration_s * 1000)),
        pcm=pcm,
        sha256=hashlib.sha256(raw).hexdigest(),
    )
