"""`ponte` wrapper helpers: child-only environment, auto-start, and Claude exec."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

from .config import AppConfig
from .errors import ConfigError
from .gateway_token import get_or_create_gateway_token
from .paths import ponte_home
from .security import atomic_write_text, ensure_private_dir
from .warp import is_warp_terminal, ponte_tab_title, write_tab_title


class GatewayLaunchError(RuntimeError):
    """The wrapper could not start or verify the local gateway."""


def gateway_base_url(config: AppConfig) -> str:
    host = config.gateway.host
    if host == "::1":
        host = "[::1]"
    return f"http://{host}:{config.gateway.port}"


def _alias_for_tier(config: AppConfig, tier: str) -> str:
    for alias in config.gateway.claude_model_aliases:
        if tier in alias.lower():
            return alias
    raise ConfigError(f"claude_model_aliases içinde {tier} ailesi için bir keşif kimliği yok")


def provider_model_environment(config: AppConfig, provider: str) -> dict[str, str]:
    """Return Claude-recognizable model IDs for one child session.

    The default provider uses the unprefixed IDs shown in Claude Desktop's
    discovery list; another provider gets an explicit routing prefix.
    """

    if provider not in {"openai", "deepseek"}:
        raise ConfigError(f"Unknown provider: {provider}")
    prefix = "" if provider == config.default_provider else f"{provider}/"
    sonnet = f"{prefix}{_alias_for_tier(config, 'sonnet')}"
    opus = f"{prefix}{_alias_for_tier(config, 'opus')}"
    haiku = f"{prefix}{_alias_for_tier(config, 'haiku')}"
    return {
        "ANTHROPIC_MODEL": sonnet,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": sonnet,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": opus,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": haiku,
        # Current Claude Code builds also expose a built-in Fable alias. Pin it
        # to this session's provider too, rather than falling back to the
        # gateway's configured default provider.
        "ANTHROPIC_DEFAULT_FABLE_MODEL": opus,
        # Older Claude Code releases still consult this variable for quick tasks.
        "ANTHROPIC_SMALL_FAST_MODEL": haiku,
    }


def build_child_environment(
    provider: str,
    config: AppConfig,
    gateway_token: str,
    *,
    base_environment: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Make a new env mapping; the parent process environment is never mutated."""

    env = dict(os.environ if base_environment is None else base_environment)
    # A stray Anthropic API key or a direct cloud-provider switch would bypass
    # the local gateway. Remove them only from the child's copy.
    for key in (
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
        "CLAUDE_CODE_USE_ANTHROPIC_AWS",
    ):
        env.pop(key, None)
    env.update(
        {
            "ANTHROPIC_BASE_URL": gateway_base_url(config),
            "ANTHROPIC_AUTH_TOKEN": gateway_token,
            "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "1",
        }
    )
    env.update(provider_model_environment(config, provider))
    return env


def gateway_health(base_url: str, *, timeout: float = 0.6) -> dict[str, Any] | None:
    try:
        response = httpx.get(
            f"{base_url}/healthz", timeout=timeout, trust_env=False, follow_redirects=False
        )
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("service") != "ponte":
        return None
    return data


def gateway_accepts_token(base_url: str, token: str, *, timeout: float = 1.0) -> bool:
    try:
        response = httpx.get(
            f"{base_url}/v1/auth-check",
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
        )
    except httpx.HTTPError:
        return False
    return response.status_code == 200


def _log_tail(path: Path, max_lines: int = 12) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-max_lines:])


def start_gateway_process(config_path: Path, home: Path) -> subprocess.Popen[bytes]:
    logs = home / "logs"
    ensure_private_dir(logs)
    log_path = logs / "gateway.log"
    env = os.environ.copy()
    env["PONTE_CONFIG"] = str(config_path)
    env["PONTE_HOME"] = str(home)
    command = [sys.executable, "-m", "ponte", "serve"]
    with open(log_path, "ab", buffering=0) as log_file:
        kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": log_file,
            "stderr": subprocess.STDOUT,
            "env": env,
            "close_fds": True,
        }
        if os.name == "posix":
            kwargs["start_new_session"] = True
        else:
            kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        process = subprocess.Popen(command, **kwargs)
    try:
        atomic_write_text(home / "gateway.pid", f"{process.pid}\n")
    except OSError:
        pass
    return process


def ensure_gateway_running(
    config: AppConfig,
    config_path: Path,
    home: Path,
    *,
    token: str | None = None,
    startup_timeout: float = 15.0,
) -> str:
    """Return the base URL after ensuring a working local Ponte gateway."""

    base = gateway_base_url(config)
    if gateway_health(base) is not None:
        if token is not None and not gateway_accepts_token(base, token):
            raise GatewayLaunchError(
                f"{base} üzerinde çalışan Ponte gateway'i bu oturumun token'ını kabul etmiyor. "
                "Farklı PONTE_HOME veya PONTE_GATEWAY_TOKEN kullanıyorsanız portu değiştirin."
            )
        return base
    process = start_gateway_process(config_path, home)
    deadline = time.monotonic() + startup_timeout
    log_path = home / "logs" / "gateway.log"
    while time.monotonic() < deadline:
        if gateway_health(base) is not None:
            if token is not None and not gateway_accepts_token(base, token):
                raise GatewayLaunchError(
                    f"{base} üzerindeki gateway yanıt veriyor ancak oturum token'ı reddediliyor."
                )
            return base
        if process.poll() is not None:
            tail = _log_tail(log_path)
            detail = f"\nSon günlük satırları:\n{tail}" if tail else ""
            raise GatewayLaunchError(
                f"Ponte gateway arka planda başlayamadı (çıkış kodu {process.returncode}). "
                f"Günlük: {log_path}{detail}"
            )
        time.sleep(0.15)
    raise GatewayLaunchError(
        f"Ponte gateway {startup_timeout:.0f} saniye içinde hazır olmadı. Günlük: {log_path}"
    )


def resolve_claude_binary() -> str:
    binary = shutil.which("claude")
    if not binary:
        raise GatewayLaunchError(
            "Sistemde `claude` komutu bulunamadı. Claude Code CLI'yi PATH'inize ekleyin."
        )
    return binary


def run_claude_subprocess(
    provider: str,
    config: AppConfig,
    *,
    config_path: Path,
    args: list[str],
    token: str | None = None,
    home: Path | None = None,
    startup_timeout: float = 15.0,
) -> int:
    home = home or ponte_home()
    token = token or get_or_create_gateway_token(config, home=home)
    ensure_gateway_running(
        config,
        config_path,
        home,
        token=token,
        startup_timeout=startup_timeout,
    )
    env = build_child_environment(provider, config, token)
    binary = resolve_claude_binary()
    if is_warp_terminal() and write_tab_title(ponte_tab_title(provider)):
        # Warp tab titles come from OSC 2. Claude Code would otherwise replace
        # our Ponte title with its own context-based title while it runs.
        env["CLAUDE_CODE_DISABLE_TERMINAL_TITLE"] = "1"
    try:
        completed = subprocess.run([binary, *args], env=env, check=False)
    except FileNotFoundError as exc:
        raise GatewayLaunchError("Claude Code binary'si başlatılamadı.") from exc
    return int(completed.returncode)
