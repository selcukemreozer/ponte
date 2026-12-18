"""Warp Terminal tab branding for Ponte's Claude Code wrapper.

Warp shows the brand logo of a CLI agent in its tab strip when the command is
one of its built-in agents (or a command regex mapped to one). It has no
setting for a custom SVG icon yet (warpdotdev/warp#13519), so ``ponte`` maps
itself to Warp's Claude Code identity (Ponte wraps the original Claude Code
CLI) and writes its own tab title with OSC 2.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from typing import TextIO

WARP_TERM_PROGRAM = "WarpTerminal"
WARP_AGENT_PATTERN = r"^ponte(\s|$)"
WARP_AGENT_NAME = "Claude"
PONTE_TAB_MARK = "🌉"

_PROVIDER_LABELS = {"openai": "OpenAI", "deepseek": "DeepSeek"}


def is_warp_terminal(env: Mapping[str, str] | None = None) -> bool:
    """Return True for a Warp session (Warp sets ``TERM_PROGRAM=WarpTerminal``)."""

    environment = os.environ if env is None else env
    return environment.get("TERM_PROGRAM") == WARP_TERM_PROGRAM


def ponte_tab_title(provider: str) -> str:
    """Return the Warp tab title for a wrapped session using ``provider``."""

    label = _PROVIDER_LABELS.get(provider, provider)
    return f"{PONTE_TAB_MARK} Ponte · {label}"


def osc_title_sequence(title: str) -> str:
    """Build an OSC 2 (window/tab title) sequence.

    Warp reads OSC 0 and OSC 2 as its tab title. Control characters are
    stripped so user/provider text can never terminate the sequence early.
    """

    cleaned = title.replace("\x1b", "").replace("\x07", "")
    return f"\x1b]2;{cleaned}\x07"


def write_tab_title(title: str, stream: TextIO | None = None) -> bool:
    """Write ``title`` to a terminal tab. Return False when output is not a TTY.

    Escape sequences must never leak into piped output (for example
    ``ponte --print ... | jq``), so this is a no-op unless the stream is a
    terminal.
    """

    target = sys.stdout if stream is None else stream
    try:
        if not target.isatty():
            return False
    except (AttributeError, OSError):
        return False
    try:
        target.write(osc_title_sequence(title))
        target.flush()
    except (OSError, ValueError):
        return False
    return True


def warp_settings_snippet() -> str:
    """Return the Warp ``settings.toml`` snippet that enables the agent icon."""

    # json.dumps produces a TOML-compatible basic string for this pattern
    # (backslashes and quotes escaped the same way).
    pattern = json.dumps(WARP_AGENT_PATTERN)
    return (
        "[agents.third_party]\n"
        f"cli_agent_toolbar_enabled_commands = {{ {pattern} = "
        f'"{WARP_AGENT_NAME}" }}\n'
    )
