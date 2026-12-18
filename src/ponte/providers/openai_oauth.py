"""OpenAI Responses adapter using the signed-in ChatGPT OAuth credential."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from ..auth.token_store import CredentialStore
from ..config import AppConfig
from ..errors import (
    OAuthError,
    ProviderError,
    ProviderUnavailableError,
)
from ..streaming import (
    ResponsesStreamError,
    aggregate_events,
    translate_sse_bytes,
)
from ..translate import build_responses_request, names_from_tools
from ._http import (
    append_endpoint,
    connection_error,
    provider_error_from_body,
    timeout_error,
)
from .base import ModelInfo, ProviderAdapter, ProviderResult


def _error_event(message: str, code: str | None = None) -> bytes:
    payload = {"type": "error", "error": {"type": "api_error", "message": message}}
    if code:
        payload["error"]["code"] = code
    return (
        "event: error\ndata: "
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        + "\n\n"
    ).encode("utf-8")


class OpenAIProvider(ProviderAdapter):
    name = "openai"

    def __init__(
        self,
        config: AppConfig,
        credential_store: CredentialStore,
        *,
        async_client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ):
        self.config = config
        self.store = credential_store
        self._client_factory = async_client_factory or self._default_client

    def _default_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.config.openai.timeout_seconds, connect=15.0),
            follow_redirects=False,
        )

    async def _token(self, *, force: bool = False) -> str:
        try:
            return await asyncio.to_thread(
                lambda: self.store.refresh_if_needed(self.config, force=force)
            )
        except OAuthError as exc:
            code = getattr(exc, "code", None)
            if code == "invalid_grant" or getattr(exc, "reauth_required", False):
                raise ProviderUnavailableError(
                    str(exc), code="openai_reauthentication_required"
                ) from exc
            if exc.__class__.__name__ == "OAuthNotLoggedIn":
                raise ProviderUnavailableError(str(exc), code="openai_not_logged_in") from exc
            if exc.__class__.__name__ == "OAuthScopeError":
                raise ProviderUnavailableError(str(exc), code="openai_scope_missing") from exc
            raise ProviderUnavailableError(str(exc), code="openai_token_unavailable") from exc

    def _headers(self, token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }

    async def list_models(self) -> list[ModelInfo]:
        """Use the account's live catalog when possible, with a safe fallback."""

        try:
            token = await self._token()
        except ProviderUnavailableError:
            token = None
        if token:
            url = append_endpoint(self.config.openai.base_url, "/models")
            try:
                async with self._client_factory() as client:
                    response = await client.get(
                        url,
                        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                        timeout=httpx.Timeout(2.5, connect=1.5),
                    )
                if response.status_code == 200:
                    payload = response.json()
                    entries = payload.get("models") if isinstance(payload, dict) else None
                    if not isinstance(entries, list) and isinstance(payload, dict):
                        entries = payload.get("data")
                    models: list[ModelInfo] = []
                    if isinstance(entries, list):
                        for item in entries:
                            if not isinstance(item, dict):
                                continue
                            if "visibility" in item and item.get("visibility") != "list":
                                continue
                            slug = item.get("slug") or item.get("id")
                            if not isinstance(slug, str) or not slug:
                                continue
                            display = item.get("display_name") or slug
                            description = f"OpenAI model via ChatGPT plan: {display}"
                            models.append(ModelInfo(slug, str(display), description))
                    if models:
                        return models
            except (httpx.HTTPError, ValueError, TypeError):
                pass
        return [
            ModelInfo(model, model, f"Configured OpenAI model {model}")
            for model in self.config.openai.models
        ]

    def _outbound(self, payload: dict[str, Any], upstream_model: str) -> dict[str, Any]:
        body = build_responses_request(
            payload,
            upstream_model=upstream_model,
            tool_format=self.config.openai.tool_format,
            namespace_name=self.config.openai.tool_namespace,
        )
        # These two fields are invariants of the ChatGPT-plan flow, independent
        # of any request-shape change elsewhere.
        body["store"] = False
        body["stream"] = True
        return body

    async def _open_streaming_response(
        self, payload: dict[str, Any], upstream_model: str
    ) -> tuple[httpx.AsyncClient, httpx.Response, dict[str, Any]]:
        outbound = self._outbound(payload, upstream_model)
        url = append_endpoint(self.config.openai.base_url, "/responses")
        token = await self._token()
        for attempt in range(2):
            client = self._client_factory()
            try:
                request = client.build_request(
                    "POST", url, headers=self._headers(token), json=outbound
                )
                response = await client.send(request, stream=True)
            except httpx.TimeoutException as exc:
                await client.aclose()
                raise timeout_error("OpenAI") from exc
            except httpx.HTTPError as exc:
                await client.aclose()
                raise connection_error("OpenAI", exc) from exc
            if response.status_code < 400:
                return client, response, outbound
            raw = await response.aread()
            error = provider_error_from_body(response.status_code, raw, provider="OpenAI")
            await response.aclose()
            await client.aclose()
            if response.status_code == 401 and attempt == 0:
                try:
                    token = await self._token(force=True)
                except ProviderUnavailableError as exc:
                    raise exc from error
                continue
            raise error
        raise ProviderError("OpenAI request failed after token refresh", status_code=502)

    async def _stream_chunks(
        self,
        response: httpx.Response,
        client: httpx.AsyncClient,
        *,
        requested_model: str,
        original_tool_names: set[str],
        tool_namespace: str | None,
    ) -> AsyncIterator[bytes]:
        try:
            async for chunk in translate_sse_bytes(
                response.aiter_lines(),
                requested_model=requested_model,
                original_tool_names=original_tool_names,
                tool_namespace=tool_namespace,
            ):
                yield chunk
        except httpx.HTTPError as exc:
            yield _error_event(
                f"OpenAI bağlantısı akış sırasında kesildi: {exc.__class__.__name__}",
                "upstream_stream_interrupted",
            )
        except (json.JSONDecodeError, ValueError) as exc:
            yield _error_event(f"OpenAI akışı okunamadı: {exc}", "upstream_stream_invalid")
        finally:
            await response.aclose()
            await client.aclose()

    async def create_message(
        self,
        payload: dict[str, Any],
        *,
        upstream_model: str,
        stream: bool,
    ) -> ProviderResult:
        client, response, _ = await self._open_streaming_response(payload, upstream_model)
        requested_model = str(payload.get("model", upstream_model))
        original_names = names_from_tools(payload.get("tools"))
        namespace = (
            self.config.openai.tool_namespace
            if self.config.openai.tool_format not in {"top-level", "top_level"}
            else None
        )
        if stream:
            chunks = self._stream_chunks(
                response,
                client,
                requested_model=requested_model,
                original_tool_names=original_names,
                tool_namespace=namespace,
            )
            headers = {}
            request_id = response.headers.get("x-request-id")
            if request_id:
                headers["request-id"] = request_id
            return ProviderResult(
                media_type="text/event-stream",
                stream=chunks,
                headers=headers,
            )

        # Non-streaming Messages clients still get the mandatory upstream
        # Responses SSE stream; we collapse translated events into one message.
        raw = bytearray()
        try:
            async for chunk in translate_sse_bytes(
                response.aiter_lines(),
                requested_model=requested_model,
                original_tool_names=original_names,
                tool_namespace=namespace,
            ):
                raw.extend(chunk)
        except httpx.HTTPError as exc:
            raise connection_error("OpenAI", exc) from exc
        finally:
            await response.aclose()
            await client.aclose()
        events: list[dict[str, Any]] = []
        for line in raw.decode("utf-8").splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
        try:
            message = aggregate_events(events)
        except ResponsesStreamError as exc:
            # A mid-stream error arrived as an Anthropic error event, not an
            # HTTP error. Surface it as a JSON error for this non-stream request.
            status = 502
            error_type = "api_error"
            if "rate_limit" in str(exc).lower():
                status = 429
                error_type = "rate_limit_error"
            raise ProviderError(str(exc), status_code=status, error_type=error_type) from exc
        return ProviderResult(body=message)
