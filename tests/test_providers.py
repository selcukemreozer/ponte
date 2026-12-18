from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from ponte.auth.token_store import (
    CHATGPT_SCOPE,
    CredentialRecord,
    CredentialStore,
    format_timestamp,
    utcnow,
)
from ponte.config import parse_config
from ponte.errors import ProviderError, ProviderUnavailableError, TranslationError
from ponte.models import gateway_model_entries
from ponte.providers._http import deepseek_messages_url
from ponte.providers.base import ModelInfo
from ponte.providers.deepseek import DeepSeekProvider, validate_deepseek_payload
from ponte.providers.openai_oauth import OpenAIProvider
from ponte.routing import route_model


def _weather_tool() -> dict:
    return {
        "name": "get_weather",
        "description": "Get weather",
        "input_schema": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    }


def _openai_events() -> list[dict]:
    call = {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "get_weather",
        "namespace": "ponte",
        "arguments": '{"city":"Istanbul"}',
    }
    return [
        {"type": "response.created", "response": {"id": "resp_1", "status": "in_progress"}},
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
                "id": "resp_1",
                "status": "completed",
                "output": [call],
                "usage": {"input_tokens": 20, "output_tokens": 5},
            },
        },
    ]


def _sse(events: list[dict]) -> bytes:
    return b"".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode() for event in events
    )


def _messages() -> dict:
    return {
        "model": "deepseek/claude-sonnet-5-5",
        "max_tokens": 256,
        "temperature": 0.2,
        "stream": True,
        "tools": [_weather_tool()],
        "messages": [{"role": "user", "content": "What is the weather in Istanbul?"}],
    }


def _make_openai_store(tmp_path: Path, *, expires_in: int = 3600) -> CredentialStore:
    store = CredentialStore(tmp_path)
    now = utcnow()
    store.save_credentials(
        CredentialRecord(
            client_id="oaiapp_provider",
            ext_agent_host_id="urn:uuid:00000000-0000-4000-8000-000000000001",
            access_token="oauth-access",
            refresh_token="oauth-refresh",
            token_type="Bearer",
            expires_in=expires_in,
            expires_at=format_timestamp(now + timedelta(seconds=expires_in)),
            saved_at=format_timestamp(now),
            scopes=("openid", CHATGPT_SCOPE),
        )
    )
    return store


def test_route_model_prefixes_and_default() -> None:
    config = parse_config({})
    assert route_model("deepseek/deepseek-v4-pro", config).upstream_model == "deepseek-v4-pro"
    assert route_model("openai/gpt-x", config).provider == "openai"
    no_prefix = route_model("claude-opus-5-5", config)
    assert no_prefix.provider == "deepseek"
    assert no_prefix.upstream_model == "deepseek-v4-pro"
    assert not no_prefix.explicit_prefix
    assert route_model("deepseek/claude-opus-5-5", config).upstream_model == "deepseek-v4-pro"
    assert route_model("deepseek/claude-haiku-5-5", config).upstream_model == "deepseek-flash"
    assert (
        route_model("openai/claude-gateway-gpt-6.3-astra", config).upstream_model == "gpt-6.3-astra"
    )
    assert (
        route_model("deepseek/claude-gateway-deepseek-flash", config).upstream_model
        == "deepseek-flash"
    )
    assert route_model("openai/claude-gateway-6.3-astra", config).upstream_model == "gpt-6.3-astra"
    openai_config = parse_config({"default_provider": "openai"})
    assert route_model("claude-gateway-6.3-astra", openai_config).upstream_model == "gpt-6.3-astra"
    assert route_model("claude-gateway-flash", config).upstream_model == "deepseek-flash"


def test_gateway_model_list_starts_with_discoverable_active_model() -> None:
    config = parse_config({})
    native = {
        "deepseek": [
            ModelInfo("deepseek-flash", "DeepSeek Flash"),
            ModelInfo("deepseek-v4-pro", "DeepSeek V4 Pro"),
        ],
        "openai": [ModelInfo("gpt-6.2-sol", "GPT-6.2 Sol")],
    }
    entries = gateway_model_entries(config, native)
    ids = [entry["id"] for entry in entries]
    assert ids[0] == "claude-sonnet-5-5"
    assert "/" not in ids[0]
    assert "claude" in ids[0]
    assert entries[0]["is_family_default"] is True
    assert "deepseek/deepseek-flash" in ids
    assert "deepseek/deepseek-v4-pro" in ids
    assert "openai/gpt-6.2-sol" in ids
    assert "openai/claude-opus-5-5" in ids
    assert "openai/claude-gateway-6.2-sol" in ids
    assert "claude-gateway-flash" in ids
    wrapper = next(entry for entry in entries if entry["id"] == "openai/claude-gateway-6.2-sol")
    assert wrapper["display_name"] == "OpenAI · GPT-6.2 Sol"
    assert wrapper["upstream_model"] == "gpt-6.2-sol"
    assert route_model(wrapper["id"], config).upstream_model == "gpt-6.2-sol"
    assert route_model("claude-gateway-flash", config).upstream_model == "deepseek-flash"
    assert len(ids) == len(set(ids))
    assert entries[0]["upstream_model"] == route_model(ids[0], config).upstream_model


def test_gateway_model_list_puts_default_provider_first() -> None:
    config = parse_config({"default_provider": "openai"})
    entries = gateway_model_entries(
        config, {"openai": [ModelInfo("gpt-6.3-astra", "GPT-6.3-Astra")], "deepseek": []}
    )
    assert entries[0]["id"] == "claude-sonnet-5-5"
    assert entries[0]["provider"] == "openai"
    ids = [entry["id"] for entry in entries]
    assert "openai/claude-opus-5-5" not in ids
    assert "deepseek/claude-opus-5-5" in ids
    assert "claude-gateway-6.3-astra" in ids
    assert "openai/claude-gateway-6.3-astra" not in ids
    wrapper = next(entry for entry in entries if entry["id"] == "claude-gateway-6.3-astra")
    assert wrapper["upstream_model"] == "gpt-6.3-astra"
    assert route_model(wrapper["id"], config).upstream_model == "gpt-6.3-astra"


def test_desktop_discovery_ids_avoid_other_vendor_names() -> None:
    config = parse_config({"default_provider": "openai"})
    entries = gateway_model_entries(
        config,
        {
            "openai": [
                ModelInfo("gpt-6.3-astra", "GPT-6.3-Astra"),
                ModelInfo("gpt-6.2-sol", "GPT-6.2-Sol"),
            ],
            "deepseek": [ModelInfo("deepseek-flash", "DeepSeek Flash")],
        },
    )
    # Desktop's recognizer rejects any ID containing another vendor's name.
    desktop_ids = [entry["id"] for entry in entries if "/" not in entry["id"]]
    assert desktop_ids[0] == "claude-sonnet-5-5"
    assert "claude-gateway-6.3-astra" in desktop_ids
    for model_id in desktop_ids:
        lowered = model_id.lower()
        assert "claude" in lowered or "anthropic" in lowered
        for vendor in ("openai", "deepseek", "gpt"):
            assert vendor not in lowered


def test_deepseek_url_normalization() -> None:
    assert (
        deepseek_messages_url("https://api.deepseek.com/anthropic")
        == "https://api.deepseek.com/anthropic/v1/messages"
    )
    assert (
        deepseek_messages_url("https://api.deepseek.com/anthropic/v1")
        == "https://api.deepseek.com/anthropic/v1/messages"
    )
    assert (
        deepseek_messages_url("https://api.deepseek.com/anthropic/v1/messages")
        == "https://api.deepseek.com/anthropic/v1/messages"
    )


def test_deepseek_missing_key_is_clear() -> None:
    config = parse_config({})
    provider = DeepSeekProvider(config, environ={})
    with pytest.raises(ProviderUnavailableError, match="DEEPSEEK_API_KEY"):
        import asyncio

        asyncio.run(
            provider.create_message(_messages(), upstream_model="deepseek-flash", stream=True)
        )


@pytest.mark.asyncio
async def test_deepseek_nonstream_passthrough_and_model_mapping() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "id": "msg_ds",
                "type": "message",
                "role": "assistant",
                "model": "deepseek-flash",
                "content": [{"type": "text", "text": "ok"}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 3, "output_tokens": 1},
            },
        )

    config = parse_config({})
    provider = DeepSeekProvider(
        config,
        async_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        environ={"DEEPSEEK_API_KEY": "deepseek-secret"},
    )
    payload = _messages()
    payload["stream"] = False
    result = await provider.create_message(payload, upstream_model="deepseek-flash", stream=False)
    assert result.body is not None and result.body["model"] == "deepseek-flash"
    request = seen[0]
    assert str(request.url) == "https://api.deepseek.com/anthropic/v1/messages"
    assert request.headers["authorization"] == "Bearer deepseek-secret"
    sent = json.loads(request.content)
    assert sent["model"] == "deepseek-flash"
    assert sent["stream"] is False
    assert sent["temperature"] == 0.2  # DeepSeek supports native Messages fields.
    assert sent["tools"][0]["name"] == "get_weather"
    assert "namespace" not in sent["tools"][0]
    assert "store" not in sent and "input" not in sent


@pytest.mark.asyncio
async def test_deepseek_stream_passthrough_is_byte_identical() -> None:
    upstream_sse = (
        b'event: message_start\ndata: {"type":"message_start","message":{}}\n\n'
        b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, content=upstream_sse, headers={"content-type": "text/event-stream"}
        )

    provider = DeepSeekProvider(
        parse_config({}),
        async_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        environ={"DEEPSEEK_API_KEY": "deepseek-secret"},
    )
    result = await provider.create_message(
        _messages(), upstream_model="deepseek-flash", stream=True
    )
    assert result.is_streaming and result.stream is not None
    body = b"".join([chunk async for chunk in result.stream])
    assert body == upstream_sse
    assert json.loads(seen[0].content)["stream"] is True


@pytest.mark.asyncio
async def test_deepseek_error_shape_is_preserved_as_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "type": "error",
                "error": {"type": "invalid_request_error", "message": "bad tool"},
            },
        )

    provider = DeepSeekProvider(
        parse_config({}),
        async_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        environ={"DEEPSEEK_API_KEY": "secret"},
    )
    with pytest.raises(ProviderError) as error:
        await provider.create_message(_messages(), upstream_model="deepseek-flash", stream=True)
    assert error.value.status_code == 400
    assert error.value.error_type == "invalid_request_error"
    assert str(error.value) == "bad tool"


def test_deepseek_unsupported_blocks_are_clear_but_documents_pass() -> None:
    payload = _messages()
    payload["messages"] = [
        {"role": "assistant", "content": [{"type": "redacted_thinking", "data": "x"}]}
    ]
    with pytest.raises(TranslationError, match="redacted_thinking"):
        validate_deepseek_payload(payload)
    payload["messages"] = [
        {
            "role": "user",
            "content": [
                {
                    "type": "document",
                    "source": {"type": "text", "media_type": "text/plain", "data": "hello"},
                }
            ],
        }
    ]
    validate_deepseek_payload(payload)  # current DeepSeek docs support this form
    payload["messages"][0]["role"] = "assistant"
    with pytest.raises(TranslationError, match="document"):
        validate_deepseek_payload(payload)


@pytest.mark.asyncio
async def test_openai_provider_streams_anthropic_and_enforces_responses_fields() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, content=_sse(_openai_events()), headers={"content-type": "text/event-stream"}
        )

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        store = _make_openai_store(Path(tmp))
        provider = OpenAIProvider(
            parse_config({}),
            store,
            async_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        result = await provider.create_message(
            _messages(), upstream_model="gpt-6.2-sol", stream=True
        )
        assert result.is_streaming and result.stream is not None
        body = b"".join([chunk async for chunk in result.stream]).decode()
    assert "event: message_start" in body
    assert '"type":"tool_use"' in body
    assert "event: message_stop" in body
    sent = json.loads(seen[0].content)
    assert seen[0].url.path == "/v1/responses"
    assert seen[0].headers["authorization"] == "Bearer oauth-access"
    assert sent["store"] is False and sent["stream"] is True
    for forbidden in ("temperature", "top_p", "max_tokens", "max_output_tokens"):
        assert forbidden not in sent
    assert sent["tools"][0]["type"] == "namespace"
    assert sent["tools"][0]["tools"][0]["name"] == "get_weather"


@pytest.mark.asyncio
async def test_openai_nonstream_aggregates_translated_stream() -> None:
    events = _openai_events()[:-1]
    message = {
        "id": "msg_x",
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": "done"}],
    }
    completion = {
        "type": "response.completed",
        "response": {
            "id": "resp_x",
            "status": "completed",
            "output": [message],
            "usage": {"input_tokens": 2, "output_tokens": 1},
        },
    }
    events = [
        {"type": "response.created", "response": {"id": "resp_x", "status": "in_progress"}},
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": {**message, "content": []},
        },
        {
            "type": "response.content_part.added",
            "output_index": 0,
            "content_index": 0,
            "part": {"type": "output_text", "text": ""},
        },
        {
            "type": "response.output_text.delta",
            "output_index": 0,
            "content_index": 0,
            "delta": "done",
        },
        {"type": "response.output_item.done", "output_index": 0, "item": message},
        completion,
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=_sse(events), headers={"content-type": "text/event-stream"}
        )

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        provider = OpenAIProvider(
            parse_config({}),
            _make_openai_store(Path(tmp)),
            async_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        payload = _messages()
        payload["stream"] = False
        result = await provider.create_message(payload, upstream_model="gpt-6.2-sol", stream=False)
    assert result.stream is None
    assert result.body is not None
    assert result.body["type"] == "message"
    assert result.body["content"][0]["text"] == "done"
    assert result.body["stop_reason"] == "end_turn"


@pytest.mark.asyncio
async def test_openai_missing_login_is_a_clear_503() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        provider = OpenAIProvider(parse_config({}), CredentialStore(Path(tmp)))
        with pytest.raises(ProviderUnavailableError, match="ponte login openai") as error:
            await provider.create_message(_messages(), upstream_model="gpt-6.2-sol", stream=True)
    assert error.value.status_code == 503
    assert error.value.code == "openai_not_logged_in"


@pytest.mark.asyncio
async def test_openai_live_model_catalog_and_fallback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "slug": "gpt-6.2-sol",
                            "display_name": "GPT-6.2 Sol",
                            "visibility": "list",
                        },
                        {"slug": "hidden-test", "display_name": "Hidden", "visibility": "hide"},
                    ]
                },
            )
        return httpx.Response(404)

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        provider = OpenAIProvider(
            parse_config({}),
            _make_openai_store(Path(tmp)),
            async_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        models = await provider.list_models()
    assert [model.id for model in models] == ["gpt-6.2-sol"]
    assert models[0].display_name == "GPT-6.2 Sol"
