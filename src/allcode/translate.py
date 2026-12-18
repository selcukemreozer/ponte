"""Pure Anthropic Messages -> OpenAI Responses request translation."""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from .errors import TranslationError

DEFAULT_TOOL_NAMESPACE = "allcode"
DEFAULT_TOOL_FORMAT = "namespace"
_TOP_LEVEL_NAMES = {"top-level", "top_level", "top_level_function", "top-level-function"}
REASONING_SIGNATURE_VERSION = 1
REASONING_SIGNATURE_KIND = "openai_responses_reasoning"


def _text_from_blocks(blocks: Any, *, where: str) -> str:
    if isinstance(blocks, str):
        return blocks
    if not isinstance(blocks, list):
        raise TranslationError(f"{where} must be a string or an array of text blocks")
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            raise TranslationError(f"{where} contains a non-object block")
        if block.get("type") != "text":
            raise TranslationError(
                f"{where} contains unsupported content block type {block.get('type')!r}",
                param=where,
            )
        text = block.get("text")
        if not isinstance(text, str):
            raise TranslationError(f"{where} text block is missing a string text field")
        parts.append(text)
    return "".join(parts)


def _input_image(block: dict[str, Any], *, where: str) -> dict[str, Any]:
    source = block.get("source")
    if not isinstance(source, dict):
        raise TranslationError(f"{where} image is missing source", param=where)
    source_type = source.get("type")
    if source_type == "base64":
        media_type = source.get("media_type")
        data = source.get("data")
        if not isinstance(media_type, str) or not isinstance(data, str):
            raise TranslationError(f"{where} base64 image is malformed", param=where)
        try:
            # Validate the payload before placing it into a data URL.
            base64.b64decode(data, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise TranslationError(f"{where} base64 image data is invalid", param=where) from exc
        return {"type": "input_image", "image_url": f"data:{media_type};base64,{data}"}
    if source_type == "url":
        url = source.get("url")
        if not isinstance(url, str) or not url:
            raise TranslationError(f"{where} URL image is missing url", param=where)
        return {"type": "input_image", "image_url": url}
    raise TranslationError(
        f"{where} image source type {source_type!r} is not supported by the OpenAI provider",
        param=where,
    )


def _tool_result_output(block: dict[str, Any], *, where: str) -> str | list[dict[str, Any]]:
    content = block.get("content", "")
    is_error = bool(block.get("is_error", False))
    if isinstance(content, str):
        output = content
        if is_error and output:
            output = f"Error: {output}"
        return output
    if not isinstance(content, list):
        raise TranslationError(f"{where} tool_result content is malformed", param=where)
    pieces: list[dict[str, Any]] = []
    for part in content:
        if not isinstance(part, dict):
            raise TranslationError(f"{where} tool_result contains a non-object block", param=where)
        block_type = part.get("type")
        if block_type == "text":
            text = part.get("text")
            if not isinstance(text, str):
                raise TranslationError(f"{where} tool_result text is malformed", param=where)
            if is_error:
                text = f"Error: {text}"
            pieces.append({"type": "input_text", "text": text})
        elif block_type == "image":
            pieces.append(_input_image(part, where=where))
        else:
            raise TranslationError(
                f"{where} tool_result block type {block_type!r} is not supported",
                param=where,
            )
    if not pieces:
        return ""
    if all(piece.get("type") == "input_text" for piece in pieces):
        return "".join(piece["text"] for piece in pieces)
    return pieces


def encode_reasoning_item(item: dict[str, Any]) -> str:
    """Encode an OpenAI reasoning output item into an Anthropic signature.

    The signature is opaque to Claude clients and lets a stateless follow-up
    request replay the reasoning item alongside its function_call_output.
    """

    envelope = {
        "v": REASONING_SIGNATURE_VERSION,
        "kind": REASONING_SIGNATURE_KIND,
        "item": item,
    }
    raw = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def decode_reasoning_signature(signature: Any) -> dict[str, Any] | None:
    if not isinstance(signature, str) or not signature:
        return None
    try:
        padded = signature + "=" * (-len(signature) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        envelope = json.loads(raw)
    except (ValueError, UnicodeEncodeError, binascii.Error):
        return None
    if (
        not isinstance(envelope, dict)
        or envelope.get("v") != REASONING_SIGNATURE_VERSION
        or envelope.get("kind") != REASONING_SIGNATURE_KIND
        or not isinstance(envelope.get("item"), dict)
        or envelope["item"].get("type") != "reasoning"
    ):
        return None
    return envelope["item"]


def _tool_schema(tool: Any, *, index: int) -> tuple[str, dict[str, Any]]:
    where = f"tools[{index}]"
    if not isinstance(tool, dict):
        raise TranslationError(f"{where} must be an object", param=where)
    tool_type = tool.get("type")
    # Standard Anthropic client tools omit `type`; newer SDKs may spell it
    # `custom`. Server tool types cannot be represented as local functions.
    if tool_type not in (None, "custom"):
        raise TranslationError(
            f"{where} has unsupported tool type {tool_type!r}; only client-defined function tools are supported",
            param=where,
        )
    name = tool.get("name")
    if not isinstance(name, str) or not name.strip():
        raise TranslationError(f"{where} is missing a tool name", param=where)
    schema = tool.get("input_schema", {"type": "object", "properties": {}})
    if not isinstance(schema, dict):
        raise TranslationError(f"{where}.input_schema must be an object", param=where)
    function: dict[str, Any] = {"type": "function", "name": name}
    description = tool.get("description")
    if isinstance(description, str) and description:
        function["description"] = description
    function["parameters"] = schema
    # Anthropic's non-strict schemas are not guaranteed to satisfy OpenAI
    # strict-mode; omitting strict or setting false avoids rejecting them.
    function["strict"] = False
    return name, function


def build_tools(
    tools: Any,
    *,
    tool_format: str = DEFAULT_TOOL_FORMAT,
    namespace_name: str = DEFAULT_TOOL_NAMESPACE,
) -> tuple[list[dict[str, Any]], set[str], bool]:
    """Return (OpenAI tools, original function names, namespaced?)."""

    if tools is None:
        return [], set(), False
    if not isinstance(tools, list):
        raise TranslationError("tools must be an array", param="tools")
    if not tools:
        return [], set(), False
    functions: list[dict[str, Any]] = []
    names: set[str] = set()
    for index, tool in enumerate(tools):
        name, function = _tool_schema(tool, index=index)
        if name in names:
            raise TranslationError(f"Duplicate tool name: {name}", param=f"tools[{index}].name")
        names.add(name)
        functions.append(function)
    normalized = tool_format.lower()
    if normalized in _TOP_LEVEL_NAMES:
        return functions, names, False
    if normalized != "namespace":
        raise TranslationError(f"Unknown OpenAI tool format: {tool_format!r}", param="tool_format")
    if not namespace_name.strip():
        raise TranslationError("namespace_name must not be empty")
    wrapper = {
        "type": "namespace",
        "name": namespace_name,
        "description": "Client-side function tools provided by the AllCode gateway.",
        "tools": functions,
    }
    return [wrapper], names, True


def _translate_tool_choice(choice: Any, *, namespaced: bool) -> dict[str, Any] | str | None:
    if choice is None:
        return None
    if not isinstance(choice, dict):
        raise TranslationError("tool_choice must be an object", param="tool_choice")
    choice_type = choice.get("type")
    if choice_type == "auto":
        return "auto"
    if choice_type == "any":
        return "required"
    if choice_type == "none":
        return "none"
    if choice_type == "tool":
        name = choice.get("name")
        if not isinstance(name, str) or not name:
            raise TranslationError("tool_choice.type=tool requires a name", param="tool_choice")
        # Responses accepts {type: "function", name: ...}; the function's
        # namespace is carried by the namespace tool declaration.
        return {"type": "function", "name": name}
    raise TranslationError(f"Unsupported tool_choice type: {choice_type!r}", param="tool_choice")


def _append_message_item(
    items: list[dict[str, Any]], role: str, parts: list[dict[str, Any]]
) -> None:
    if not parts:
        return
    if role == "assistant":
        # EasyInputMessage with a string is accepted for assistant history;
        # output_text parts are valid for output messages but string avoids
        # mixing input-only content types into reconstructed assistant turns.
        text = "".join(part["text"] for part in parts if part.get("type") == "input_text")
        if text:
            items.append({"role": "assistant", "content": text})
        return
    items.append({"role": role, "content": parts})


def build_responses_request(
    anthropic_request: dict[str, Any],
    *,
    upstream_model: str,
    tool_format: str = DEFAULT_TOOL_FORMAT,
    namespace_name: str = DEFAULT_TOOL_NAMESPACE,
) -> dict[str, Any]:
    """Translate a Messages request body to a Responses request body.

    The translation is intentionally allow-list based: subscription-only fields
    such as temperature, top_p, max_tokens, and top_k never leave the gateway.
    """

    if not isinstance(anthropic_request, dict):
        raise TranslationError("Request body must be a JSON object")
    messages = anthropic_request.get("messages")
    if not isinstance(messages, list) or not messages:
        raise TranslationError("messages must be a non-empty array", param="messages")

    instructions_parts: list[str] = []
    system = anthropic_request.get("system")
    if system is not None:
        instructions = _text_from_blocks(system, where="system")
        if instructions:
            instructions_parts.append(instructions)

    tools, _, namespaced = build_tools(
        anthropic_request.get("tools"),
        tool_format=tool_format,
        namespace_name=namespace_name,
    )

    items: list[dict[str, Any]] = []
    for message_index, message in enumerate(messages):
        where = f"messages[{message_index}]"
        if not isinstance(message, dict):
            raise TranslationError(f"{where} must be an object", param=where)
        role = message.get("role")
        if role not in {"user", "assistant", "system"}:
            raise TranslationError(
                f"{where}.role must be user, assistant, or system", param=f"{where}.role"
            )
        content = message.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        if not isinstance(content, list):
            raise TranslationError(
                f"{where}.content must be a string or an array", param=f"{where}.content"
            )

        if role == "system":
            text = _text_from_blocks(content, where=f"{where}.content")
            if text:
                # OpenAI rejects role=system input messages on this subscription
                # route; a developer message is the supported equivalent.
                items.append({"role": "developer", "content": text})
            continue

        parts: list[dict[str, Any]] = []

        def flush_parts(role_name: str) -> None:
            nonlocal parts
            _append_message_item(items, role_name, parts)
            parts = []

        for block_index, block in enumerate(content):
            block_where = f"{where}.content[{block_index}]"
            if not isinstance(block, dict):
                raise TranslationError(f"{block_where} must be an object", param=block_where)
            block_type = block.get("type")
            if block_type == "text":
                text = block.get("text")
                if not isinstance(text, str):
                    raise TranslationError(
                        f"{block_where}.text must be a string", param=block_where
                    )
                if role == "assistant":
                    if text:
                        parts.append({"type": "input_text", "text": text})
                else:
                    parts.append({"type": "input_text", "text": text})
            elif block_type == "image" and role == "user":
                parts.append(_input_image(block, where=block_where))
            elif block_type == "tool_result" and role == "user":
                flush_parts(str(role))
                tool_use_id = block.get("tool_use_id")
                if not isinstance(tool_use_id, str) or not tool_use_id:
                    raise TranslationError(
                        f"{block_where} tool_result is missing tool_use_id", param=block_where
                    )
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": tool_use_id,
                        "output": _tool_result_output(block, where=block_where),
                    }
                )
            elif block_type == "tool_use" and role == "assistant":
                flush_parts(str(role))
                tool_id = block.get("id")
                name = block.get("name")
                tool_input = block.get("input", {})
                if not isinstance(tool_id, str) or not tool_id:
                    raise TranslationError(
                        f"{block_where} tool_use is missing an id", param=block_where
                    )
                if not isinstance(name, str) or not name:
                    raise TranslationError(
                        f"{block_where} tool_use is missing a name", param=block_where
                    )
                if not isinstance(tool_input, dict):
                    raise TranslationError(
                        f"{block_where}.input must be an object", param=block_where
                    )
                item: dict[str, Any] = {
                    "type": "function_call",
                    "call_id": tool_id,
                    "name": name,
                    "arguments": json.dumps(tool_input, ensure_ascii=False, separators=(",", ":")),
                }
                if namespaced:
                    item["namespace"] = namespace_name
                items.append(item)
            elif block_type == "thinking" and role == "assistant":
                reasoning = decode_reasoning_signature(block.get("signature"))
                if reasoning is not None:
                    flush_parts(str(role))
                    items.append(reasoning)
                # Thinking produced by another provider has no replayable
                # Responses representation and is safely dropped.
            elif block_type == "redacted_thinking" and role == "assistant":
                continue
            else:
                raise TranslationError(
                    f"{block_where} block type {block_type!r} is not supported for role {role!r}",
                    param=block_where,
                )
        flush_parts(str(role))

    if not items:
        raise TranslationError("No messages could be translated", param="messages")

    result: dict[str, Any] = {
        "model": upstream_model,
        "input": items,
        "store": False,
        "stream": True,
    }
    if instructions_parts:
        result["instructions"] = "\n\n".join(instructions_parts)
    if tools:
        result["tools"] = tools
        choice = _translate_tool_choice(anthropic_request.get("tool_choice"), namespaced=namespaced)
        if choice is not None:
            result["tool_choice"] = choice
        if isinstance(anthropic_request.get("tool_choice"), dict) and anthropic_request[
            "tool_choice"
        ].get("disable_parallel_tool_use"):
            result["parallel_tool_calls"] = False
    # Required for stateless Responses tool follow-ups with reasoning models.
    result["include"] = ["reasoning.encrypted_content"]
    return result


def names_from_tools(tools: Any) -> set[str]:
    """Return valid client tool names without raising for unknown shapes."""

    if not isinstance(tools, list):
        return set()
    names: set[str] = set()
    for tool in tools:
        if isinstance(tool, dict) and isinstance(tool.get("name"), str):
            names.add(tool["name"])
    return names
