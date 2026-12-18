"""DeepSeek adapter: native Anthropic Messages API with SSE passthrough."""

from __future__ import annotations

import copy
import json
import os
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from ..config import AppConfig
from ..errors import ProviderUnavailableError, TranslationError
from ._http import (
    connection_error,
    deepseek_messages_url,
    parse_json_response,
    provider_error_from_body,
    timeout_error,
)
from .base import ModelInfo, ProviderAdapter, ProviderResult

UNSUPPORTED_DEEPSEEK_BLOCKS = {
    "redacted_thinking",
    "search_result",
    "code_execution_tool_result",
    "mcp_tool_use",
    "mcp_tool_result",
    "container_upload",
}


def validate_deepseek_payload(payload: dict[str, Any]) -> None:
    """Reject documented incompatibilities before calling DeepSeek.

    OpenAI Responses' tool-subscription restrictions do not apply here. Current
    DeepSeek docs support text/file document blocks in user messages, so those
    are passed through rather than stripped.
    """

    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise TranslationError("messages must be an array", param="messages")
    for message_index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block_index, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            block_type = block.get("type")
            where = f"messages[{message_index}].content[{block_index}]"
            if block_type in UNSUPPORTED_DEEPSEEK_BLOCKS:
                raise TranslationError(
                    f"DeepSeek bu içerik bloğunu desteklemiyor: {block_type} ({where}). "
                    "Bu bloğu istekten çıkarın veya başka bir sağlayıcı seçin.",
                    param=f"{where}.type",
                )
            if block_type == "document":
                if message.get("role") != "user":
                    raise TranslationError(
                        "DeepSeek document bloklarını yalnızca user mesajlarında destekler.",
                        param=f"{where}.type",
                    )
                source = block.get("source")
                if isinstance(source, dict) and source.get("type") not in {"text", "file"}:
                    raise TranslationError(
                        "DeepSeek document kaynağı yalnızca text veya file olabilir.",
                        param=f"{where}.source.type",
                    )


class DeepSeekProvider(ProviderAdapter):
    name = "deepseek"

    def __init__(
        self,
        config: AppConfig,
        *,
        async_client_factory: Callable[[], httpx.AsyncClient] | None = None,
        environ: dict[str, str] | None = None,
    ):
        self.config = config
        self.environ = os.environ if environ is None else environ
        self._client_factory = async_client_factory or self._default_client

    def _default_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.config.deepseek.timeout_seconds, connect=15.0),
            follow_redirects=False,
        )

    def _api_key(self) -> str:
        env_key = self.environ.get(self.config.deepseek.api_key_env, "")
        key = env_key or self.config.deepseek.api_key or ""
        if not key:
            raise ProviderUnavailableError(
                f"DeepSeek API anahtarı yok. {self.config.deepseek.api_key_env} ortam değişkenini "
                "veya yerel config.toml içindeki providers.deepseek.api_key değerini ayarlayın.",
                code="deepseek_api_key_missing",
            )
        return key

    async def list_models(self) -> list[ModelInfo]:
        labels = {
            "deepseek-flash": "DeepSeek Flash",
            "deepseek-v4-pro": "DeepSeek V4 Pro",
        }
        return [
            ModelInfo(model, labels.get(model, model), f"DeepSeek model {model}")
            for model in self.config.deepseek.models
        ]

    def _outbound(
        self, payload: dict[str, Any], upstream_model: str, stream: bool
    ) -> dict[str, Any]:
        validate_deepseek_payload(payload)
        out = copy.deepcopy(payload)
        out["model"] = upstream_model
        out["stream"] = stream
        return out

    async def _relay(
        self, response: httpx.Response, client: httpx.AsyncClient
    ) -> AsyncIterator[bytes]:
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        except httpx.HTTPError as exc:
            payload = {
                "type": "error",
                "error": {
                    "type": "api_error",
                    "message": f"DeepSeek bağlantısı akış sırasında kesildi: {exc.__class__.__name__}",
                    "code": "upstream_stream_interrupted",
                },
            }
            yield (
                "event: error\ndata: "
                + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                + "\n\n"
            ).encode("utf-8")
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
        key = self._api_key()
        outbound = self._outbound(payload, upstream_model, stream)
        url = deepseek_messages_url(self.config.deepseek.base_url)
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        }
        client = self._client_factory()
        try:
            request = client.build_request("POST", url, headers=headers, json=outbound)
            response = await client.send(request, stream=True)
        except httpx.TimeoutException as exc:
            await client.aclose()
            raise timeout_error("DeepSeek") from exc
        except httpx.HTTPError as exc:
            await client.aclose()
            raise connection_error("DeepSeek", exc) from exc
        if response.status_code >= 400:
            raw = await response.aread()
            error = provider_error_from_body(response.status_code, raw, provider="DeepSeek")
            await response.aclose()
            await client.aclose()
            raise error
        headers_out = {}
        request_id = response.headers.get("x-request-id") or response.headers.get("request-id")
        if request_id:
            headers_out["request-id"] = request_id
        if stream:
            return ProviderResult(
                media_type="text/event-stream",
                stream=self._relay(response, client),
                headers=headers_out,
            )
        try:
            await response.aread()
            body = parse_json_response(response)
        finally:
            await response.aclose()
            await client.aclose()
        return ProviderResult(body=body, headers=headers_out)
