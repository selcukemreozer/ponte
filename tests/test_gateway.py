from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from ponte.app import GatewayRuntime, create_app
from ponte.auth.token_store import (
    CHATGPT_SCOPE,
    CredentialRecord,
    CredentialStore,
    format_timestamp,
    utcnow,
)
from ponte.config import ConfigStore
from ponte.errors import ProviderError
from ponte.providers.base import ModelInfo, ProviderAdapter, ProviderResult
from ponte.providers.openai_oauth import OpenAIProvider


class FakeProvider(ProviderAdapter):
    def __init__(self, name: str, log: list[dict[str, Any]], *, error: ProviderError | None = None):
        self.name = name
        self.log = log
        self.error = error

    async def list_models(self) -> list[ModelInfo]:
        if self.name == "deepseek":
            return [
                ModelInfo("deepseek-flash", "DeepSeek Flash"),
                ModelInfo("deepseek-v4-pro", "DeepSeek V4 Pro"),
            ]
        return [ModelInfo("gpt-6.2-sol", "GPT-6.2 Sol")]

    async def create_message(
        self, payload: dict, *, upstream_model: str, stream: bool
    ) -> ProviderResult:
        self.log.append(
            {
                "provider": self.name,
                "upstream_model": upstream_model,
                "stream": stream,
                "payload": payload,
            }
        )
        if self.error is not None:
            raise self.error
        if stream:

            async def chunks() -> AsyncIterator[bytes]:
                yield (
                    'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_fake","type":"message",'
                    '"role":"assistant","model":"'
                    + str(payload["model"])
                    + '","content":[],"stop_reason":null,'
                    '"stop_sequence":null,"usage":{"input_tokens":1,"output_tokens":0}}}\n\n'
                ).encode()
                yield b'event: message_stop\ndata: {"type":"message_stop"}\n\n'

            return ProviderResult(media_type="text/event-stream", stream=chunks())
        return ProviderResult(
            body={
                "id": "msg_fake",
                "type": "message",
                "role": "assistant",
                "model": payload["model"],
                "content": [{"type": "text", "text": "pong"}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
        )


def make_gateway(
    tmp_path: Path, log: list[dict[str, Any]], errors: dict[str, ProviderError] | None = None
) -> tuple[Any, GatewayRuntime, str]:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        'default_provider = "deepseek"\ngateway_port = 19001\nverify_oauth_on_startup = false\n',
        encoding="utf-8",
    )
    store = ConfigStore(config_path)
    creds = CredentialStore(tmp_path / "home")
    errors = errors or {}

    def factory(name: str, cfg: Any) -> ProviderAdapter:
        return FakeProvider(name, log, error=errors.get(name))

    runtime = GatewayRuntime(
        config_store=store,
        credential_store=creds,
        provider_factory=factory,
        home=tmp_path / "home",
        verify_at_startup=False,
    )
    app = create_app(runtime)
    token = runtime.token()
    return app, runtime, token


def client_for(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@pytest.mark.asyncio
async def test_auth_accepts_bearer_and_x_api_key_and_rejects_missing(tmp_path: Path) -> None:
    log: list[dict[str, Any]] = []
    app, _runtime, token = make_gateway(tmp_path, log)
    async with client_for(app) as client:
        for headers in (
            {"Authorization": f"Bearer {token}"},
            {"x-api-key": token},
            {"Authorization": f"Bearer {token}", "x-api-key": "wrong"},
        ):
            response = await client.get("/v1/models", headers=headers)
            assert response.status_code == 200
        missing = await client.get("/v1/models")
        assert missing.status_code == 401
        assert missing.json()["type"] == "error"
        assert missing.json()["error"]["type"] == "authentication_error"
        wrong = await client.get("/v1/models", headers={"Authorization": "Bearer wrong"})
        assert wrong.status_code == 401
        assert token not in wrong.text


@pytest.mark.asyncio
async def test_models_order_and_both_providers_present(tmp_path: Path) -> None:
    log: list[dict[str, Any]] = []
    app, _, token = make_gateway(tmp_path, log)
    async with client_for(app) as client:
        response = await client.get("/v1/models", headers={"x-api-key": token})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data[0]["id"] == "claude-sonnet-5-5"
    assert data[0]["provider"] == "deepseek"
    assert "/" not in data[0]["id"]
    assert data[0]["type"] == "model"
    assert data[0]["anthropic_family_tier"] == "sonnet"
    ids = [row["id"] for row in data]
    assert "deepseek/deepseek-flash" in ids
    assert "deepseek/deepseek-v4-pro" in ids
    assert "openai/claude-opus-5-5" in ids
    assert "openai/gpt-6.2-sol" in ids
    assert response.json()["first_id"] == data[0]["id"]


@pytest.mark.asyncio
async def test_messages_routes_prefix_and_default_and_unknown_headers(tmp_path: Path) -> None:
    log: list[dict[str, Any]] = []
    app, _, token = make_gateway(tmp_path, log)
    headers = {
        "x-api-key": token,
        "anthropic-version": "not-a-real-version",
        "anthropic-beta": "some-future-beta,another-unknown-beta",
    }
    body = {
        "model": "openai/gpt-6.2-sol",
        "max_tokens": 4,
        "messages": [{"role": "user", "content": "hi"}],
    }
    async with client_for(app) as client:
        response = await client.post("/v1/messages", headers=headers, json=body)
        assert response.status_code == 200, response.text
        assert response.json()["content"][0]["text"] == "pong"
        assert log[-1]["provider"] == "openai"
        assert log[-1]["upstream_model"] == "gpt-6.2-sol"
        body["model"] = "claude-opus-5-5"
        await client.post("/v1/messages", headers={"Authorization": f"Bearer {token}"}, json=body)
        assert log[-1]["provider"] == "deepseek"
        assert log[-1]["upstream_model"] == "deepseek-v4-pro"
        body["model"] = "deepseek/deepseek-flash"
        await client.post("/v1/messages", headers={"x-api-key": token}, json=body)
        assert log[-1]["provider"] == "deepseek"
        assert log[-1]["upstream_model"] == "deepseek-flash"
        body["model"] = "openai/claude-haiku-5-5"
        await client.post("/v1/messages", headers={"x-api-key": token}, json=body)
        assert log[-1]["provider"] == "openai"
        assert log[-1]["upstream_model"] == "gpt-6.2-sol"


@pytest.mark.asyncio
async def test_minimal_test_connection_request_returns_valid_json(tmp_path: Path) -> None:
    log: list[dict[str, Any]] = []
    app, _, token = make_gateway(tmp_path, log)
    async with client_for(app) as client:
        response = await client.post(
            "/v1/messages",
            headers={"x-api-key": token},
            json={
                "model": "deepseek/claude-sonnet-5-5",
                "max_tokens": 1,
                "messages": [{"role": "user", "content": "ping"}],
            },
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["type"] == "message" and payload["role"] == "assistant"
    assert log[-1]["provider"] == "deepseek"
    assert log[-1]["stream"] is False


@pytest.mark.asyncio
async def test_streaming_messages_response(tmp_path: Path) -> None:
    log: list[dict[str, Any]] = []
    app, _, token = make_gateway(tmp_path, log)
    body = {
        "model": "deepseek/deepseek-flash",
        "stream": True,
        "max_tokens": 4,
        "messages": [{"role": "user", "content": "hi"}],
    }
    async with client_for(app) as client:
        response = await client.post("/v1/messages", headers={"x-api-key": token}, json=body)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: message_start" in response.text
    assert "event: message_stop" in response.text
    assert log[-1]["stream"] is True


@pytest.mark.asyncio
async def test_provider_errors_and_validation_use_anthropic_envelopes(tmp_path: Path) -> None:
    log: list[dict[str, Any]] = []
    app, _, token = make_gateway(
        tmp_path,
        log,
        {
            "deepseek": ProviderError(
                "usage limit",
                status_code=429,
                error_type="rate_limit_error",
                code="limit",
                param="tools",
            )
        },
    )
    async with client_for(app) as client:
        response = await client.post(
            "/v1/messages",
            headers={"x-api-key": token},
            json={
                "model": "deepseek/deepseek-flash",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert response.status_code == 429
        error = response.json()["error"]
        assert error == {
            "type": "rate_limit_error",
            "message": "usage limit",
            "code": "limit",
            "param": "tools",
        }
        invalid = await client.post(
            "/v1/messages",
            headers={"x-api-key": token, "content-type": "application/json"},
            content=b"not json",
        )
        assert invalid.status_code == 400
        assert invalid.json()["type"] == "error"


@pytest.mark.asyncio
async def test_hot_config_switch_changes_default_provider_without_restart(tmp_path: Path) -> None:
    log: list[dict[str, Any]] = []
    app, runtime, token = make_gateway(tmp_path, log)
    body = {
        "model": "claude-sonnet-5-5",
        "max_tokens": 3,
        "messages": [{"role": "user", "content": "hi"}],
    }
    async with client_for(app) as client:
        await client.post("/v1/messages", headers={"x-api-key": token}, json=body)
        assert log[-1]["provider"] == "deepseek"
        config_path = runtime.config_store.path
        config_path.write_text(
            'default_provider = "openai"\ngateway_port = 19001\nverify_oauth_on_startup = false\n',
            encoding="utf-8",
        )
        import os

        stat = config_path.stat()
        os.utime(config_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        await client.post("/v1/messages", headers={"x-api-key": token}, json=body)
        assert log[-1]["provider"] == "openai"


@pytest.mark.asyncio
async def test_health_and_warmup_probe_need_no_auth(tmp_path: Path) -> None:
    log: list[dict[str, Any]] = []
    app, _, _token = make_gateway(tmp_path, log)
    async with client_for(app) as client:
        assert (await client.get("/healthz")).status_code == 200
        assert (await client.get("/api/hello")).status_code == 200
        assert (await client.head("/api/hello")).status_code == 200
        assert (await client.get("/v1/does-not-exist")).status_code == 404


@pytest.mark.asyncio
async def test_body_limit_returns_413(tmp_path: Path) -> None:
    log: list[dict[str, Any]] = []
    app, runtime, token = make_gateway(tmp_path, log)
    config_path = runtime.config_store.path
    config_path.write_text(
        'default_provider = "deepseek"\nmax_body_bytes = 1024\nverify_oauth_on_startup = false\n',
        encoding="utf-8",
    )
    import os

    stat = config_path.stat()
    os.utime(config_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    async with client_for(app) as client:
        response = await client.post(
            "/v1/messages",
            headers={"x-api-key": token},
            content=b"{" + b" " * 2000 + b"}",
        )
    assert response.status_code == 413
    assert response.json()["error"]["type"] == "invalid_request_error"


@pytest.mark.asyncio
async def test_real_openai_adapter_through_messages_surface(tmp_path: Path) -> None:
    """Exercise routing + translation + SSE conversion together, with HTTP mocked."""

    home = tmp_path / "home"
    store = CredentialStore(home)
    now = utcnow()
    store.save_credentials(
        CredentialRecord(
            client_id="oaiapp_integration",
            ext_agent_host_id="urn:uuid:00000000-0000-4000-8000-000000000001",
            access_token="access-integration",
            refresh_token="refresh-integration",
            token_type="Bearer",
            expires_in=3600,
            expires_at=format_timestamp(now + timedelta(seconds=3600)),
            saved_at=format_timestamp(now),
            scopes=("openid", CHATGPT_SCOPE),
        )
    )
    seen: list[httpx.Request] = []
    call = {
        "type": "function_call",
        "id": "fc_int",
        "call_id": "call_int",
        "name": "get_weather",
        "namespace": "ponte",
        "arguments": '{"city":"Istanbul"}',
    }
    upstream_events = [
        {"type": "response.created", "response": {"id": "resp_int", "status": "in_progress"}},
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": {**call, "arguments": ""},
        },
        {
            "type": "response.function_call_arguments.delta",
            "output_index": 0,
            "delta": '{"city":"Istanbul"}',
        },
        {"type": "response.output_item.done", "output_index": 0, "item": call},
        {
            "type": "response.completed",
            "response": {
                "id": "resp_int",
                "status": "completed",
                "output": [call],
                "usage": {"input_tokens": 25, "output_tokens": 7},
            },
        },
    ]
    upstream_sse = b"".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
        for event in upstream_events
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            content=upstream_sse,
            headers={"content-type": "text/event-stream", "x-request-id": "req_integration"},
        )

    config_path = tmp_path / "config.toml"
    config_store = ConfigStore(config_path)

    def factory(name: str, config: Any) -> ProviderAdapter:
        if name == "openai":
            return OpenAIProvider(
                config,
                store,
                async_client_factory=lambda: httpx.AsyncClient(
                    transport=httpx.MockTransport(handler)
                ),
            )
        return FakeProvider(name, [])

    runtime = GatewayRuntime(
        config_store=config_store,
        credential_store=store,
        provider_factory=factory,
        home=home,
        verify_at_startup=False,
    )
    app = create_app(runtime)
    token = runtime.token()
    body = {
        "model": "openai/claude-sonnet-5-5",
        "max_tokens": 10,
        "temperature": 0.9,
        "stream": True,
        "tools": [
            {
                "name": "get_weather",
                "description": "Get weather",
                "input_schema": {
                    "type": "object",
                    "properties": {"city": {"type": "string"}},
                    "required": ["city"],
                },
            }
        ],
        "messages": [{"role": "user", "content": "Use the get_weather tool for Istanbul."}],
    }
    async with client_for(app) as client:
        response = await client.post("/v1/messages", headers={"x-api-key": token}, json=body)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers.get("request-id") == "req_integration"
    assert "event: message_start" in response.text
    assert '"type":"tool_use"' in response.text
    assert "event: message_stop" in response.text
    assert len(seen) == 1
    assert seen[0].url.path == "/v1/responses"
    assert seen[0].headers["authorization"] == "Bearer access-integration"
    sent = json.loads(seen[0].content)
    assert sent["model"] == "gpt-6.2-sol"
    assert sent["store"] is False
    assert sent["stream"] is True
    assert "temperature" not in sent and "max_tokens" not in sent
    assert sent["tools"][0]["type"] == "namespace"
    assert sent["tools"][0]["tools"][0]["name"] == "get_weather"
