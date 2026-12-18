"""FastAPI gateway exposing the Anthropic Messages compatibility surface."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .auth.oauth import EndpointVerification, verify_openai_endpoints
from .auth.token_store import CredentialStore
from .config import AppConfig, ConfigStore
from .errors import AllCodeError, ConfigError, OAuthError, ProviderError, TranslationError
from .gateway_token import get_or_create_gateway_token
from .models import gateway_model_entries, model_list_payload
from .paths import allcode_home
from .providers.base import ModelInfo, ProviderAdapter, ProviderResult
from .providers.deepseek import DeepSeekProvider
from .providers.openai_oauth import OpenAIProvider
from .routing import route_model

logger = logging.getLogger("allcode.gateway")


class RequestFailure(AllCodeError):
    def __init__(
        self, message: str, *, status_code: int = 400, error_type: str = "invalid_request_error"
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_type = error_type


def anthropic_error_body(
    error_type: str,
    message: str,
    *,
    code: str | None = None,
    param: str | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"type": error_type, "message": message}
    if code:
        error["code"] = code
    if param:
        error["param"] = param
    return {"type": "error", "error": error}


def _anthropic_error_response(
    status_code: int,
    error_type: str,
    message: str,
    *,
    code: str | None = None,
    param: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        anthropic_error_body(error_type, message, code=code, param=param),
        status_code=status_code,
        headers=dict(headers or {}),
    )


class GatewayRuntime:
    """Mutable per-app runtime; config is re-read for every request."""

    def __init__(
        self,
        *,
        config_store: ConfigStore | None = None,
        credential_store: CredentialStore | None = None,
        provider_factory: Callable[[str, AppConfig], ProviderAdapter] | None = None,
        home: Path | None = None,
        verify_at_startup: bool | None = None,
    ):
        self.config_store = config_store or ConfigStore()
        self.home = home or allcode_home()
        self.credential_store = credential_store or CredentialStore()
        self.provider_factory = provider_factory
        self.verify_at_startup = verify_at_startup
        self.oauth_verification: EndpointVerification | None = None
        self._verified_config_signature: tuple[Any, ...] | None = None
        self.model_catalog_cache: dict[str, tuple[float, list[ModelInfo]]] = {}

    def config(self) -> AppConfig:
        return self.config_store.get()

    def token(self, config: AppConfig | None = None) -> str:
        return get_or_create_gateway_token(
            config or self.config(),
            home=self.home,
        )

    def provider(self, name: str, config: AppConfig) -> ProviderAdapter:
        if self.provider_factory is not None:
            return self.provider_factory(name, config)
        if name == "openai":
            return OpenAIProvider(config, self.credential_store)
        if name == "deepseek":
            return DeepSeekProvider(config)
        raise ConfigError(f"Unknown provider: {name}")

    async def check_oauth_endpoints(self, config: AppConfig) -> EndpointVerification:
        signature = (
            config.openai.discovery_url,
            config.openai.authorize_url,
            config.openai.token_url,
            config.openai.jwks_url,
            config.openai.issuer,
        )
        if self.oauth_verification is not None and signature == self._verified_config_signature:
            return self.oauth_verification
        result = await asyncio.to_thread(verify_openai_endpoints, config, timeout=4.0)
        self.oauth_verification = result
        self._verified_config_signature = signature
        if result.error:
            logger.warning("OpenAI OAuth endpoint verification could not run: %s", result.error)
        elif not result.verified:
            logger.error(
                "OpenAI OAuth endpoints differ from official discovery metadata: %s",
                "; ".join(result.mismatches),
            )
        else:
            logger.info("OpenAI OAuth endpoints verified against OIDC discovery")
        return result


def _authorized_token_matches(candidate: str, expected: str) -> bool:
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def authorize_request(request: Request, runtime: GatewayRuntime) -> None:
    """Accept either Authorization: Bearer or x-api-key for the local token."""

    config = runtime.config()
    expected = runtime.token(config)
    candidates: list[str] = []
    authorization = request.headers.get("authorization")
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            candidates.append(value.strip())
    api_key = request.headers.get("x-api-key")
    if api_key and api_key.strip():
        candidates.append(api_key.strip())
    if any(_authorized_token_matches(candidate, expected) for candidate in candidates):
        return
    raise RequestFailure(
        "Geçersiz veya eksik gateway token'ı. Authorization: Bearer <token> veya x-api-key kullanın.",
        status_code=401,
        error_type="authentication_error",
    )


async def _read_json_body(request: Request, max_bytes: int) -> dict[str, Any]:
    declared = request.headers.get("content-length")
    if declared:
        try:
            if int(declared) > max_bytes:
                raise RequestFailure("Request body is too large", status_code=413)
        except ValueError:
            pass
    raw = await request.body()
    if len(raw) > max_bytes:
        raise RequestFailure("Request body is too large", status_code=413)
    if not raw:
        raise TranslationError("Request body is empty")
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TranslationError(f"Request body is not valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise TranslationError("Request body must be a JSON object")
    return value


def _safe_headers(result: ProviderResult) -> dict[str, str]:
    headers = dict(result.headers)
    if result.is_streaming:
        headers.setdefault("Cache-Control", "no-cache")
        headers.setdefault("X-Accel-Buffering", "no")
    return headers


def create_app(
    runtime: GatewayRuntime | None = None,
    *,
    config_store: ConfigStore | None = None,
    credential_store: CredentialStore | None = None,
    provider_factory: Callable[[str, AppConfig], ProviderAdapter] | None = None,
    home: Path | None = None,
    verify_at_startup: bool | None = None,
) -> FastAPI:
    runtime = runtime or GatewayRuntime(
        config_store=config_store,
        credential_store=credential_store,
        provider_factory=provider_factory,
        home=home,
        verify_at_startup=verify_at_startup,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        try:
            config = runtime.config()
        except ConfigError:
            logger.exception("Invalid AllCode configuration at startup")
            config = None
        should_verify = runtime.verify_at_startup
        if should_verify is None and config is not None:
            should_verify = config.verify_oauth_on_startup
        if should_verify and config is not None:
            await runtime.check_oauth_endpoints(config)
        yield

    application = FastAPI(title="AllCode", version=__version__, lifespan=lifespan)
    application.state.runtime = runtime

    @application.exception_handler(RequestFailure)
    async def request_failure_handler(request: Request, exc: RequestFailure) -> JSONResponse:
        headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
        return _anthropic_error_response(exc.status_code, exc.error_type, str(exc), headers=headers)

    @application.exception_handler(TranslationError)
    async def translation_error_handler(request: Request, exc: TranslationError) -> JSONResponse:
        return _anthropic_error_response(400, "invalid_request_error", str(exc), param=exc.param)

    @application.exception_handler(ProviderError)
    async def provider_error_handler(request: Request, exc: ProviderError) -> JSONResponse:
        return _anthropic_error_response(
            exc.status_code, exc.error_type, str(exc), code=exc.code, param=exc.param
        )

    @application.exception_handler(OAuthError)
    async def oauth_error_handler(request: Request, exc: OAuthError) -> JSONResponse:
        return _anthropic_error_response(503, "api_error", str(exc), code="oauth_error")

    @application.exception_handler(ConfigError)
    async def config_error_handler(request: Request, exc: ConfigError) -> JSONResponse:
        return _anthropic_error_response(500, "api_error", str(exc), code="config_error")

    @application.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        error_type = "not_found_error" if exc.status_code == 404 else "invalid_request_error"
        return _anthropic_error_response(exc.status_code, error_type, str(exc.detail))

    @application.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled gateway error")
        return _anthropic_error_response(
            500,
            "api_error",
            "AllCode gateway'inde beklenmeyen bir hata oluştu. Ayrıntılar yerel günlükte.",
            code="internal_error",
        )

    @application.get("/healthz")
    async def healthz() -> dict[str, Any]:
        cfg = runtime.config()
        verification = runtime.oauth_verification
        if verification is None:
            oauth_status = "not_checked"
        elif verification.verified:
            oauth_status = "verified"
        elif verification.error:
            oauth_status = "unverified"
        else:
            oauth_status = "mismatch"
        return {
            "status": "ok",
            "service": "allcode",
            "version": __version__,
            "default_provider": cfg.default_provider,
            "gateway_port": cfg.gateway.port,
            "oauth_endpoints": oauth_status,
        }

    @application.get("/api/hello")
    @application.head("/api/hello")
    async def api_hello() -> Response:
        # Claude Code's optional connection-warming probe; no credential needed.
        return JSONResponse({"ok": True})

    @application.get("/v1/auth-check")
    async def auth_check(request: Request) -> JSONResponse:
        # Tiny authenticated endpoint used by `gw` to verify that a running
        # gateway shares its child-only session token. It does not call any
        # upstream provider and is not part of the Anthropic Messages surface.
        authorize_request(request, runtime)
        return JSONResponse({"ok": True, "service": "allcode"})

    @application.get("/v1/models")
    async def list_models(request: Request) -> JSONResponse:
        authorize_request(request, runtime)
        config = runtime.config()
        names = ("openai", "deepseek")
        adapters = {name: runtime.provider(name, config) for name in names}
        native: dict[str, list[ModelInfo]] = {}

        async def load(name: str) -> list[ModelInfo]:
            cached = runtime.model_catalog_cache.get(name)
            now = time.monotonic()
            if cached is not None and now - cached[0] < 300:
                return cached[1]
            try:
                # Claude Code's discovery timeout defaults to 3 seconds. Leave
                # room for formatting and loopback transport when OpenAI's live
                # account catalog needs a network round-trip.
                timeout = 2.0 if name == "openai" else 3.0
                result = await asyncio.wait_for(adapters[name].list_models(), timeout=timeout)
                if result:
                    runtime.model_catalog_cache[name] = (now, result)
                    return result
            except Exception as exc:  # noqa: BLE001 - fallback catalog must keep discovery responsive
                logger.warning("Model catalog for %s unavailable: %s", name, exc)
            fallback = config.openai.models if name == "openai" else config.deepseek.models
            return [ModelInfo(model, model) for model in fallback]

        for name, result in zip(
            names, await asyncio.gather(*(load(name) for name in names)), strict=True
        ):
            native[name] = result
        return JSONResponse(model_list_payload(gateway_model_entries(config, native)))

    @application.post("/v1/messages")
    async def create_message(request: Request) -> Response:
        authorize_request(request, runtime)
        config = runtime.config()
        payload = await _read_json_body(request, config.max_body_bytes)
        decision = route_model(payload.get("model"), config)
        response_stream = payload.get("stream") is True
        provider = runtime.provider(decision.provider, config)
        result = await provider.create_message(
            payload,
            upstream_model=decision.upstream_model,
            stream=response_stream,
        )
        headers = _safe_headers(result)
        if result.is_streaming:
            assert result.stream is not None
            return StreamingResponse(
                result.stream,
                status_code=result.status_code,
                media_type=result.media_type,
                headers=headers,
            )
        return JSONResponse(
            result.body
            if result.body is not None
            else anthropic_error_body("api_error", "Provider returned an empty response"),
            status_code=result.status_code,
            headers=headers,
        )

    return application
