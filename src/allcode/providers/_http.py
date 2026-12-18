"""Small HTTP helpers shared by provider adapters."""

from __future__ import annotations

import json
from typing import Any

import httpx

from ..errors import ProviderError


def append_endpoint(base_url: str, suffix: str) -> str:
    base = base_url.rstrip("/")
    suffix = "/" + suffix.lstrip("/")
    if base.endswith(suffix):
        return base
    return base + suffix


def deepseek_messages_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/v1/messages"):
        return base
    if base.endswith("/v1"):
        return base + "/messages"
    return base + "/v1/messages"


def error_http_status(error_type: str, status_code: int) -> int:
    if status_code >= 400:
        return status_code
    mapping = {
        "authentication_error": 401,
        "permission_error": 403,
        "not_found_error": 404,
        "rate_limit_error": 429,
        "invalid_request_error": 400,
    }
    return mapping.get(error_type, 502)


def default_error_type(status_code: int) -> str:
    if status_code == 400 or status_code == 422:
        return "invalid_request_error"
    if status_code == 401:
        return "authentication_error"
    if status_code == 403:
        return "permission_error"
    if status_code == 404:
        return "not_found_error"
    if status_code == 429:
        return "rate_limit_error"
    if status_code >= 500:
        return "api_error"
    return "invalid_request_error"


def _decode_json(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def provider_error_from_body(
    status_code: int,
    raw: bytes,
    *,
    provider: str,
    fallback_type: str | None = None,
) -> ProviderError:
    """Map OpenAI or Anthropic error JSON to one safe ProviderError."""

    payload = _decode_json(raw)
    error: Any = None
    if isinstance(payload, dict):
        error = payload.get("error")
        if error is None and isinstance(payload.get("detail"), str):
            error = {"message": payload["detail"]}
    if isinstance(error, dict):
        message = error.get("message") or error.get("detail") or f"{provider} request failed"
        error_type = error.get("type") or fallback_type or default_error_type(status_code)
        code = error.get("code") if isinstance(error.get("code"), str) else None
        param = error.get("param") if isinstance(error.get("param"), str) else None
    elif isinstance(error, str):
        message = error
        error_type = fallback_type or default_error_type(status_code)
        code = None
        param = None
    else:
        text = raw.decode("utf-8", errors="replace").strip()
        message = text[:1000] or f"{provider} returned HTTP {status_code}"
        error_type = fallback_type or default_error_type(status_code)
        code = None
        param = None
    # An upstream 5xx with a misleading type is still an api_error.
    if status_code >= 500 and error_type not in {"api_error", "overloaded_error"}:
        error_type = "api_error"
    return ProviderError(
        str(message),
        status_code=status_code,
        error_type=str(error_type),
        code=code,
        param=param,
    )


def parse_json_response(response: httpx.Response) -> dict[str, Any]:
    try:
        value = response.json()
    except ValueError as exc:
        raise ProviderError("Upstream returned an invalid JSON response") from exc
    if not isinstance(value, dict):
        raise ProviderError("Upstream returned an unexpected JSON response")
    return value


def timeout_error(provider: str) -> ProviderError:
    return ProviderError(
        f"{provider} isteği zaman aşımına uğradı. Biraz sonra tekrar deneyin.",
        status_code=504,
        error_type="api_error",
        code="upstream_timeout",
    )


def connection_error(provider: str, exc: BaseException) -> ProviderError:
    return ProviderError(
        f"{provider} sunucusuna bağlanılamadı ({exc.__class__.__name__}). "
        "İnternet bağlantınızı kontrol edip tekrar deneyin.",
        status_code=502,
        error_type="api_error",
        code="upstream_connection_error",
    )
