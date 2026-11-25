"""Provider error classification and secret redaction.

The probe distinguishes REST and WebSocket authentication conventions and only
retries the transient server errors the specification allows.
"""

from __future__ import annotations

import email.utils
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

KNOWN_CODES = (
    "invalid_api_key_error",
    "insufficient_quota_error",
    "rate_limit_exceeded_error",
    "model_rate_limit_exceeded_error",
    "seat_budget_exhausted_error",
)

_GENERIC_CODES = frozenset({"error", "api_error", "unknown"})
_MAX_MESSAGE = 300
_LONG_TOKEN = re.compile(r"[A-Za-z0-9+/=_-]{40,}")
_AUDIO_FIELD = re.compile(
    r'("(?:audio|audio_content|audios)"\s*:\s*)"(?:[^"\\]|\\.)*"',
    re.IGNORECASE,
)
_AUTH_HEADER = re.compile(
    r"(?i)(api-subscription-key|x-api-key|authorization)([\"']?\s*[:=]\s*)"
    r"([\"']?)[^\s\"',}]+",
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+")


@dataclass(frozen=True)
class ProviderError:
    kind: str
    http_status: int | None = None
    provider_error_code: str | None = None
    request_id: str | None = None
    retry_after_s: float | None = None
    message: str = ""
    retryable: bool = False
    remediation: str | None = None
    close_code: int | None = None


def redact_secrets(text: str, api_key: str | None = None) -> str:
    """Remove credentials and raw audio from a string before it is reported."""

    if not text:
        return text
    redacted = text
    if api_key:
        redacted = redacted.replace(api_key, "<redacted>")
    redacted = _AUTH_HEADER.sub(r"\1\2\3<redacted>", redacted)
    redacted = _BEARER.sub("Bearer <redacted>", redacted)
    redacted = _AUDIO_FIELD.sub(r'\1"<redacted>"', redacted)
    redacted = _LONG_TOKEN.sub("<redacted>", redacted)
    return redacted


def _safe_text(value: str, api_key: str | None = None) -> str:
    text = " ".join(str(value).split())
    text = redact_secrets(text, api_key)
    if len(text) > _MAX_MESSAGE:
        text = text[: _MAX_MESSAGE - 3].rstrip() + "..."
    return text


def _as_payload(body: object) -> dict[str, Any]:
    if body is None:
        return {}
    if isinstance(body, dict):
        return body
    if isinstance(body, (bytes, bytearray)):
        body = bytes(body).decode("utf-8", "replace")
    if isinstance(body, str):
        text = body.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return {"message": text}
        return parsed if isinstance(parsed, dict) else {"message": str(parsed)}
    return {"message": str(body)}


def _walk(payload: object):
    if isinstance(payload, dict):
        yield payload
        for value in payload.values():
            if isinstance(value, (dict, list)):
                yield from _walk(value)
    elif isinstance(payload, list):
        for item in payload:
            yield from _walk(item)


def _extract_status(payload: dict[str, Any]) -> int | None:
    for obj in _walk(payload):
        for key in ("status", "status_code", "http_status", "statusCode"):
            value = obj.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, int):
                return value
            if isinstance(value, str) and value.strip().isdigit():
                return int(value.strip())
    return None


def _extract_code(payload: dict[str, Any]) -> str | None:
    for obj in _walk(payload):
        for key in ("code", "error_code", "errorCode", "type"):
            value = obj.get(key)
            if isinstance(value, str) and value.strip():
                candidate = value.strip()
                if candidate.lower() not in _GENERIC_CODES:
                    return candidate
    # Fall back to a known code embedded in a message.
    for obj in _walk(payload):
        for value in obj.values():
            if isinstance(value, str):
                for code in KNOWN_CODES:
                    if code in value:
                        return code
    return None


def _extract_request_id(payload: dict[str, Any]) -> str | None:
    for obj in _walk(payload):
        for key in ("request_id", "requestId", "requestID"):
            value = obj.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _extract_message(payload: dict[str, Any]) -> str | None:
    for obj in _walk(payload):
        for key in ("message", "error_description", "detail", "reason"):
            value = obj.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def parse_retry_after(value: object) -> float | None:
    """Parse ``Retry-After`` seconds or an HTTP date."""

    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        parsed = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (parsed - datetime.now(timezone.utc)).total_seconds())


def _header(headers: object, name: str) -> str | None:
    if not headers:
        return None
    lowered = name.lower()
    if isinstance(headers, dict):
        for key, value in headers.items():
            if str(key).lower() == lowered:
                return str(value)
        return None
    try:
        for key, value in headers:  # type: ignore[misc]
            if str(key).lower() == lowered:
                return str(value)
    except (TypeError, ValueError):
        return None
    return None


def _retry_after(headers: object, payload: dict[str, Any]) -> float | None:
    value = _header(headers, "retry-after")
    if value is None:
        for obj in _walk(payload):
            for key in ("retry_after", "retryAfter"):
                if key in obj:
                    value = obj[key]
                    break
            if value is not None:
                break
    return parse_retry_after(value)


def _remediation(kind: str, retry_after_s: float | None = None) -> str:
    if kind == "invalid_api_key":
        return (
            "Verify SARVAM_API_KEY is valid and entitled to the selected service. "
            "Never paste the key into logs or the manifest."
        )
    if kind == "forbidden":
        return (
            "The key is authenticated but not allowed to use this service. Check "
            "the account's service entitlements."
        )
    if kind == "insufficient_quota":
        return (
            "Sarvam credits are exhausted. Add credits or use another account; "
            "retrying the same request will not help."
        )
    if kind == "account_rate_limit":
        return "Account rate limit reached. Wait before retrying or reduce request frequency."
    if kind == "model_rate_limit":
        suffix = (
            f" Retry after about {retry_after_s:g}s."
            if retry_after_s is not None
            else " Honour the provider's Retry-After value when present."
        )
        return "Model/upstream capacity limit reached." + suffix
    if kind == "seat_budget":
        return (
            "Seat budget is exhausted. Waiting or retrying will not help; contact "
            "the Sarvam account administrator."
        )
    if kind in {"bad_request", "invalid_request", "protocol_error"}:
        return "Fix the declared model, voice, language, or fixture; do not retry unchanged."
    if kind == "server_error":
        return "Transient Sarvam server error. At most one bounded retry is attempted."
    if kind == "timeout":
        return "Increase `timeout_s` in the manifest or check network connectivity."
    if kind == "connection":
        return "Check network connectivity and that the Pipecat Sarvam extra is installed."
    if kind == "empty_output":
        return "Check the declared model/voice and use a short, clearly spoken fixture."
    return "Inspect the sanitised message; do not retry blindly."


def _map_code(code: str | None) -> str | None:
    if code == "invalid_api_key_error":
        return "invalid_api_key"
    if code == "insufficient_quota_error":
        return "insufficient_quota"
    if code == "rate_limit_exceeded_error":
        return "account_rate_limit"
    if code == "model_rate_limit_exceeded_error":
        return "model_rate_limit"
    if code == "seat_budget_exhausted_error":
        return "seat_budget"
    return None


def remediation_for(kind: str, retry_after_s: float | None = None) -> str:
    """Return the remediation text for an error kind."""

    return _remediation(kind, retry_after_s)


def classify_http_error(
    status: int | None,
    body: object = None,
    headers: object = None,
    *,
    api_key: str | None = None,
) -> ProviderError:
    """Classify a REST/HTTP response."""

    payload = _as_payload(body)
    code = _extract_code(payload)
    request_id = _extract_request_id(payload)
    retry_after = _retry_after(headers, payload)
    detail = _extract_message(payload)
    safe_detail = _safe_text(detail, api_key) if detail else ""
    prefix = f"HTTP {status}" if status is not None else "HTTP error"
    if code:
        prefix += f" ({code})"
    message = f"{prefix}: {safe_detail}" if safe_detail else prefix

    kind: str
    retryable = False

    if status == 401:
        kind = "invalid_api_key"
    elif status == 403:
        # A 403 can mean either an invalid credential or an authenticated
        # account without entitlement. Only classify it as an auth failure
        # when the provider explicitly supplies the auth error code.
        kind = "invalid_api_key" if code == "invalid_api_key_error" else "forbidden"
    elif status == 402:
        kind = "insufficient_quota"
    elif status == 429:
        kind = _map_code(code) or "account_rate_limit"
    elif status in (400, 422):
        kind = "bad_request"
    elif status in (500, 502, 503):
        kind = "server_error"
        retryable = True
    elif status == 504:
        kind = "server_error"
    else:
        kind = _map_code(code) or "unknown_http"

    return ProviderError(
        kind=kind,
        http_status=status,
        provider_error_code=code,
        request_id=request_id,
        retry_after_s=retry_after,
        message=message,
        retryable=retryable,
        remediation=_remediation(kind, retry_after),
    )


def classify_ws_error(
    *,
    status: int | None = None,
    close_code: int | None = None,
    reason: str | None = None,
    payload: object = None,
    request_id: str | None = None,
    api_key: str | None = None,
) -> ProviderError:
    """Classify a WebSocket handshake, error event, or close event."""

    data = _as_payload(payload)
    extracted_status = _extract_status(data)
    effective_status = status if status is not None else extracted_status
    code = _extract_code(data)
    effective_request_id = request_id or _extract_request_id(data)
    detail = _extract_message(data) or reason
    safe_detail = _safe_text(detail, api_key) if detail else ""

    # The realtime STT endpoint documents a 401 error event followed by close
    # code 1003. Treat the 401 as the authentication signal, not the 1003.
    if effective_status in (401, 403):
        kind = (
            "invalid_api_key"
            if effective_status == 401 or code == "invalid_api_key_error"
            else "forbidden"
        )
        message = (
            "WebSocket authentication failed"
            if kind == "invalid_api_key"
            else "WebSocket service authorization failed"
        )
        if effective_status:
            message += f" (status {effective_status})"
        if close_code is not None:
            message += f", close code {close_code}"
        if safe_detail:
            message += f": {safe_detail}"
        return ProviderError(
            kind=kind,
            http_status=effective_status,
            provider_error_code=code,
            request_id=effective_request_id,
            message=message,
            remediation=_remediation(kind),
            close_code=close_code,
        )

    if effective_status in (400, 402, 422, 429, 500, 502, 503, 504):
        error = classify_http_error(
            effective_status, data, api_key=api_key
        )
        if effective_request_id and not error.request_id:
            error = replace(error, request_id=effective_request_id)
        if close_code is not None:
            error = replace(error, close_code=close_code)
        return error

    if close_code == 4000:
        kind = "invalid_request"
        message = "WebSocket rejected the connection settings (close code 4000)"
        if safe_detail:
            message += f": {safe_detail}"
        return ProviderError(
            kind=kind,
            http_status=effective_status,
            provider_error_code=code,
            request_id=effective_request_id,
            message=message,
            remediation=_remediation(kind),
            close_code=close_code,
        )

    if close_code == 1003:
        kind = "protocol_error"
        message = (
            "WebSocket closed with code 1003 before authentication completed; "
            "verify the key, model, and sample rate"
        )
        if safe_detail:
            message += f": {safe_detail}"
        return ProviderError(
            kind=kind,
            http_status=effective_status,
            provider_error_code=code,
            request_id=effective_request_id,
            message=message,
            remediation=_remediation(kind),
            close_code=close_code,
        )

    if close_code in (1000, 1001):
        kind = "connection_closed"
        message = "WebSocket closed before the check completed"
        if safe_detail:
            message += f": {safe_detail}"
        return ProviderError(
            kind=kind,
            http_status=effective_status,
            provider_error_code=code,
            request_id=effective_request_id,
            message=message,
            remediation="Check the service logs; the connection ended early.",
            close_code=close_code,
        )

    if close_code == 1006:
        kind = "connection"
        message = "WebSocket closed abnormally (close code 1006)"
        if safe_detail:
            message += f": {safe_detail}"
        return ProviderError(
            kind=kind,
            http_status=effective_status,
            provider_error_code=code,
            request_id=effective_request_id,
            message=message,
            remediation=_remediation(kind),
            close_code=close_code,
        )

    kind = _map_code(code) or "connection"
    message = "WebSocket error"
    if effective_status is not None:
        message += f" (status {effective_status})"
    if close_code is not None:
        message += f", close code {close_code}"
    if safe_detail:
        message += f": {safe_detail}"
    return ProviderError(
        kind=kind,
        http_status=effective_status,
        provider_error_code=code,
        request_id=effective_request_id,
        message=message,
        remediation=_remediation(kind),
        close_code=close_code,
    )


def classify_text(text: str, *, api_key: str | None = None) -> ProviderError:
    """Classify an error string, including embedded JSON error events."""

    payload: dict[str, Any] = {}
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if match:
        payload = _as_payload(match.group(0))

    status = _extract_status(payload)
    close_code: int | None = None
    for candidate in (1003, 1006, 4000):
        if re.search(rf"\b{candidate}\b", text or ""):
            close_code = candidate
            break

    if status is not None or close_code is not None:
        return classify_ws_error(
            status=status,
            close_code=close_code,
            payload=payload,
            reason=text,
            api_key=api_key,
        )

    lowered = (text or "").lower()
    kind: str | None = None
    if any(word in lowered for word in ("invalid api key", "unauthorized", "authentication")):
        kind = "invalid_api_key"
    elif "insufficient_quota" in lowered or "insufficient quota" in lowered:
        kind = "insufficient_quota"
    elif "seat_budget" in lowered or "seat budget" in lowered:
        kind = "seat_budget"
    elif "model_rate_limit" in lowered:
        kind = "model_rate_limit"
    elif "rate_limit" in lowered or "rate limit" in lowered or "too many requests" in lowered:
        kind = "account_rate_limit"
    elif "timed out" in lowered or "timeout" in lowered:
        kind = "timeout"
    elif "websocket" in lowered or "connection" in lowered or "connect" in lowered:
        kind = "connection"

    if kind is None:
        kind = _map_code(_extract_code(payload)) or "unknown"

    message = _safe_text(text, api_key) if text else "The service reported an error"
    return ProviderError(
        kind=kind,
        http_status=status,
        provider_error_code=_extract_code(payload),
        request_id=_extract_request_id(payload),
        message=message,
        remediation=_remediation(kind),
        close_code=close_code,
    )


def classify_exception(exc: BaseException, *, api_key: str | None = None) -> ProviderError:
    """Classify an exception raised while exercising a service."""

    status: int | None = None
    for attribute in ("status_code", "status", "http_status"):
        value = getattr(exc, attribute, None)
        if isinstance(value, int) and not isinstance(value, bool):
            status = value
            break
    response = getattr(exc, "response", None)
    if status is None and response is not None:
        for attribute in ("status_code", "status"):
            value = getattr(response, attribute, None)
            if isinstance(value, int) and not isinstance(value, bool):
                status = value
                break

    close_code: int | None = None
    for source in (getattr(exc, "rcvd", None), getattr(exc, "sent", None), exc):
        value = getattr(source, "code", None)
        if isinstance(value, int) and not isinstance(value, bool):
            close_code = value
            break

    reason: str | None = None
    for source in (getattr(exc, "rcvd", None), exc):
        value = getattr(source, "reason", None)
        if isinstance(value, str) and value.strip():
            reason = value.strip()
            break

    body: object = getattr(exc, "body", None)
    if body is None and response is not None:
        body = getattr(response, "text", None)

    if status is not None or close_code is not None:
        return classify_ws_error(
            status=status,
            close_code=close_code,
            reason=reason or str(exc),
            payload=body,
            api_key=api_key,
        )

    if isinstance(exc, (TimeoutError,)):
        kind = "timeout"
        message = "Timed out while waiting for the service"
    elif isinstance(exc, (ConnectionError, OSError)):
        kind = "connection"
        message = _safe_text(str(exc), api_key) or "Connection failed"
    elif isinstance(exc, (ValueError, TypeError)):
        kind = "invalid_request"
        message = _safe_text(str(exc), api_key) or "Invalid request"
    else:
        return classify_text(str(exc), api_key=api_key)

    return ProviderError(
        kind=kind,
        http_status=status,
        provider_error_code=_extract_code(_as_payload(body)),
        request_id=_extract_request_id(_as_payload(body)),
        message=message,
        remediation=_remediation(kind),
        close_code=close_code,
    )


def classify_error_frame(frame: object, *, api_key: str | None = None) -> ProviderError:
    """Classify a Pipecat ``ErrorFrame`` (or an object shaped like one)."""

    error_text = getattr(frame, "error", None)
    exception = getattr(frame, "exception", None)

    if exception is not None:
        error = classify_exception(exception, api_key=api_key)
        if error.http_status is not None or error.provider_error_code is not None:
            return error
    if isinstance(error_text, str) and error_text.strip():
        return classify_text(error_text, api_key=api_key)
    if exception is not None:
        return classify_exception(exception, api_key=api_key)
    return ProviderError(
        kind="unknown",
        message="The service reported an error without details",
        remediation=_remediation("unknown"),
    )
