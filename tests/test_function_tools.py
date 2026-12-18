"""Contract tests for the critical top-level vs namespace function-tool probe.

The live probes require an interactive `gw login openai` and are not enabled in
normal unit test runs. Offline tests cover the exact request shapes, streamed
function_call events, function_call_output follow-up, and final answer.
"""

from __future__ import annotations

import pytest

from allcode.streaming import AnthropicStreamTranslator, aggregate_events
from allcode.translate import DEFAULT_TOOL_NAMESPACE, build_responses_request, build_tools


def weather_tool() -> dict:
    return {
        "name": "get_weather",
        "description": "Return current weather for a city.",
        "input_schema": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
            "additionalProperties": False,
        },
    }


def test_top_level_probe_request_shape_is_exactly_top_level_function() -> None:
    body = {
        "model": "gpt-test",
        "input": "Use get_weather for Istanbul.",
        "tools": [weather_tool_for_responses()],
        "store": False,
        "stream": True,
    }
    assert body["tools"][0]["type"] == "function"
    assert body["tools"][0]["name"] == "get_weather"
    assert "tools" not in body["tools"][0]


def weather_tool_for_responses() -> dict:
    return {
        "type": "function",
        "name": "get_weather",
        "description": "Return current weather for a city.",
        "parameters": weather_tool()["input_schema"],
        "strict": False,
    }


def test_namespace_probe_request_shape_groups_function_tool() -> None:
    tools, names, namespaced = build_tools([weather_tool()], tool_format="namespace")
    assert names == {"get_weather"}
    assert namespaced is True
    assert len(tools) == 1
    assert tools[0]["type"] == "namespace"
    assert tools[0]["name"] == DEFAULT_TOOL_NAMESPACE
    assert tools[0]["tools"] == [weather_tool_for_responses()]


def test_default_translator_uses_researched_namespace_format() -> None:
    body = {
        "model": "claude-sonnet-5-5",
        "tools": [weather_tool()],
        "messages": [{"role": "user", "content": "Weather in Istanbul?"}],
    }
    translated = build_responses_request(body, upstream_model="deepseek-flash")
    assert translated["store"] is False
    assert translated["stream"] is True
    assert translated["tools"][0]["type"] == "namespace"
    assert translated["tools"][0]["name"] == DEFAULT_TOOL_NAMESPACE
    assert translated["tools"][0]["tools"][0]["name"] == "get_weather"


def _single_call_events() -> list[dict]:
    call = {
        "type": "function_call",
        "id": "fc_probe",
        "call_id": "call_probe",
        "name": "get_weather",
        "namespace": DEFAULT_TOOL_NAMESPACE,
        "arguments": '{"city":"Istanbul"}',
    }
    return [
        {"type": "response.created", "response": {"id": "resp_probe", "status": "in_progress"}},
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
        {
            "type": "response.function_call_arguments.done",
            "output_index": 0,
            "arguments": call["arguments"],
        },
        {"type": "response.output_item.done", "output_index": 0, "item": call},
        {
            "type": "response.completed",
            "response": {
                "id": "resp_probe",
                "status": "completed",
                "output": [call],
                "usage": {"input_tokens": 20, "output_tokens": 7},
            },
        },
    ]


def _final_text_events() -> list[dict]:
    message = {
        "id": "msg_final",
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": "Istanbul is sunny and 22°C."}],
    }
    return [
        {"type": "response.created", "response": {"id": "resp_final", "status": "in_progress"}},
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
            "delta": "Istanbul is sunny and 22°C.",
        },
        {"type": "response.output_item.done", "output_index": 0, "item": message},
        {
            "type": "response.completed",
            "response": {
                "id": "resp_final",
                "status": "completed",
                "output": [message],
                "usage": {"input_tokens": 40, "output_tokens": 9},
            },
        },
    ]


def _translate(events: list[dict]) -> tuple[list[dict], dict]:
    translator = AnthropicStreamTranslator(
        requested_model="deepseek/claude-sonnet-5-5",
        original_tool_names={"get_weather"},
        tool_namespace="allcode",
    )
    out: list[dict] = []
    for event in events:
        out.extend(translator.handle_event(event))
    out.extend(translator.finish())
    return out, aggregate_events(out)


def test_single_tool_call_and_function_call_output_schema() -> None:
    _events, message = _translate(_single_call_events())
    assert message["stop_reason"] == "tool_use"
    block = message["content"][0]
    assert block["type"] == "tool_use"
    assert block["id"] == "call_probe"
    assert block["name"] == "get_weather"
    assert block["input"] == {"city": "Istanbul"}

    followup = {
        "model": "claude-sonnet-5-5",
        "tools": [weather_tool()],
        "messages": [
            {"role": "user", "content": "Weather in Istanbul?"},
            {"role": "assistant", "content": message["content"]},
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "call_probe",
                        "content": '{"temperature_c":22,"condition":"sunny"}',
                    }
                ],
            },
        ],
    }
    out = build_responses_request(followup, upstream_model="deepseek-flash")
    output_item = next(item for item in out["input"] if item.get("type") == "function_call_output")
    assert output_item == {
        "type": "function_call_output",
        "call_id": "call_probe",
        "output": '{"temperature_c":22,"condition":"sunny"}',
    }
    # The assistant's function_call is replayed with the same call_id and namespace.
    replayed_call = next(item for item in out["input"] if item.get("type") == "function_call")
    assert replayed_call["call_id"] == "call_probe"
    assert replayed_call["namespace"] == DEFAULT_TOOL_NAMESPACE
    assert out["tools"][0]["type"] == "namespace"


def test_multi_step_tool_call_to_final_answer_contract() -> None:
    _, first = _translate(_single_call_events())
    report = first["content"][0]["input"]
    assert report["city"] == "Istanbul"
    _, final = _translate(_final_text_events())
    assert final["stop_reason"] == "end_turn"
    assert final["content"][0]["type"] == "text"
    assert "sunny" in final["content"][0]["text"]


@pytest.mark.skipif(
    not __import__("os").environ.get("ALLCODE_LIVE_PROBE"),
    reason="live OAuth tool-format probes require `gw login openai` and ALLCODE_LIVE_PROBE=1",
)
def test_live_probe_is_opt_in() -> None:
    # The script is the authoritative live harness; see scripts/probe_tool_format.py.
    from pathlib import Path

    assert Path("scripts/probe_tool_format.py").exists()
