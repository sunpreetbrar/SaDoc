"""Detection and preparation of the installed Pipecat services."""

from __future__ import annotations

import importlib
import inspect
from dataclasses import dataclass, field
from typing import Any

from ..introspection import (
    SERVICE_MODULES,
    PipecatInfo,
    _settings_field_names,
)


class DependencyUnavailable(Exception):
    """A dependency is missing, so the transport check must be skipped."""


class DependencyError(Exception):
    """A dependency is present but the declared configuration is unsupported."""


@dataclass
class PreparedService:
    service: str
    service_class: type[Any]
    settings: Any | None = None
    leftover: dict[str, object] = field(default_factory=dict)
    version: str | None = None
    settings_values: dict[str, object] = field(default_factory=dict)


class PipecatEnvironment:
    """Lazily imports Pipecat and validates service constructor/settings."""

    def __init__(self, info: PipecatInfo | None = None) -> None:
        self._info = info or PipecatInfo()

    @property
    def version(self) -> str | None:
        return self._info.version

    @property
    def installed(self) -> bool:
        return self.version is not None

    def _load_class(self, service: str) -> type[Any]:
        if not self.installed:
            raise DependencyUnavailable(
                "Pipecat is not installed, so the transport check cannot run. "
                "Install `pipecat-ai[sarvam]` in the project environment."
            )

        last_error: Exception | None = None
        for module_name in SERVICE_MODULES.get(service, ()):
            try:
                module = importlib.import_module(module_name)
            except ModuleNotFoundError as exc:
                name = exc.name or ""
                if name == "pipecat":
                    raise DependencyUnavailable(
                        "Pipecat package metadata is present but `pipecat` cannot "
                        "be imported. Reinstall `pipecat-ai[sarvam]`."
                    ) from exc
                if "sarvam" in name and name != module_name:
                    raise DependencyUnavailable(
                        "Pipecat is installed but the Sarvam extra is missing. "
                        "Install `pipecat-ai[sarvam]`."
                    ) from exc
                last_error = exc
                continue
            except ImportError as exc:
                raise DependencyUnavailable(
                    "Pipecat is installed but a Sarvam service dependency could "
                    f"not be imported: {exc}. Install `pipecat-ai[sarvam]`."
                ) from exc
            except Exception as exc:  # pragma: no cover - defensive
                last_error = exc
                continue

            candidate = getattr(module, service, None)
            if isinstance(candidate, type):
                return candidate
            last_error = AttributeError(f"{module_name} has no {service}")

        if isinstance(last_error, ModuleNotFoundError):
            raise DependencyUnavailable(
                "The installed Pipecat version does not provide the Sarvam "
                f"service `{service}`. Install `pipecat-ai[sarvam]`."
            )
        raise DependencyError(
            f"Could not load `{service}` from the installed Pipecat package"
            + (f": {last_error}" if last_error else "")
        )

    @staticmethod
    def build_settings(
        settings_cls: type[Any], values: dict[str, object]
    ) -> tuple[Any, dict[str, object]]:
        fields = _settings_field_names(settings_cls)
        if fields is None:
            try:
                return settings_cls(**values), {}
            except Exception as exc:
                raise DependencyError(
                    "The installed service settings rejected the declared "
                    f"values: {exc}"
                ) from exc

        filtered = {key: value for key, value in values.items() if key in fields}
        leftover = {key: value for key, value in values.items() if key not in fields}
        try:
            settings = settings_cls(**filtered)
        except Exception as exc:
            raise DependencyError(
                "The installed service settings rejected the declared "
                f"values: {exc}"
            ) from exc
        return settings, leftover

    def prepare_service(
        self, service: str, values: dict[str, object]
    ) -> PreparedService:
        service_class = self._load_class(service)

        settings = None
        leftover: dict[str, object] = dict(values)
        settings_cls = getattr(service_class, "Settings", None)
        if isinstance(settings_cls, type):
            settings, leftover = self.build_settings(settings_cls, values)

        try:
            signature = inspect.signature(service_class.__init__)
        except (TypeError, ValueError) as exc:
            raise DependencyError(
                f"Cannot inspect `{service}` constructor: {exc}"
            ) from exc

        parameters = signature.parameters
        accepts_kwargs = any(
            parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        )
        if "api_key" not in parameters and not accepts_kwargs:
            raise DependencyError(
                f"`{service}` constructor does not accept `api_key`; the "
                "installed Pipecat version is unsupported."
            )
        if settings is not None and "settings" not in parameters and not accepts_kwargs:
            raise DependencyError(
                f"`{service}` constructor does not accept `settings=`; the "
                "installed Pipecat version is unsupported."
            )

        # Older Pipecat releases named the TTS voice argument ``voice_id``.
        if (
            "voice" in leftover
            and "voice" not in parameters
            and "voice_id" in parameters
        ):
            leftover["voice_id"] = leftover.pop("voice")

        return PreparedService(
            service=service,
            service_class=service_class,
            settings=settings,
            leftover=leftover,
            version=self.version,
            settings_values=dict(values),
        )
