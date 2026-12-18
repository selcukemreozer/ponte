from __future__ import annotations

import copy

import pytest

from allcode.errors import TranslationError
from allcode.translate import (
    DEFAULT_TOOL_NAMESPACE,
    build_responses_request,
    build_tools,
    decode_reasoning_signature,
    encode_reasoning_item,
    names_from_tools,
)


def weather_tool() -> dict:
    return {
        "name": "get_weather",
        "description": "Get current weather for a city.",
        "input_schema": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
            "additionalProperties": False,
        },
    }


def base_request() -> dict:
    return {
        "model": "deepseek/claude-sonnet-5-5",
        "max_tokens": 512,
        "temperature": 0.5,
        "top_p": 0.8,
        "top_k": 20,
        "stop_sequences": ["STOP"],
        "metadata": {"user_id": "local-user"},
        "thinking": {"type": "enabled", "budget_tokens": 1024},
        "system": [{"type": "text", "text": "You are helpful."}],
        "messages": [{"role": "user", "content": "Hello"}],
    }


def test_mandatory_flags_and_unsupported_fields_removed() -> None:
    out = build_responses_request(base_request(), upstream_model="deepseek-flash")
    assert out["store"] is False
    assert out["stream"] is True
    assert out["include"] == ["reasoning.encrypted_content"]
    for forbidden in (
        "temperature",
        "top_p",
        "top_k",
        "max_tokens",
        "max_output_tokens",
        "stop_sequences",
        "metadata",
        "thinking",
    ):
        assert forbidden not in out
    assert out["instructions"] == "You are helpful."
    assert out["input"] == [{"role": "user", "content": [{"type": "input_text", "text": "Hello"}]}]


def test_system_and_message_roles_are_translated() -> None:
    body = {
        "model": "m",
        "messages": [
            {"role": "system", "content": "Mid-conversation rule."},
            {"role": "user", "content": "Question"},
            {"role": "assistant", "content": [{"type": "text", "text": "Earlier answer"}]},
        ],
    }
    out = build_responses_request(body, upstream_model="upstream")
    assert out["input"][0] == {"role": "developer", "content": "Mid-conversation rule."}
    assert out["input"][1]["role"] == "user"
    assert out["input"][2] == {"role": "assistant", "content": "Earlier answer"}


def test_images_and_content_arrays() -> None:
    import base64

    body = {
        "model": "m",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "What is this?"},
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": base64.b64encode(b"fake-image").decode(),
                        },
                    },
                ],
            }
        ],
    }
    content = build_responses_request(body, upstream_model="upstream")["input"][0]["content"]
    assert content[0] == {"type": "input_text", "text": "What is this?"}
    assert content[1]["type"] == "input_image"
    assert content[1]["image_url"].startswith("data:image/png;base64,")


def test_tool_use_and_tool_result_round_trip() -> None:
    body = {
        "model": "claude-sonnet-5-5",
        "tools": [weather_tool()],
        "messages": [
            {"role": "user", "content": "Weather in Istanbul?"},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "I will check."},
                    {
                        "type": "tool_use",
                        "id": "call_1",
                        "name": "get_weather",
                        "input": {"city": "Istanbul"},
                    },
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "call_1",
                        "content": [{"type": "text", "text": "22C, sunny"}],
                    },
                    {"type": "text", "text": "Answer in one line."},
                ],
            },
        ],
    }
    out = build_responses_request(body, upstream_model="deepseek-flash")
    assert out["tools"][0]["type"] == "namespace"
    assert out["tools"][0]["name"] == DEFAULT_TOOL_NAMESPACE
    assert out["tools"][0]["tools"][0]["name"] == "get_weather"
    assert out["tools"][0]["tools"][0]["parameters"] == weather_tool()["input_schema"]
    assert out["tools"][0]["tools"][0]["strict"] is False
    function_call = next(item for item in out["input"] if item.get("type") == "function_call")
    assert function_call == {
        "type": "function_call",
        "call_id": "call_1",
        "name": "get_weather",
        "arguments": '{"city":"Istanbul"}',
        "namespace": DEFAULT_TOOL_NAMESPACE,
    }
    output = next(item for item in out["input"] if item.get("type") == "function_call_output")
    assert output == {
        "type": "function_call_output",
        "call_id": "call_1",
        "output": "22C, sunny",
    }
    assert out["input"][-1]["role"] == "user"
    assert out["input"][-1]["content"][0]["text"] == "Answer in one line."


def test_top_level_vs_namespace_tool_shape() -> None:
    top, top_names, top_namespaced = build_tools([weather_tool()], tool_format="top-level")
    nested, nested_names, namespaced = build_tools([weather_tool()], tool_format="namespace")
    assert top == [
        {
            "type": "function",
            "name": "get_weather",
            "description": "Get current weather for a city.",
            "parameters": weather_tool()["input_schema"],
            "strict": False,
        }
    ]
    assert top_names == nested_names == {"get_weather"}
    assert top_namespaced is False
    assert namespaced is True
    assert nested[0]["type"] == "namespace"
    assert nested[0]["tools"] == top


def test_tool_choice_translation_and_parallel_disable() -> None:
    body = base_request()
    body["tools"] = [weather_tool()]
    body["tool_choice"] = {"type": "any", "disable_parallel_tool_use": True}
    out = build_responses_request(body, upstream_model="m")
    assert out["tool_choice"] == "required"
    assert out["parallel_tool_calls"] is False
    body["tool_choice"] = {"type": "tool", "name": "get_weather"}
    assert build_responses_request(body, upstream_model="m")["tool_choice"] == {
        "type": "function",
        "name": "get_weather",
    }
    body["tool_choice"] = {"type": "none"}
    assert build_responses_request(body, upstream_model="m")["tool_choice"] == "none"


def test_reasoning_signature_round_trips_into_responses_item() -> None:
    item = {
        "type": "reasoning",
        "id": "rs_1",
        "summary": [],
        "encrypted_content": "opaque-encrypted-bytes",
    }
    signature = encode_reasoning_item(item)
    assert decode_reasoning_signature(signature) == item
    assert decode_reasoning_signature("not-ours") is None
    body = {
        "model": "m",
        "messages": [
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "", "signature": signature},
                    {
                        "type": "tool_use",
                        "id": "call_2",
                        "name": "get_weather",
                        "input": {"city": "Ankara"},
                    },
                ],
            },
            {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "call_2", "content": "clear"}],
            },
        ],
    }
    out = build_responses_request(body, upstream_model="m")
    assert out["input"][0] == item
    assert out["input"][1]["type"] == "function_call"
    assert out["input"][2]["type"] == "function_call_output"


def test_errors_are_clear_for_unsupported_tool_types() -> None:
    body = base_request()
    body["tools"] = [{"type": "web_search_20250305", "name": "web_search"}]
    with pytest.raises(TranslationError, match="unsupported tool type"):
        build_responses_request(body, upstream_model="m")
    body = base_request()
    body["messages"] = [{"role": "user", "content": [{"type": "document", "source": {}}]}]
    with pytest.raises(TranslationError, match="document"):
        build_responses_request(body, upstream_model="m")
    body = base_request()
    body["messages"] = [{"role": "user", "content": "Hello"}]
    body["messages"][0]["content"] = [{"type": "image", "source": {"type": "file", "file_id": "f"}}]
    with pytest.raises(TranslationError, match="image source type"):
        build_responses_request(body, upstream_model="m")


def test_tool_error_result_is_marked_for_model() -> None:
    body = {
        "model": "m",
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "call_9",
                        "content": "permission denied",
                        "is_error": True,
                    }
                ],
            }
        ],
    }
    out = build_responses_request(body, upstream_model="m")
    assert out["input"][0]["output"] == "Error: permission denied"


def test_does_not_mutate_caller_body() -> None:
    body = base_request()
    snapshot = copy.deepcopy(body)
    build_responses_request(body, upstream_model="m")
    assert body == snapshot
    assert names_from_tools(body.get("tools")) == set()
