"""OpenAI Responses SSE -> Anthropic Messages SSE translation."""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import AsyncIterable, AsyncIterator, Iterable
from dataclasses import dataclass
from typing import Any

from .translate import encode_reasoning_item


class ResponsesStreamError(Exception):
    """The upstream stream could not produce a successful terminal response."""

    def __init__(self, message: str, *, code: str | None = None, error_type: str = "api_error"):
        super().__init__(message)
        self.code = code
        self.error_type = error_type


def encode_sse(event: dict[str, Any]) -> bytes:
    event_type = event.get("type", "message")
    payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event_type}\ndata: {payload}\n\n".encode()


async def iter_sse_json(lines: AsyncIterable[str]) -> AsyncIterator[dict[str, Any]]:
    """Parse SSE ``data:`` blocks from an async line iterator."""

    data: list[str] = []
    async for line in lines:
        if line == "":
            if data:
                raw = "\n".join(data)
                data = []
                if raw.strip() == "[DONE]":
                    continue
                value = json.loads(raw)
                if isinstance(value, dict):
                    yield value
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
    if data:
        raw = "\n".join(data)
        if raw.strip() != "[DONE]":
            value = json.loads(raw)
            if isinstance(value, dict):
                yield value


def _usage(response: dict[str, Any]) -> dict[str, int]:
    usage = response.get("usage")
    if not isinstance(usage, dict):
        return {"input_tokens": 0, "output_tokens": 0}
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    input_value = input_tokens if isinstance(input_tokens, int) and input_tokens >= 0 else 0
    output_value = output_tokens if isinstance(output_tokens, int) and output_tokens >= 0 else 0
    details = usage.get("input_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    result: dict[str, int] = {"input_tokens": input_value, "output_tokens": output_value}
    if isinstance(cached, int) and cached > 0:
        # Anthropic reports uncached input separately from cache reads.
        result["input_tokens"] = max(0, input_value - cached)
        result["cache_read_input_tokens"] = cached
    return result


def _error_event(error_type: str = "api_error", message: str = "Upstream error") -> dict[str, Any]:
    return {"type": "error", "error": {"type": error_type, "message": message}}


@dataclass
class _Block:
    index: int
    kind: str
    output_index: int
    content_index: int | None = None
    emitted_arguments: str = ""
    closed: bool = False
    signature_emitted: bool = False


class AnthropicStreamTranslator:
    """Incrementally turn Responses events into Messages streaming events."""

    def __init__(
        self,
        *,
        requested_model: str,
        original_tool_names: set[str] | None = None,
        tool_namespace: str | None = None,
    ):
        self.requested_model = requested_model
        self.original_tool_names = original_tool_names or set()
        self.tool_namespace = tool_namespace
        self.message_id: str | None = None
        self.started = False
        self.completed = False
        self.failed = False
        self.message_stop_emitted = False
        self._next_index = 0
        self._blocks: dict[int, _Block] = {}
        self._message_blocks: dict[tuple[int, int], _Block] = {}
        self._function_blocks: dict[int, _Block] = {}
        self._reasoning_blocks: dict[int, _Block] = {}
        self._usage = {"input_tokens": 0, "output_tokens": 0}
        self._has_tool_call = False
        self.error: ResponsesStreamError | None = None

    def _message_start(self, response: dict[str, Any] | None = None) -> dict[str, Any]:
        response = response or {}
        response_id = response.get("id")
        if isinstance(response_id, str) and response_id:
            self.message_id = "msg_" + response_id.removeprefix("resp_")
        else:
            self.message_id = "msg_" + uuid.uuid4().hex
        usage = _usage(response)
        self._usage = usage
        self.started = True
        return {
            "type": "message_start",
            "message": {
                "id": self.message_id,
                "type": "message",
                "role": "assistant",
                "model": self.requested_model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": usage,
            },
        }

    def _open_block(
        self, kind: str, output_index: int, content_index: int | None = None
    ) -> list[dict[str, Any]]:
        block = _Block(
            index=self._next_index,
            kind=kind,
            output_index=output_index,
            content_index=content_index,
        )
        self._next_index += 1
        self._blocks[block.index] = block
        if kind == "text" and content_index is not None:
            self._message_blocks[(output_index, content_index)] = block
        elif kind == "tool_use":
            self._function_blocks[output_index] = block
        elif kind == "thinking":
            self._reasoning_blocks[output_index] = block
        if kind == "text":
            content_block = {"type": "text", "text": ""}
        elif kind == "thinking":
            content_block = {"type": "thinking", "thinking": "", "signature": ""}
        else:
            raise ValueError(f"Unknown block kind: {kind}")
        return [
            {
                "type": "content_block_start",
                "index": block.index,
                "content_block": content_block,
            }
        ]

    def _remove_tool_namespace_prefix(self, name: str) -> str:
        if self.tool_namespace and name.startswith(self.tool_namespace + "."):
            candidate = name[len(self.tool_namespace) + 1 :]
            if candidate in self.original_tool_names or not self.original_tool_names:
                return candidate
        return name

    def _open_function(self, output_index: int, item: dict[str, Any]) -> list[dict[str, Any]]:
        existing = self._function_blocks.get(output_index)
        if existing is not None:
            return []
        call_id = item.get("call_id")
        name = item.get("name")
        if not isinstance(call_id, str) or not call_id:
            raise ResponsesStreamError("OpenAI function_call is missing call_id")
        if not isinstance(name, str) or not name:
            raise ResponsesStreamError("OpenAI function_call is missing name")
        self._has_tool_call = True
        block = _Block(index=self._next_index, kind="tool_use", output_index=output_index)
        self._next_index += 1
        self._blocks[block.index] = block
        self._function_blocks[output_index] = block
        return [
            {
                "type": "content_block_start",
                "index": block.index,
                "content_block": {
                    "type": "tool_use",
                    "id": call_id,
                    "name": self._remove_tool_namespace_prefix(name),
                    "input": {},
                },
            }
        ]

    def _emit_function_arguments(self, output_index: int, arguments: str) -> list[dict[str, Any]]:
        block = self._function_blocks.get(output_index)
        if block is None or block.closed:
            return []
        remaining = arguments.removeprefix(block.emitted_arguments)
        if not remaining:
            return []
        block.emitted_arguments += remaining
        return [
            {
                "type": "content_block_delta",
                "index": block.index,
                "delta": {"type": "input_json_delta", "partial_json": remaining},
            }
        ]

    def _close_block(self, block: _Block) -> list[dict[str, Any]]:
        if block.closed:
            return []
        block.closed = True
        return [{"type": "content_block_stop", "index": block.index}]

    def _close_item_blocks(self, output_index: int) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for block in sorted(self._blocks.values(), key=lambda value: value.index):
            if block.output_index == output_index:
                events.extend(self._close_block(block))
        return events

    def _terminal_stop_reason(self, response: dict[str, Any]) -> str:
        output = response.get("output")
        if isinstance(output, list) and any(
            isinstance(item, dict) and item.get("type") == "function_call" for item in output
        ):
            return "tool_use"
        if self._has_tool_call:
            return "tool_use"
        return "end_turn"

    def _finish(self, response: dict[str, Any]) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for block in sorted(self._blocks.values(), key=lambda value: value.index):
            events.extend(self._close_block(block))
        self._usage = _usage(response)
        events.append(
            {
                "type": "message_delta",
                "delta": {
                    "stop_reason": self._terminal_stop_reason(response),
                    "stop_sequence": None,
                },
                "usage": self._usage,
            }
        )
        events.append({"type": "message_stop"})
        self.completed = True
        self.message_stop_emitted = True
        return events

    def _fail(self, error: ResponsesStreamError) -> list[dict[str, Any]]:
        self.failed = True
        self.error = error
        return [_error_event(error.error_type, str(error))]

    def handle_event(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        if self.completed or self.failed:
            return []
        if not isinstance(event, dict):
            return []
        event_type = event.get("type")
        if event_type == "error":
            error = event.get("error") if isinstance(event.get("error"), dict) else {}
            message = error.get("message") or event.get("message") or "OpenAI stream error"
            return self._fail(ResponsesStreamError(str(message), code=error.get("code")))
        if event_type == "response.failed":
            response = event.get("response") if isinstance(event.get("response"), dict) else {}
            error = response.get("error") if isinstance(response.get("error"), dict) else {}
            return self._fail(
                ResponsesStreamError(
                    str(error.get("message") or "OpenAI response failed"),
                    code=error.get("code"),
                )
            )
        if event_type == "response.incomplete":
            response = event.get("response") if isinstance(event.get("response"), dict) else {}
            details = (
                response.get("incomplete_details")
                if isinstance(response.get("incomplete_details"), dict)
                else {}
            )
            return self._fail(
                ResponsesStreamError(
                    f"OpenAI response was incomplete: {details.get('reason', 'unknown')}",
                    code="response_incomplete",
                )
            )

        out: list[dict[str, Any]] = []
        if not self.started:
            out.append(
                self._message_start(
                    event.get("response") if event_type == "response.created" else None
                )
            )

        if event_type in {"response.created", "response.in_progress"}:
            response = event.get("response")
            # Keep only real response fields; the translator owns message IDs.
            if (
                isinstance(response, dict)
                and not self._usage.get("input_tokens")
                and not self._usage.get("output_tokens")
            ):
                self._usage = _usage(response)
            return out

        if event_type == "response.output_item.added":
            item = event.get("item")
            output_index = event.get("output_index")
            if isinstance(item, dict) and isinstance(output_index, int):
                if item.get("type") == "function_call":
                    out.extend(self._open_function(output_index, item))
                elif item.get("type") == "reasoning" and output_index not in self._reasoning_blocks:
                    out.extend(self._open_block("thinking", output_index))
            return out

        if event_type == "response.content_part.added":
            part = event.get("part")
            output_index = event.get("output_index")
            content_index = event.get("content_index")
            if (
                isinstance(part, dict)
                and part.get("type") == "output_text"
                and isinstance(output_index, int)
                and isinstance(content_index, int)
                and (output_index, content_index) not in self._message_blocks
            ):
                out.extend(self._open_block("text", output_index, content_index))
            return out

        if event_type in {"response.output_text.delta", "response.refusal.delta"}:
            output_index = event.get("output_index")
            content_index = event.get("content_index")
            delta = event.get("delta")
            if (
                not isinstance(output_index, int)
                or not isinstance(content_index, int)
                or not isinstance(delta, str)
            ):
                return out
            block = self._message_blocks.get((output_index, content_index))
            if block is None:
                out.extend(self._open_block("text", output_index, content_index))
                block = self._message_blocks[(output_index, content_index)]
            if delta:
                out.append(
                    {
                        "type": "content_block_delta",
                        "index": block.index,
                        "delta": {"type": "text_delta", "text": delta},
                    }
                )
            return out

        if event_type == "response.output_text.done":
            # output_text.done repeats text already streamed; no duplicate here.
            return out

        if event_type == "response.function_call_arguments.delta":
            output_index = event.get("output_index")
            delta = event.get("delta")
            if not isinstance(output_index, int) or not isinstance(delta, str):
                return out
            if output_index not in self._function_blocks:
                item = event.get("item")
                if isinstance(item, dict):
                    out.extend(self._open_function(output_index, item))
                else:
                    # Some event variants provide item_id/name only via the
                    # preceding output_item.added event; that path is handled.
                    return out
            current = self._function_blocks[output_index].emitted_arguments + delta
            out.extend(self._emit_function_arguments(output_index, current))
            return out

        if event_type == "response.function_call_arguments.done":
            output_index = event.get("output_index")
            arguments = event.get("arguments")
            if isinstance(output_index, int):
                if output_index not in self._function_blocks:
                    item = event.get("item")
                    if isinstance(item, dict):
                        out.extend(self._open_function(output_index, item))
                if output_index in self._function_blocks and isinstance(arguments, str):
                    out.extend(self._emit_function_arguments(output_index, arguments))
            return out

        if event_type in {"response.reasoning_summary_text.delta", "response.reasoning_text.delta"}:
            output_index = event.get("output_index")
            delta = event.get("delta")
            if not isinstance(output_index, int) or not isinstance(delta, str):
                return out
            block = self._reasoning_blocks.get(output_index)
            if block is None:
                out.extend(self._open_block("thinking", output_index))
                block = self._reasoning_blocks[output_index]
            if delta:
                out.append(
                    {
                        "type": "content_block_delta",
                        "index": block.index,
                        "delta": {"type": "thinking_delta", "thinking": delta},
                    }
                )
            return out

        if event_type == "response.output_item.done":
            output_index = event.get("output_index")
            item = event.get("item")
            if not isinstance(output_index, int) or not isinstance(item, dict):
                return out
            item_type = item.get("type")
            if item_type == "function_call":
                if output_index not in self._function_blocks:
                    out.extend(self._open_function(output_index, item))
                arguments = item.get("arguments")
                if isinstance(arguments, str) and output_index in self._function_blocks:
                    out.extend(self._emit_function_arguments(output_index, arguments))
            elif item_type == "reasoning":
                block = self._reasoning_blocks.get(output_index)
                if block is None:
                    out.extend(self._open_block("thinking", output_index))
                    block = self._reasoning_blocks[output_index]
                if not block.signature_emitted:
                    block.signature_emitted = True
                    signature = encode_reasoning_item(item)
                    out.append(
                        {
                            "type": "content_block_delta",
                            "index": block.index,
                            "delta": {"type": "signature_delta", "signature": signature},
                        }
                    )
            out.extend(self._close_item_blocks(output_index))
            return out

        if event_type == "response.completed":
            response = event.get("response")
            if not isinstance(response, dict):
                response = {}
            out.extend(self._finish(response))
            return out

        return out

    def finish(self) -> list[dict[str, Any]]:
        """Raise if the upstream stream ended without a terminal event."""

        if self.failed:
            # The error event was already emitted; expose the error for callers
            # that need a non-streaming exception.
            return []
        if not self.completed:
            raise ResponsesStreamError("OpenAI stream ended before response.completed")
        return []


def aggregate_events(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Collapse a valid Anthropic SSE event sequence into one message object."""

    message: dict[str, Any] | None = None
    partial_arguments: dict[int, str] = {}
    blocks: dict[int, dict[str, Any]] = {}
    for event in events:
        event_type = event.get("type")
        if event_type == "message_start":
            started = event.get("message")
            if isinstance(started, dict):
                message = copy.deepcopy(started)
                message["content"] = []
        elif message is not None and event_type == "content_block_start":
            index = event.get("index")
            block = event.get("content_block")
            if isinstance(index, int) and isinstance(block, dict):
                blocks[index] = copy.deepcopy(block)
                partial_arguments.pop(index, None)
        elif message is not None and event_type == "content_block_delta":
            index = event.get("index")
            delta = event.get("delta")
            if not isinstance(index, int) or index not in blocks or not isinstance(delta, dict):
                continue
            delta_type = delta.get("type")
            if delta_type == "text_delta":
                blocks[index]["text"] = blocks[index].get("text", "") + str(delta.get("text", ""))
            elif delta_type == "input_json_delta":
                partial_arguments[index] = partial_arguments.get(index, "") + str(
                    delta.get("partial_json", "")
                )
            elif delta_type == "thinking_delta":
                blocks[index]["thinking"] = blocks[index].get("thinking", "") + str(
                    delta.get("thinking", "")
                )
            elif delta_type == "signature_delta":
                blocks[index]["signature"] = str(blocks[index].get("signature", "")) + str(
                    delta.get("signature", "")
                )
        elif message is not None and event_type == "content_block_stop":
            index = event.get("index")
            if (
                isinstance(index, int)
                and index in blocks
                and blocks[index].get("type") == "tool_use"
            ):
                raw = partial_arguments.pop(index, "")
                if raw:
                    try:
                        blocks[index]["input"] = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        raise ResponsesStreamError(
                            "OpenAI function call arguments were not valid JSON"
                        ) from exc
        elif message is not None and event_type == "message_delta":
            delta = event.get("delta")
            if isinstance(delta, dict):
                if "stop_reason" in delta:
                    message["stop_reason"] = delta["stop_reason"]
                if "stop_sequence" in delta:
                    message["stop_sequence"] = delta["stop_sequence"]
            usage = event.get("usage")
            if isinstance(usage, dict):
                message["usage"] = copy.deepcopy(usage)
        elif message is not None and event_type == "message_stop":
            break
        elif event_type == "error":
            error = event.get("error") if isinstance(event.get("error"), dict) else {}
            raise ResponsesStreamError(
                str(error.get("message", "Upstream error")), code=error.get("code")
            )
    if message is None:
        raise ResponsesStreamError("Anthropic stream never emitted message_start")
    message["content"] = [blocks[index] for index in sorted(blocks)]
    return message


async def translate_sse_bytes(
    lines: AsyncIterable[str],
    *,
    requested_model: str,
    original_tool_names: set[str] | None = None,
    tool_namespace: str | None = None,
) -> AsyncIterator[bytes]:
    """Yield Anthropic SSE bytes from OpenAI Responses SSE lines."""

    translator = AnthropicStreamTranslator(
        requested_model=requested_model,
        original_tool_names=original_tool_names,
        tool_namespace=tool_namespace,
    )
    try:
        async for event in iter_sse_json(lines):
            for output in translator.handle_event(event):
                yield encode_sse(output)
            if translator.failed:
                return
        for output in translator.finish():
            yield encode_sse(output)
    except ResponsesStreamError as exc:
        if not translator.failed:
            translator.failed = True
            yield encode_sse(_error_event(exc.error_type, str(exc)))
    except (json.JSONDecodeError, ValueError) as exc:
        if not translator.failed:
            translator.failed = True
            yield encode_sse(_error_event("api_error", f"Invalid OpenAI SSE event: {exc}"))
