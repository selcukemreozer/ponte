from __future__ import annotations

import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ponte import cli
from ponte.cli import _parse_wrapper_args
from ponte.config import parse_config
from ponte.launcher import build_child_environment


def test_wrapper_environment_is_child_only_and_provider_scoped() -> None:
    config = parse_config({})
    base = {
        "PATH": "/usr/bin",
        "KEEP_ME": "yes",
        "ANTHROPIC_API_KEY": "stray-key",
        "CLAUDE_CODE_OAUTH_TOKEN": "stale-claude-code-oauth-token",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "ANTHROPIC_AUTH_TOKEN": "old-token",
        "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
    }
    deep = build_child_environment("deepseek", config, "ponte-token", base_environment=base)
    assert base["ANTHROPIC_API_KEY"] == "stray-key"
    assert base["ANTHROPIC_AUTH_TOKEN"] == "old-token"
    assert "ANTHROPIC_API_KEY" not in deep
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in deep
    assert "CLAUDE_CODE_USE_BEDROCK" not in deep
    assert deep["KEEP_ME"] == "yes"
    assert deep["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:8787"
    assert deep["ANTHROPIC_AUTH_TOKEN"] == "ponte-token"
    assert deep["CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY"] == "1"
    assert deep["ANTHROPIC_MODEL"] == "claude-sonnet-5-5"
    assert deep["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "claude-opus-5-5"
    assert deep["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "claude-sonnet-5-5"
    assert deep["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "claude-haiku-5-5"

    openai = build_child_environment("openai", config, "ponte-token", base_environment=base)
    for key in (
        "ANTHROPIC_MODEL",
        "ANTHROPIC_DEFAULT_OPUS_MODEL",
        "ANTHROPIC_DEFAULT_SONNET_MODEL",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL",
        "ANTHROPIC_DEFAULT_FABLE_MODEL",
        "ANTHROPIC_SMALL_FAST_MODEL",
    ):
        assert openai[key].startswith("openai/")
        assert deep[key].startswith("claude-")
        assert openai[key] != deep[key]


def test_default_provider_gets_desktop_safe_unprefixed_model_ids() -> None:
    config = parse_config({"default_provider": "openai"})
    env = build_child_environment("openai", config, "ponte-token")
    assert env["ANTHROPIC_MODEL"] == "claude-sonnet-5-5"
    assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "claude-opus-5-5"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "claude-haiku-5-5"
    assert env["ANTHROPIC_DEFAULT_FABLE_MODEL"] == "claude-opus-5-5"
    deepseek = build_child_environment("deepseek", config, "ponte-token")
    assert deepseek["ANTHROPIC_MODEL"] == "deepseek/claude-sonnet-5-5"


def test_wrapper_argument_parser_rejects_conflicting_providers() -> None:
    assert _parse_wrapper_args(["--deepseek", "--model", "x", "-p", "hi"]) == (
        "deepseek",
        ["--model", "x", "-p", "hi"],
    )
    assert _parse_wrapper_args(["--openai", "--", "-p", "hi"]) == ("openai", ["-p", "hi"])
    assert _parse_wrapper_args(["--model", "sonnet"]) == (None, ["--model", "sonnet"])
    with pytest.raises(ValueError, match="birlikte"):
        _parse_wrapper_args(["--openai", "--deepseek", "-p", "hi"])


def test_probe_dry_run_produces_both_shapes() -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "probe_tool_format.py"
    completed = subprocess.run(
        [sys.executable, str(script), "--dry-run"],
        capture_output=True,
        text=True,
        timeout=20,
        cwd=script.parents[1],
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert '"type": "function"' in completed.stdout
    assert '"type": "namespace"' in completed.stdout
    assert "get_weather" in completed.stdout
    assert "store" in completed.stdout and "stream" in completed.stdout
    assert '"store": false' in completed.stdout and '"stream": true' in completed.stdout


def test_probe_sse_and_followup_contract() -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "probe_tool_format.py"
    spec = importlib.util.spec_from_file_location("probe_tool_format", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    call = {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "get_weather",
        "namespace": "ponte",
        "arguments": '{"city":"Istanbul"}',
    }
    raw = "".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
        for event in (
            {"type": "response.created", "response": {"id": "r"}},
            {"type": "response.output_item.done", "output_index": 0, "item": call},
            {
                "type": "response.completed",
                "response": {"id": "r", "status": "completed", "output": [call]},
            },
        )
    )
    events = module.parse_sse_text(raw)
    result = module.event_summary(events)
    assert result["completed"] is True
    assert result["function_calls"] == [call]
    first_body = module.probe_body("gpt-test", "namespace")
    follow = module.followup_body(first_body, result, call)
    assert follow["input"][-1]["type"] == "function_call_output"
    assert follow["input"][-1]["call_id"] == "call_1"
    assert json.loads(follow["input"][-1]["output"])["city"] == "Istanbul"
    assert "tool_choice" not in follow
    assert follow["tools"] == first_body["tools"]
    assert follow["store"] is False and follow["stream"] is True


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.mark.skipif(os.name != "posix", reason="process-group cleanup below is POSIX-specific")
def test_ponte_wrapper_autostarts_real_gateway_and_keeps_sessions_isolated(tmp_path: Path) -> None:
    port = _free_port()
    home = tmp_path / "home"
    home.mkdir()
    config = tmp_path / "config.toml"
    config.write_text(
        f'default_provider = "deepseek"\ngateway_host = "127.0.0.1"\ngateway_port = {port}\n'
        "verify_oauth_on_startup = false\n",
        encoding="utf-8",
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_claude = bin_dir / "claude"
    fake_claude.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "keys = ['ANTHROPIC_BASE_URL','ANTHROPIC_AUTH_TOKEN','ANTHROPIC_MODEL',\n"
        "        'ANTHROPIC_DEFAULT_OPUS_MODEL','ANTHROPIC_DEFAULT_SONNET_MODEL',\n"
        "        'ANTHROPIC_DEFAULT_HAIKU_MODEL','CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY',\n"
        "        'ANTHROPIC_API_KEY','CLAUDE_CODE_USE_BEDROCK']\n"
        "data = {'args': sys.argv[1:], 'env': {k: os.environ.get(k) for k in keys},\n"
        "        'claude_path': sys.argv[0]}\n"
        "Path(os.environ['FAKE_CLAUDE_OUTPUT']).write_text(json.dumps(data))\n"
        "raise SystemExit(int(os.environ.get('FAKE_CLAUDE_EXIT', '7')))\n",
        encoding="utf-8",
    )
    fake_claude.chmod(0o755)
    ponte = Path(sys.executable).with_name("ponte")
    assert ponte.exists()
    output = tmp_path / "claude-output.json"
    env = os.environ.copy()
    env.update(
        {
            "PONTE_HOME": str(home),
            "PONTE_CONFIG": str(config),
            "PATH": str(bin_dir) + os.pathsep + env.get("PATH", ""),
            "FAKE_CLAUDE_OUTPUT": str(output),
            "ANTHROPIC_API_KEY": "must-not-reach-child",
            "CLAUDE_CODE_USE_BEDROCK": "1",
        }
    )
    pid_file = home / "gateway.pid"
    try:
        first = subprocess.run(
            [str(ponte), "--deepseek", "--deepseek-arg", "hello world"],
            env=env,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        assert first.returncode == 7, (first.stdout, first.stderr)
        first_data = json.loads(output.read_text())
        token = (home / "gateway-token").read_text().strip()
        assert first_data["args"] == ["--deepseek-arg", "hello world"]
        assert first_data["env"]["ANTHROPIC_BASE_URL"] == f"http://127.0.0.1:{port}"
        assert first_data["env"]["ANTHROPIC_AUTH_TOKEN"] == token
        assert first_data["env"]["CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY"] == "1"
        assert first_data["env"]["ANTHROPIC_MODEL"] == "claude-sonnet-5-5"
        assert first_data["env"]["ANTHROPIC_API_KEY"] is None
        assert first_data["env"]["CLAUDE_CODE_USE_BEDROCK"] is None
        pid = int(pid_file.read_text())
        assert (home / "gateway-token").stat().st_mode & 0o077 == 0
        assert b"Traceback" not in (home / "logs" / "gateway.log").read_bytes()

        second = subprocess.run(
            [str(ponte), "--openai", "-p", "hello"],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert second.returncode == 7, (second.stdout, second.stderr)
        second_data = json.loads(output.read_text())
        assert second_data["args"] == ["-p", "hello"]
        assert second_data["env"]["ANTHROPIC_MODEL"] == "openai/claude-sonnet-5-5"
        assert second_data["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "openai/claude-opus-5-5"
        assert second_data["env"]["ANTHROPIC_AUTH_TOKEN"] == token
        assert second_data["env"]["ANTHROPIC_BASE_URL"] == first_data["env"]["ANTHROPIC_BASE_URL"]
        # The healthy gateway was reused; no second server process was spawned.
        assert int(pid_file.read_text()) == pid
        # The original binary is invoked, not replaced: our fake is what PATH resolves.
        assert Path(second_data["claude_path"]).resolve() == fake_claude.resolve()
    finally:
        if pid_file.exists():
            try:
                os.killpg(int(pid_file.read_text()), signal.SIGTERM)
                time.sleep(0.3)
            except (ProcessLookupError, PermissionError, ValueError):
                pass


def test_console_help_and_version() -> None:
    ponte = Path(sys.executable).with_name("ponte")
    help_result = subprocess.run(
        [str(ponte), "--help"], capture_output=True, text=True, timeout=10, check=False
    )
    assert help_result.returncode == 0
    assert "ponte login openai" in help_result.stdout
    assert "ponte serve" in help_result.stdout
    assert "ponte update" in help_result.stdout
    version = subprocess.run(
        [str(ponte), "--version"], capture_output=True, text=True, timeout=10, check=False
    )
    assert version.returncode == 0 and version.stdout.strip().startswith("Ponte ")


def test_stop_removes_stale_pid_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PONTE_HOME", str(tmp_path))
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    pid_file = tmp_path / "gateway.pid"
    pid_file.write_text(f"{process.pid}\n")
    assert cli.command_stop([]) == 0
    assert not pid_file.exists()


def test_stop_refuses_unrelated_live_pid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PONTE_HOME", str(tmp_path))
    pid_file = tmp_path / "gateway.pid"
    pid_file.write_text(f"{os.getpid()}\n")
    assert cli.command_stop([]) == 1
    assert pid_file.exists()


def test_serve_reports_already_running_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PONTE_HOME", str(tmp_path))
    monkeypatch.setenv("PONTE_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setattr(cli, "gateway_health", lambda base_url: {"service": "ponte"})
    assert cli.command_serve([]) == 1
    captured = capsys.readouterr()
    assert "zaten çalışıyor" in captured.err
    assert "ponte stop" in captured.err
