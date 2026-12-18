#!/usr/bin/env python3
"""Live top-level vs namespace function-tool probe for ChatGPT-plan OAuth.

Run after `gw login openai`:

    python scripts/probe_tool_format.py
    python scripts/probe_tool_format.py --model gpt-6.2-sol --output-dir probe-results

The script sends the same get_weather function in two request shapes, saves the
raw SSE responses (without credentials), then sends a function_call_output
follow-up for any format that returned a function_call. Raw probe output is
local and gitignored by default.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from allcode.auth.oauth import verify_openai_endpoints_or_raise
from allcode.auth.token_store import CredentialStore
from allcode.config import ConfigStore, resolve_model_name
from allcode.providers._http import append_endpoint
from allcode.translate import build_tools

ANTHROPIC_TOOL = {
    "name": "get_weather",
    "description": "Get the current weather for a city. Call this when the user asks about weather.",
    "input_schema": {
        "type": "object",
        "properties": {
            "city": {"type": "string", "description": "City name, for example Istanbul"}
        },
        "required": ["city"],
        "additionalProperties": False,
    },
}


def utcstamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def parse_sse_text(text: str) -> list[dict[str, Any]]:
    """Parse SSE data frames synchronously (probe captures the full body)."""

    events: list[dict[str, Any]] = []
    data: list[str] = []
    for line in text.splitlines():
        if line == "":
            if data:
                raw = "\n".join(data)
                data = []
                if raw.strip() != "[DONE]":
                    try:
                        parsed = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(parsed, dict):
                        events.append(parsed)
            continue
        if line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
    if data:
        raw = "\n".join(data)
        if raw.strip() != "[DONE]":
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                events.append(parsed)
    return events


def event_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    types = Counter(str(event.get("type")) for event in events)
    completed_response: dict[str, Any] | None = None
    failure: dict[str, Any] | None = None
    output: dict[int, dict[str, Any]] = {}
    for event in events:
        event_type = event.get("type")
        if event_type == "response.completed":
            candidate = event.get("response")
            if isinstance(candidate, dict):
                completed_response = candidate
        elif event_type == "response.failed":
            response = event.get("response") if isinstance(event.get("response"), dict) else {}
            error = response.get("error") if isinstance(response.get("error"), dict) else {}
            failure = {
                "type": "response.failed",
                "message": error.get("message"),
                "code": error.get("code"),
            }
        elif event_type in {"error", "response.incomplete"}:
            error = event.get("error") if isinstance(event.get("error"), dict) else {}
            response_obj = event.get("response") if isinstance(event.get("response"), dict) else {}
            details = (
                response_obj.get("incomplete_details", {})
                if event_type == "response.incomplete"
                else {}
            )
            if not isinstance(details, dict):
                details = {}
            failure = {
                "type": event_type,
                "message": error.get("message") or details.get("reason") or event_type,
                "code": error.get("code"),
            }
        if event_type == "response.output_item.done":
            index = event.get("output_index")
            item = event.get("item")
            if isinstance(index, int) and isinstance(item, dict):
                output[index] = item
    response_output = (
        completed_response.get("output") if isinstance(completed_response, dict) else None
    )
    if not isinstance(response_output, list):
        response_output = [output[index] for index in sorted(output)]
    function_calls = [
        item
        for item in response_output
        if isinstance(item, dict) and item.get("type") == "function_call"
    ]
    text_parts: list[str] = []
    for item in response_output:
        if isinstance(item, dict) and item.get("type") == "message":
            content = item.get("content")
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        text_parts.append(part["text"])
    return {
        "event_count": len(events),
        "event_types": dict(sorted(types.items())),
        "completed": completed_response is not None and failure is None,
        "failure": failure,
        "function_calls": function_calls,
        "output_items": response_output,
        "output_text": "".join(text_parts),
        "response": completed_response,
    }


def probe_body(model: str, fmt: str) -> dict[str, Any]:
    tools, _, _ = build_tools([ANTHROPIC_TOOL], tool_format=fmt)
    return {
        "model": model,
        "input": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": "Use the get_weather function to check Istanbul. Call the tool now; do not answer directly.",
                    }
                ],
            }
        ],
        "tools": tools,
        "tool_choice": "required",
        "store": False,
        "stream": True,
        "include": ["reasoning.encrypted_content"],
    }


def followup_body(
    first_body: dict[str, Any], first: dict[str, Any], call: dict[str, Any]
) -> dict[str, Any]:
    first_input = first_body.get("input")
    if not isinstance(first_input, list):
        first_input = []
    response_output = first.get("output_items")
    if not isinstance(response_output, list):
        response_output = []
    followup = {
        "type": "function_call_output",
        "call_id": call.get("call_id"),
        "output": json.dumps(
            {"city": "Istanbul", "temperature_c": 22, "condition": "sunny"},
            ensure_ascii=False,
            separators=(",", ":"),
        ),
    }
    body = dict(first_body)
    body["input"] = [*first_input, *response_output, followup]
    body.pop("tool_choice", None)  # allow the model to answer after the tool result
    return body


async def send_probe_request(
    client: httpx.AsyncClient,
    *,
    url: str,
    token: str,
    body: dict[str, Any],
) -> tuple[int, dict[str, str], str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    try:
        response = await client.post(url, headers=headers, json=body)
    except httpx.HTTPError as exc:
        return 0, {}, f"__NETWORK_ERROR__ {exc.__class__.__name__}: {exc}"
    request_id = response.headers.get("x-request-id") or response.headers.get("request-id") or ""
    return response.status_code, {"request_id": request_id}, response.text


def raw_failure(message: str, raw: str) -> str:
    if not raw:
        return message
    try:
        payload = json.loads(raw)
    except ValueError:
        return f"{message}: {raw[:500]}"
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            return f"{message}: {error.get('message') or error}"
        if isinstance(payload.get("detail"), str):
            return f"{message}: {payload['detail']}"
    return f"{message}: {raw[:500]}"


def write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


async def run_format(
    fmt: str,
    *,
    args: argparse.Namespace,
    model: str,
    token: str,
    url: str,
    output_dir: Path,
    stamp: str,
) -> dict[str, Any]:
    body = probe_body(model, fmt)
    request_path = output_dir / f"{stamp}-{fmt}.request.json"
    sse_path = output_dir / f"{stamp}-{fmt}.sse.txt"
    summary_path = output_dir / f"{stamp}-{fmt}.summary.json"
    write_text(request_path, json.dumps(body, ensure_ascii=False, indent=2))
    timeout = httpx.Timeout(args.timeout, connect=20.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        status, meta, raw = await send_probe_request(client, url=url, token=token, body=body)
        write_text(sse_path, raw)
        summary: dict[str, Any] = {
            "format": fmt,
            "model": model,
            "created_at": datetime.now(UTC).isoformat(),
            "http_status": status,
            "request_id": meta.get("request_id", ""),
            "request_file": request_path.name,
            "sse_file": sse_path.name,
        }
        if status == 0:
            summary.update({"completed": False, "error": raw, "event_types": {}})
            write_text(summary_path, json.dumps(summary, ensure_ascii=False, indent=2))
            return summary
        if status >= 400:
            events = parse_sse_text(raw)
            summary.update(
                {
                    "completed": False,
                    "event_types": dict(Counter(str(e.get("type")) for e in events)),
                    "error": raw_failure(f"HTTP {status}", raw),
                }
            )
            write_text(summary_path, json.dumps(summary, ensure_ascii=False, indent=2))
            return summary

        events = parse_sse_text(raw)
        result = event_summary(events)
        summary.update(
            {
                "event_types": result["event_types"],
                "event_count": result["event_count"],
                "completed": result["completed"],
                "function_calls": result["function_calls"],
                "output_text": result["output_text"],
            }
        )
        if result["failure"]:
            summary["error"] = result["failure"]
        elif not result["completed"]:
            summary["error"] = {
                "type": "stream_incomplete",
                "message": "Stream ended without response.completed",
            }
        calls = result["function_calls"]
        if not calls:
            if summary["completed"]:
                summary["error"] = {
                    "type": "no_function_call",
                    "message": "No function_call item was returned",
                }
            write_text(summary_path, json.dumps(summary, ensure_ascii=False, indent=2))
            return summary

        call = calls[0] if isinstance(calls[0], dict) else {}
        summary["function_call"] = {
            "type": call.get("type"),
            "call_id": call.get("call_id"),
            "name": call.get("name"),
            "namespace": call.get("namespace"),
            "arguments": call.get("arguments"),
            "id": call.get("id"),
        }
        try:
            parsed_arguments = json.loads(call.get("arguments", ""))
        except (TypeError, json.JSONDecodeError):
            parsed_arguments = None
        summary["parsed_arguments"] = parsed_arguments
        if isinstance(parsed_arguments, dict) and "city" not in parsed_arguments:
            summary["warning"] = "Function arguments did not include the expected city key"

        follow = followup_body(body, result, call)
        follow_request = output_dir / f"{stamp}-{fmt}.followup.request.json"
        follow_sse = output_dir / f"{stamp}-{fmt}.followup.sse.txt"
        follow_summary = output_dir / f"{stamp}-{fmt}.followup.summary.json"
        write_text(follow_request, json.dumps(follow, ensure_ascii=False, indent=2))
        summary["function_call_output"] = {
            "type": "function_call_output",
            "call_id": follow["input"][-1].get("call_id"),
            "output": follow["input"][-1].get("output"),
        }
        status2, meta2, raw2 = await send_probe_request(client, url=url, token=token, body=follow)
        write_text(follow_sse, raw2)
        follow_result: dict[str, Any] = {
            "format": fmt,
            "http_status": status2,
            "request_id": meta2.get("request_id", ""),
            "request_file": follow_request.name,
            "sse_file": follow_sse.name,
        }
        if status2 == 0:
            follow_result.update({"completed": False, "error": raw2, "event_types": {}})
        elif status2 >= 400:
            follow_result.update(
                {
                    "completed": False,
                    "error": raw_failure(f"HTTP {status2}", raw2),
                    "event_types": {},
                }
            )
        else:
            follow_events = parse_sse_text(raw2)
            second = event_summary(follow_events)
            follow_result.update(
                {
                    "event_types": second["event_types"],
                    "completed": second["completed"],
                    "function_calls": second["function_calls"],
                    "output_text": second["output_text"],
                }
            )
            if second["failure"]:
                follow_result["error"] = second["failure"]
            elif not second["completed"]:
                follow_result["error"] = {
                    "type": "stream_incomplete",
                    "message": "Follow-up stream ended without response.completed",
                }
        write_text(follow_summary, json.dumps(follow_result, ensure_ascii=False, indent=2))
        summary["followup"] = follow_result
        summary["followup_file"] = follow_summary.name
        write_text(summary_path, json.dumps(summary, ensure_ascii=False, indent=2))
        return summary


async def _first_live_model(config: Any, store: CredentialStore) -> str:
    token = await asyncio.to_thread(store.refresh_if_needed, config)
    url = append_endpoint(config.openai.base_url, "/models")
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
        response = await client.get(
            url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}
        )
    if response.status_code == 200:
        payload = response.json()
        entries = payload.get("models") or payload.get("data") or []
        for item in entries:
            if not isinstance(item, dict):
                continue
            if "visibility" in item and item.get("visibility") != "list":
                continue
            slug = item.get("slug") or item.get("id")
            if isinstance(slug, str) and slug:
                return slug
    return config.openai.default_model


async def async_main(args: argparse.Namespace) -> int:
    formats = args.formats or ["top-level", "namespace"]
    if args.dry_run:
        for fmt in formats:
            print(
                json.dumps(
                    {"format": fmt, "request": probe_body(args.model or "gpt-6.2-sol", fmt)},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return 0

    config_store = ConfigStore(Path(args.config) if args.config else None)
    config = config_store.get()
    if not args.skip_endpoint_check:
        await asyncio.to_thread(verify_openai_endpoints_or_raise, config)
    store = CredentialStore()
    try:
        token = await asyncio.to_thread(store.refresh_if_needed, config)
    except Exception as exc:  # noqa: BLE001 - credential/network boundary must report a friendly failure
        print(
            f"OpenAI OAuth kimliği kullanılamıyor: {exc}\nÖnce `gw login openai` çalıştırın.",
            file=sys.stderr,
        )
        return 2

    if args.model:
        raw_model = args.model
        if raw_model.startswith("openai/"):
            raw_model = raw_model.split("/", 1)[1]
        model = resolve_model_name(raw_model, "openai", config)
    else:
        try:
            model = await _first_live_model(config, store)
        except Exception:  # noqa: BLE001 - best-effort catalog discovery falls back to configured model
            model = config.openai.default_model

    url = append_endpoint(config.openai.base_url, "/responses")
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = utcstamp()
    summaries: list[dict[str, Any]] = []
    for fmt in formats:
        summary = await run_format(
            fmt,
            args=args,
            model=model,
            token=token,
            url=url,
            output_dir=output_dir,
            stamp=stamp,
        )
        summaries.append(summary)
        print(
            f"[{fmt}] HTTP {summary.get('http_status')} — "
            f"function_call={'yes' if summary.get('function_calls') else 'no'} — "
            f"completed={summary.get('completed')} — "
            f"followup={'yes' if summary.get('followup', {}).get('completed') else 'no'}"
        )
        if summary.get("error"):
            print(f"  error: {summary['error']}")
    combined = {
        "created_at": datetime.now(UTC).isoformat(),
        "model": model,
        "results": summaries,
    }
    combined_path = output_dir / f"{stamp}-combined-summary.json"
    write_text(combined_path, json.dumps(combined, ensure_ascii=False, indent=2))
    print(f"\nKayıtlar: {output_dir}")
    print(f"Birleşik özet: {combined_path}")
    all_ok = all(
        bool(s.get("function_calls"))
        and bool(s.get("followup", {}).get("completed"))
        and not s.get("followup", {}).get("function_calls")
        for s in summaries
    )
    return 0 if all_ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--model", help="OpenAI model slug (default: first live catalog model)")
    parser.add_argument(
        "--format",
        dest="formats",
        action="append",
        choices=["top-level", "namespace"],
        help="Probe only this format (repeatable; default: both)",
    )
    parser.add_argument("--output-dir", default="probe-results")
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--config", help="Path to local config.toml")
    parser.add_argument("--skip-endpoint-check", action="store_true")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print both request shapes; no credentials or network",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return asyncio.run(async_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
