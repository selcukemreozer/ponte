from __future__ import annotations

import json
from collections.abc import AsyncIterator

import pytest

from allcode.streaming import (
    AnthropicStreamTranslator,
    ResponsesStreamError,
    aggregate_events,
    iter_sse_json,
    translate_sse_bytes,
)
from allcode.translate import DEFAULT_TOOL_NAMESPACE, build_responses_request


def created(response_id: str = "resp_test") -> dict:
    return {"type": "response.created", "response": {"id": response_id, "status": "in_progress"}}


def completed(output: list[dict], usage: dict | None = None) -> dict:
    return {
        "type": "response.completed",
        "response": {
            "id": "resp_test",
            "status": "completed",
            "output": output,
            "usage": usage or {"input_tokens": 12, "output_tokens": 3},
        },
    }


def text_events() -> list[dict]:
    message = {
        "id": "msg_item",
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": "Hello world"}],
    }
    return [
        created(),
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
            "delta": "Hello ",
        },
        {
            "type": "response.output_text.delta",
            "output_index": 0,
            "content_index": 0,
            "delta": "world",
        },
        {
            "type": "response.output_text.done",
            "output_index": 0,
            "content_index": 0,
            "text": "Hello world",
        },
        {"type": "response.output_item.done", "output_index": 0, "item": message},
        completed(
            [message],
            {
                "input_tokens": 100,
                "output_tokens": 5,
                "input_tokens_details": {"cached_tokens": 20},
            },
        ),
    ]


def consume(events: list[dict], **kwargs) -> tuple[list[dict], AnthropicStreamTranslator]:
    translator = AnthropicStreamTranslator(requested_model="deepseek/claude-sonnet-5-5", **kwargs)
    out: list[dict] = []
    for event in events:
        out.extend(translator.handle_event(event))
    out.extend(translator.finish())
    return out, translator


def test_text_stream_matches_messages_event_sequence() -> None:
    events, translator = consume(text_events())
    types = [event["type"] for event in events]
    assert types[0] == "message_start"
    assert events[0]["message"]["model"] == "deepseek/claude-sonnet-5-5"
    assert types.count("content_block_start") == 1
    assert types.count("content_block_delta") == 2
    assert types[-2:] == ["message_delta", "message_stop"]
    message = aggregate_events(events)
    assert message["content"] == [{"type": "text", "text": "Hello world"}]
    assert message["stop_reason"] == "end_turn"
    assert message["usage"]["input_tokens"] == 80
    assert message["usage"]["cache_read_input_tokens"] == 20
    assert message["usage"]["output_tokens"] == 5
    assert translator.completed


def function_events() -> list[dict]:
    call = {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "get_weather",
        "namespace": DEFAULT_TOOL_NAMESPACE,
        "arguments": '{"city":"Istanbul"}',
        "status": "completed",
    }
    return [
        created(),
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": {**call, "arguments": ""},
        },
        {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": '{"city":'},
        {
            "type": "response.function_call_arguments.delta",
            "output_index": 0,
            "delta": '"Istanbul"}',
        },
        {
            "type": "response.function_call_arguments.done",
            "output_index": 0,
            "arguments": call["arguments"],
        },
        {"type": "response.output_item.done", "output_index": 0, "item": call},
        completed([call]),
    ]


def test_function_call_stream_and_tool_use_result() -> None:
    events, _ = consume(function_events(), original_tool_names={"get_weather"})
    start = next(event for event in events if event["type"] == "content_block_start")
    assert start["content_block"] == {
        "type": "tool_use",
        "id": "call_1",
        "name": "get_weather",
        "input": {},
    }
    json_deltas = [
        event["delta"]["partial_json"]
        for event in events
        if event["type"] == "content_block_delta" and event["delta"]["type"] == "input_json_delta"
    ]
    assert json_deltas == ['{"city":', '"Istanbul"}']
    message = aggregate_events(events)
    assert message["stop_reason"] == "tool_use"
    assert message["content"] == [
        {
            "type": "tool_use",
            "id": "call_1",
            "name": "get_weather",
            "input": {"city": "Istanbul"},
        }
    ]


def test_namespaced_function_name_falls_back_to_original_tool() -> None:
    events = function_events()
    events[1]["item"]["name"] = "allcode.get_weather"
    events[-2]["item"]["name"] = "allcode.get_weather"
    events[-1] = completed([events[-2]["item"]])
    out, _ = consume(events, original_tool_names={"get_weather"}, tool_namespace="allcode")
    start = next(event for event in out if event["type"] == "content_block_start")
    assert start["content_block"]["name"] == "get_weather"


def test_reasoning_signature_can_be_replayed() -> None:
    reasoning = {
        "type": "reasoning",
        "id": "rs_1",
        "summary": [{"type": "summary_text", "text": "Thinking about weather"}],
        "encrypted_content": "opaque",
    }
    call = {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_2",
        "name": "get_weather",
        "namespace": "allcode",
        "arguments": '{"city":"Ankara"}',
    }
    events = [
        created(),
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": {**reasoning, "summary": [], "encrypted_content": None},
        },
        {
            "type": "response.reasoning_summary_text.delta",
            "output_index": 0,
            "delta": "Thinking about weather",
        },
        {"type": "response.output_item.done", "output_index": 0, "item": reasoning},
        {"type": "response.output_item.added", "output_index": 1, "item": call},
        {
            "type": "response.function_call_arguments.delta",
            "output_index": 1,
            "delta": call["arguments"],
        },
        {"type": "response.output_item.done", "output_index": 1, "item": call},
        completed([reasoning, call]),
    ]
    out, _ = consume(events, original_tool_names={"get_weather"}, tool_namespace="allcode")
    message = aggregate_events(out)
    thinking, tool = message["content"]
    assert thinking["type"] == "thinking"
    assert thinking["thinking"] == "Thinking about weather"
    assert thinking["signature"]
    assert tool["type"] == "tool_use"
    followup = build_responses_request(
        {
            "model": "m",
            "messages": [
                {"role": "assistant", "content": [thinking, tool]},
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "call_2", "content": "sunny"}
                    ],
                },
            ],
        },
        upstream_model="m",
    )
    assert followup["input"][0] == reasoning
    assert followup["input"][1]["type"] == "function_call"
    assert followup["input"][2]["type"] == "function_call_output"


def test_incomplete_stream_is_not_reported_as_success() -> None:
    translator = AnthropicStreamTranslator(requested_model="m")
    with pytest.raises(ResponsesStreamError):
        for event in [
            created(),
            {
                "type": "response.output_text.delta",
                "output_index": 0,
                "content_index": 0,
                "delta": "partial",
            },
        ]:
            translator.handle_event(event)
        translator.finish()

    failed = AnthropicStreamTranslator(requested_model="m")
    events = failed.handle_event(
        {
            "type": "response.incomplete",
            "response": {"incomplete_details": {"reason": "max_output_tokens"}},
        }
    )
    assert failed.failed
    assert failed.error is not None
    assert events[-1]["type"] == "error"


def test_failed_stream_emits_error_without_message_stop() -> None:
    failed = AnthropicStreamTranslator(requested_model="m")
    events = failed.handle_event(
        {
            "type": "response.failed",
            "response": {"error": {"code": "rate_limit", "message": "slow down"}},
        }
    )
    assert [event["type"] for event in events] == ["error"]
    assert events[0]["error"]["message"] == "slow down"
    assert not failed.completed


async def _lines(events: list[dict]) -> AsyncIterator[str]:
    for event in events:
        yield f"event: {event['type']}"
        yield "data: " + json.dumps(event)
        yield ""


async def _collect_bytes(events: list[dict]) -> bytes:
    chunks: list[bytes] = []
    async for chunk in translate_sse_bytes(
        _lines(events), requested_model="deepseek/claude-sonnet-5-5"
    ):
        chunks.append(chunk)
    return b"".join(chunks)


@pytest.mark.asyncio
async def test_sse_bytes_roundtrip_and_parser() -> None:
    raw = await _collect_bytes(text_events())
    text = raw.decode()
    assert "event: message_start" in text
    assert '"type":"text_delta"' in text
    assert text.rstrip().endswith('data: {"type":"message_stop"}')
    # Parser also accepts comments, CRLF-normalized lines and [DONE].
    chunks = [
        "event: response.created",
        'data: {"type": "response.created"}',
        "",
        ": ping",
        "data: [DONE]",
        "",
    ]

    async def source() -> AsyncIterator[str]:
        for line in chunks:
            yield line

    values = [event async for event in iter_sse_json(source())]
    assert values == [{"type": "response.created"}]


@pytest.mark.asyncio
async def test_truncated_sse_bytes_end_with_error_event() -> None:
    async def broken() -> AsyncIterator[str]:
        for event in text_events()[:-1]:
            yield f"data: {json.dumps(event)}"
            yield ""

    raw = b""
    async for chunk in translate_sse_bytes(broken(), requested_model="m"):
        raw += chunk
    assert b"event: error" in raw
    assert b"event: message_stop" not in raw
