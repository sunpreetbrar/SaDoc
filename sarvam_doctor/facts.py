"""AST fact collection.

Everything here is static: application source files are parsed with :mod:`ast`
and never imported or executed.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

SARVAM_SERVICES = frozenset(
    {
        "SarvamRealtimeSTTService",
        "SarvamTTSService",
        "SarvamLLMService",
        # Legacy integration. Only used for migration guidance.
        "SarvamSTTService",
    }
)

LEGACY_SERVICE = "SarvamSTTService"

# Fallback knowledge used when Pipecat is not installed. These are the
# Settings fields that the production guide documents as settings-only. Fields
# that are also commonly accepted as constructor arguments (for example
# ``sample_rate`` and ``model``) are deliberately excluded so that an offline
# run cannot turn an ambiguous call into a false error.
STATIC_SETTINGS_FIELDS: dict[str, frozenset[str]] = {
    "SarvamTTSService": frozenset(
        {
            "voice",
            "pace",
            "pitch",
            "loudness",
            "min_buffer_size",
            "enable_preprocessing",
        }
    ),
    "SarvamRealtimeSTTService": frozenset(
        {
            "language",
            "language_code",
            "mode",
            "high_vad_sensitivity",
            "vad_signals",
            "input_audio_codec",
        }
    ),
    "SarvamLLMService": frozenset(
        {
            "temperature",
            "max_tokens",
            "reasoning_effort",
        }
    ),
    "SarvamSTTService": frozenset(),
}


@dataclass(frozen=True)
class ImportBinding:
    module: str
    name: str | None = None


@dataclass
class SettingsCall:
    service: str
    call: ast.Call
    kwargs: dict[str, ast.expr]
    has_starstar: bool


@dataclass
class ServiceCall:
    service: str
    call: ast.Call
    kwargs: dict[str, ast.expr]
    has_starstar: bool
    settings: SettingsCall | None = None

    def all_kwargs(self) -> dict[str, ast.expr]:
        """Constructor kwargs merged with the linked ``Settings`` kwargs."""
        merged = dict(self.settings.kwargs) if self.settings is not None else {}
        merged.update(self.kwargs)
        return merged


@dataclass
class FileFacts:
    services: list[ServiceCall] = field(default_factory=list)
    settings: list[SettingsCall] = field(default_factory=list)
    tts_updates: list[ast.Call] = field(default_factory=list)
    pipeline_params: list[ast.Call] = field(default_factory=list)
    transports: list[tuple[str, ast.Call]] = field(default_factory=list)
    linked_settings: set[int] = field(default_factory=set)

    @property
    def standalone_settings(self) -> list[SettingsCall]:
        """Settings objects that are not passed to a detected service call."""
        return [s for s in self.settings if id(s.call) not in self.linked_settings]

    def service_calls(self, service: str) -> list[ServiceCall]:
        return [s for s in self.services if s.service == service]


def call_kwargs(call: ast.Call) -> tuple[dict[str, ast.expr], bool]:
    """Return keyword arguments by name plus whether ``**kwargs`` is present."""
    kwargs: dict[str, ast.expr] = {}
    has_starstar = False
    for keyword in call.keywords:
        if keyword.arg is None:
            has_starstar = True
        else:
            kwargs[keyword.arg] = keyword.value
    return kwargs, has_starstar


def _dotted_name(node: ast.expr) -> list[str] | None:
    parts: list[str] = []
    current: ast.expr = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return list(reversed(parts))
    return None


def _collect_imports(tree: ast.Module) -> dict[str, ImportBinding]:
    bindings: dict[str, ImportBinding] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    bindings[alias.asname] = ImportBinding(alias.name)
                else:
                    root = alias.name.split(".")[0]
                    bindings[root] = ImportBinding(root)
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module is not None
            and node.level == 0
        ):
            for alias in node.names:
                if alias.name == "*":
                    continue
                bindings[alias.asname or alias.name] = ImportBinding(
                    node.module, alias.name
                )
    return bindings


def _is_pipecat(parts: list[str]) -> bool:
    return any(part == "pipecat" for part in parts)


def _resolve_call(
    func: ast.expr, bindings: dict[str, ImportBinding]
) -> tuple[str, str] | None:
    """Resolve a call target to ``(kind, symbol)``.

    Returns ``None`` when the target cannot be traced back to a Pipecat import,
    which keeps unrelated code (for example a user class that happens to share a
    name) out of the report.
    """
    parts = _dotted_name(func)
    if not parts:
        return None

    binding = bindings.get(parts[0])
    if binding is not None:
        base = binding.module.split(".")
        if binding.name is not None:
            base.append(binding.name)
        full = base + parts[1:]
    else:
        full = parts

    if not _is_pipecat(full[:-1]):
        return None

    last = full[-1]
    if (
        last == "Settings"
        and len(full) >= 2
        and full[-2] in SARVAM_SERVICES
    ):
        return ("settings", full[-2])
    if last in SARVAM_SERVICES:
        return ("service", last)
    if last == "PipelineParams":
        return ("pipeline_params", last)
    if last == "TTSUpdateSettingsFrame":
        return ("tts_update", last)
    if last.endswith("Transport"):
        return ("transport", last)
    return None


def _collect_assignments(tree: ast.Module) -> dict[str, list[ast.expr]]:
    assignments: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        if value is None:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                assignments.setdefault(target.id, []).append(value)
    return assignments


def _resolve_settings_expr(
    expr: ast.expr | None,
    settings_by_node: dict[int, SettingsCall],
    assignments: dict[str, list[ast.expr]],
) -> SettingsCall | None:
    if expr is None:
        return None
    if isinstance(expr, ast.Call):
        return settings_by_node.get(id(expr))
    if isinstance(expr, ast.Name):
        values = assignments.get(expr.id, [])
        # Multiple assignments make the value ambiguous; do not guess.
        if len(values) == 1 and isinstance(values[0], ast.Call):
            return settings_by_node.get(id(values[0]))
    return None


def collect_facts(tree: ast.Module) -> FileFacts:
    """Walk a module once and collect Sarvam/Pipecat call-site facts."""
    bindings = _collect_imports(tree)
    assignments = _collect_assignments(tree)

    facts = FileFacts()
    settings_by_node: dict[int, SettingsCall] = {}

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        resolved = _resolve_call(node.func, bindings)
        if resolved is None:
            continue
        kind, symbol = resolved
        kwargs, has_starstar = call_kwargs(node)

        if kind == "service":
            facts.services.append(
                ServiceCall(symbol, node, kwargs, has_starstar)
            )
        elif kind == "settings":
            settings_call = SettingsCall(symbol, node, kwargs, has_starstar)
            facts.settings.append(settings_call)
            settings_by_node[id(node)] = settings_call
        elif kind == "tts_update":
            facts.tts_updates.append(node)
        elif kind == "pipeline_params":
            facts.pipeline_params.append(node)
        elif kind == "transport":
            facts.transports.append((symbol, node))

    for service_call in facts.services:
        settings_call = _resolve_settings_expr(
            service_call.kwargs.get("settings"), settings_by_node, assignments
        )
        if settings_call is not None and settings_call.service == service_call.service:
            service_call.settings = settings_call
            facts.linked_settings.add(id(settings_call.call))

    return facts


def literal_str(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def literal_number(node: ast.expr | None) -> float | None:
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
    ):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = literal_number(node.operand)
        if value is None:
            return None
        return -value if isinstance(node.op, ast.USub) else value
    return None


def is_none_constant(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is None
