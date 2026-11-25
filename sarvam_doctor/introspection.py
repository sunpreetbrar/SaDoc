"""Safe inspection of the installed Pipecat package.

Only Pipecat itself is imported. Application source files are never imported.
If Pipecat is absent, every lookup returns ``None`` and the rules fall back to
AST-only checks or ``SKIP``.
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.metadata
import inspect
import re
from typing import Any

SERVICE_MODULES: dict[str, tuple[str, ...]] = {
    "SarvamRealtimeSTTService": (
        "pipecat.services.sarvam.stt",
        "pipecat.services.sarvam",
    ),
    "SarvamSTTService": (
        "pipecat.services.sarvam.stt",
        "pipecat.services.sarvam",
    ),
    "SarvamTTSService": (
        "pipecat.services.sarvam.tts",
        "pipecat.services.sarvam",
    ),
    "SarvamLLMService": (
        "pipecat.services.sarvam.llm",
        "pipecat.services.sarvam",
    ),
}

_UNSET = object()


def version_tuple(version: str | None) -> tuple[int, ...] | None:
    """Parse the numeric prefix of a version string."""
    if not version:
        return None
    parts: list[int] = []
    for chunk in re.split(r"[.\-+]", version.strip()):
        match = re.match(r"(\d+)", chunk)
        if not match:
            break
        parts.append(int(match.group(1)))
    return tuple(parts) if parts else None


def version_at_least(
    version: tuple[int, ...] | None, target: tuple[int, ...]
) -> bool:
    if version is None:
        return False
    width = max(len(version), len(target))
    left = version + (0,) * (width - len(version))
    right = target + (0,) * (width - len(target))
    return left >= right


def _distribution_version() -> str | None:
    for name in ("pipecat-ai", "pipecat"):
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        except Exception:  # pragma: no cover - defensive
            continue
    return None


def _settings_field_names(settings_cls: type[Any]) -> frozenset[str] | None:
    if dataclasses.is_dataclass(settings_cls):
        return frozenset(field.name for field in dataclasses.fields(settings_cls))

    model_fields = getattr(settings_cls, "model_fields", None)
    if isinstance(model_fields, dict):
        return frozenset(model_fields)

    annotations = getattr(settings_cls, "__annotations__", None)
    if isinstance(annotations, dict) and annotations:
        return frozenset(annotations)

    return None


class PipecatInfo:
    """Lazily introspects the installed Pipecat release."""

    def __init__(self) -> None:
        self._version: str | None | object = _UNSET
        self._classes: dict[str, type[Any] | None] = {}
        self._ctor: dict[str, frozenset[str] | None] = {}
        self._settings: dict[str, frozenset[str] | None] = {}
        self._var_keyword: dict[str, bool | None] = {}

    @property
    def version(self) -> str | None:
        if self._version is _UNSET:
            self._version = _distribution_version()
        return self._version  # type: ignore[return-value]

    @property
    def installed(self) -> bool:
        return self.version is not None

    def _load_class(self, service: str) -> type[Any] | None:
        if service in self._classes:
            return self._classes[service]
        cls: type[Any] | None = None
        for module_name in SERVICE_MODULES.get(service, ()):
            try:
                module = importlib.import_module(module_name)
            except Exception:
                continue
            candidate = getattr(module, service, None)
            if isinstance(candidate, type):
                cls = candidate
                break
        self._classes[service] = cls
        return cls

    def class_available(self, service: str) -> bool:
        """Whether the installed Pipecat exposes the requested service."""
        return self._load_class(service) is not None

    def ctor_params(self, service: str) -> frozenset[str] | None:
        if service in self._ctor:
            return self._ctor[service]
        cls = self._load_class(service)
        params: frozenset[str] | None = None
        if cls is not None:
            try:
                signature = inspect.signature(cls.__init__)
            except (TypeError, ValueError):
                signature = None
            if signature is not None:
                params = frozenset(
                    name
                    for name, parameter in signature.parameters.items()
                    if name != "self"
                    and parameter.kind
                    not in (
                        inspect.Parameter.VAR_POSITIONAL,
                        inspect.Parameter.VAR_KEYWORD,
                    )
                )
        self._ctor[service] = params
        return params

    def settings_fields(self, service: str) -> frozenset[str] | None:
        if service in self._settings:
            return self._settings[service]
        cls = self._load_class(service)
        fields: frozenset[str] | None = None
        if cls is not None:
            settings_cls = getattr(cls, "Settings", None)
            if isinstance(settings_cls, type):
                fields = _settings_field_names(settings_cls)
        self._settings[service] = fields
        return fields

    def has_var_keyword(self, service: str) -> bool | None:
        if service in self._var_keyword:
            return self._var_keyword[service]
        cls = self._load_class(service)
        result: bool | None = None
        if cls is not None:
            try:
                signature = inspect.signature(cls.__init__)
            except (TypeError, ValueError):
                signature = None
            if signature is not None:
                result = any(
                    parameter.kind == inspect.Parameter.VAR_KEYWORD
                    for parameter in signature.parameters.values()
                )
        self._var_keyword[service] = result
        return result
