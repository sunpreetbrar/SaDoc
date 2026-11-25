"""SD001 - Settings field passed directly to a service constructor."""

from __future__ import annotations

from ..models import Severity
from .base import (
    DOCS_URL,
    VERIFIED_AGAINST,
    Rule,
    RuleContext,
    make_finding,
    settings_fields,
)


def check(ctx: RuleContext):
    findings = []
    for service_call in ctx.facts.services:
        if service_call.service == "SarvamSTTService":
            continue
        installed = getattr(ctx.pipecat, "installed", False)
        class_available = getattr(ctx.pipecat, "class_available", None)
        if (
            installed
            and callable(class_available)
            and not class_available(service_call.service)
        ):
            findings.append(
                make_finding(
                    RULE,
                    ctx,
                    service_call.call,
                    service_call.service,
                    (
                        f"`{service_call.service}` is not available in the "
                        "installed Pipecat package; Settings compatibility "
                        "cannot be inspected."
                    ),
                    severity=Severity.SKIP,
                    remediation=(
                        "Install a Pipecat release that provides this service, "
                        "or verify the service API manually."
                    ),
                )
            )
            continue
        fields, from_installed = settings_fields(ctx, service_call.service)
        ctor_params = ctx.pipecat.ctor_params(service_call.service)  # type: ignore[attr-defined]
        has_var_keyword = ctx.pipecat.has_var_keyword(service_call.service)  # type: ignore[attr-defined]

        for name, value in service_call.kwargs.items():
            if name == "settings" or name not in fields:
                continue
            # Pipecat's Sarvam LLM service has historically accepted ``model``
            # as a constructor-level compatibility argument, including in
            # releases whose Settings class also declares it.
            if service_call.service == "SarvamLLMService" and name == "model":
                continue
            # A real constructor parameter wins over Settings knowledge.
            if ctor_params is not None and name in ctor_params:
                continue

            if from_installed and ctor_params is not None:
                # ``**kwargs`` forwarding means the value may still be applied,
                # so only a class without ``**kwargs`` is statically certain.
                severity = Severity.WARN if has_var_keyword else Severity.ERROR
            else:
                severity = Severity.WARN

            findings.append(
                make_finding(
                    RULE,
                    ctx,
                    value,
                    service_call.service,
                    (
                        f"`{name}=` looks like a `{service_call.service}.Settings` "
                        "field passed directly to the constructor. Put it inside "
                        "`settings=...`. Verify against the installed Pipecat version."
                    ),
                    severity=severity,
                    remediation=(
                        f"Move `{name}=...` into "
                        f"`settings={service_call.service}.Settings({name}=...)`."
                    ),
                )
            )
    return findings


RULE = Rule(
    id="SD001_SETTINGS_KWARG",
    title="Settings field passed to service constructor",
    default_severity=Severity.WARN,
    description=(
        "A documented Settings field is passed as a direct constructor keyword "
        "argument instead of inside ``settings=Service.Settings(...)``."
    ),
    remediation=(
        "Move the value inside ``settings=<Service>.Settings(...)`` and verify "
        "the field name against the installed Pipecat version."
    ),
    docs_url=DOCS_URL,
    verified_against=VERIFIED_AGAINST,
    check=check,
)
