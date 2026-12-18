from __future__ import annotations

import io
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from ponte import launcher, warp
from ponte.config import parse_config


class _TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_warp_settings_snippet_is_valid_toml_and_matches_ponte() -> None:
    data = tomllib.loads(warp.warp_settings_snippet())
    mapping = data["agents"]["third_party"]["cli_agent_toolbar_enabled_commands"]
    assert mapping == {"^ponte(\\s|$)": "Claude"}

    pattern = re.compile(next(iter(mapping)))
    assert pattern.search("ponte")
    assert pattern.search("ponte --openai")
    assert pattern.search("ponte --deepseek --model opus")
    assert not pattern.search("pontoon")
    assert not pattern.search("wrapper ponte")


def test_warp_title_uses_bridge_mark_and_provider_label() -> None:
    assert warp.is_warp_terminal({"TERM_PROGRAM": "WarpTerminal"}) is True
    assert warp.is_warp_terminal({"TERM_PROGRAM": "Apple_Terminal"}) is False
    assert warp.is_warp_terminal({}) is False
    assert warp.ponte_tab_title("openai") == "🌉 Ponte · OpenAI"
    assert warp.ponte_tab_title("deepseek") == "🌉 Ponte · DeepSeek"


def test_osc_title_sequence_strips_control_characters() -> None:
    sequence = warp.osc_title_sequence("ponte\x07\x1bdemo")
    assert sequence == "\x1b]2;pontedemo\x07"


def test_write_tab_title_only_writes_to_a_tty() -> None:
    tty = _TTY()
    assert warp.write_tab_title("🌉 Ponte · OpenAI", tty) is True
    assert tty.getvalue() == "\x1b]2;🌉 Ponte · OpenAI\x07"

    pipe = io.StringIO()
    assert warp.write_tab_title("🌉 Ponte · OpenAI", pipe) is False
    assert pipe.getvalue() == ""


def _patch_wrapper(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stdout: io.StringIO):
    config = parse_config({})
    calls: dict[str, object] = {}

    monkeypatch.setattr(
        launcher, "ensure_gateway_running", lambda *args, **kwargs: "http://127.0.0.1:8787"
    )
    monkeypatch.setattr(launcher, "resolve_claude_binary", lambda: "/usr/bin/claude")
    monkeypatch.setattr(launcher.sys, "stdout", stdout)

    def fake_run(command: list[str], *, env: dict[str, str], check: bool):
        calls["command"] = command
        calls["env"] = env
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(launcher.subprocess, "run", fake_run)
    return config, calls


def test_warp_session_brands_tab_and_suppresses_claude_title(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TERM_PROGRAM", "WarpTerminal")
    tty = _TTY()
    config, calls = _patch_wrapper(monkeypatch, tmp_path, tty)

    code = launcher.run_claude_subprocess(
        "deepseek",
        config,
        config_path=tmp_path / "config.toml",
        args=["-p", "hi"],
        token="token",
        home=tmp_path,
    )

    assert code == 0
    assert calls["command"] == ["/usr/bin/claude", "-p", "hi"]
    assert calls["env"]["CLAUDE_CODE_DISABLE_TERMINAL_TITLE"] == "1"
    assert tty.getvalue() == "\x1b]2;🌉 Ponte · DeepSeek\x07"


def test_non_warp_session_keeps_claude_title_behavior(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    tty = _TTY()
    config, calls = _patch_wrapper(monkeypatch, tmp_path, tty)

    launcher.run_claude_subprocess(
        "openai",
        config,
        config_path=tmp_path / "config.toml",
        args=[],
        token="token",
        home=tmp_path,
    )

    assert "CLAUDE_CODE_DISABLE_TERMINAL_TITLE" not in calls["env"]
    assert tty.getvalue() == ""


def test_piped_warp_output_is_not_polluted_with_title_escape(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TERM_PROGRAM", "WarpTerminal")
    pipe = io.StringIO()
    config, calls = _patch_wrapper(monkeypatch, tmp_path, pipe)

    launcher.run_claude_subprocess(
        "openai",
        config,
        config_path=tmp_path / "config.toml",
        args=[],
        token="token",
        home=tmp_path,
    )

    assert "CLAUDE_CODE_DISABLE_TERMINAL_TITLE" not in calls["env"]
    assert pipe.getvalue() == ""
