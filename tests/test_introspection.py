from __future__ import annotations

import dataclasses
import importlib.metadata
import sys
import types

import pytest

from sarvam_doctor.introspection import PipecatInfo, version_at_least, version_tuple


def test_version_tuple_parses_common_versions():
    assert version_tuple("1.13.0") == (1, 13, 0)
    assert version_tuple("2.0.0rc1") == (2, 0, 0)
    assert version_tuple("0.0.90") == (0, 0, 90)
    assert version_tuple(None) is None
    assert version_tuple("") is None


def test_version_at_least_pads_short_versions():
    assert version_at_least((2,), (2, 0))
    assert version_at_least((1, 13), (1, 13))
    assert not version_at_least((1, 12, 9), (1, 13))
    assert not version_at_least(None, (1, 13))


@pytest.fixture
def fake_pipecat_module(monkeypatch):
    @dataclasses.dataclass
    class Settings:
        voice: str = "anushka"
        pace: float = 1.0

    settings_cls = Settings

    class SarvamTTSService:
        Settings = settings_cls

        def __init__(self, *, api_key, settings=None, **kwargs):
            self.api_key = api_key

    module = types.ModuleType("pipecat.services.sarvam.tts")
    module.SarvamTTSService = SarvamTTSService

    for name in (
        "pipecat",
        "pipecat.services",
        "pipecat.services.sarvam",
        "pipecat.services.sarvam.tts",
    ):
        monkeypatch.setitem(sys.modules, name, module if name.endswith("tts") else types.ModuleType(name))
    sys.modules["pipecat.services.sarvam"].SarvamTTSService = SarvamTTSService

    def version(name: str) -> str:
        if name == "pipecat-ai":
            return "1.14.0"
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(
        "sarvam_doctor.introspection.importlib.metadata.version", version
    )
    return SarvamTTSService


def test_pipecat_info_introspects_installed_class(fake_pipecat_module):
    info = PipecatInfo()

    assert info.version == "1.14.0"
    assert info.installed
    assert info.ctor_params("SarvamTTSService") == frozenset({"api_key", "settings"})
    assert info.has_var_keyword("SarvamTTSService") is True
    assert info.settings_fields("SarvamTTSService") == frozenset({"voice", "pace"})
    assert info.class_available("SarvamTTSService")


def test_pipecat_info_returns_none_when_not_installed(monkeypatch):
    def missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    def unimportable(name: str):
        raise ImportError(name)

    monkeypatch.setattr(
        "sarvam_doctor.introspection.importlib.metadata.version", missing
    )
    monkeypatch.setattr(
        "sarvam_doctor.introspection.importlib.import_module", unimportable
    )

    info = PipecatInfo()

    assert info.version is None
    assert not info.installed
    assert info.ctor_params("SarvamTTSService") is None
    assert info.has_var_keyword("SarvamTTSService") is None
    assert info.settings_fields("SarvamTTSService") is None
