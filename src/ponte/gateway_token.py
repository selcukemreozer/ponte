"""Persistent local gateway credential shared by `ponte serve` and `ponte`."""

from __future__ import annotations

import os
import secrets
from collections.abc import Mapping
from pathlib import Path

from filelock import FileLock

from .config import AppConfig
from .paths import ponte_home
from .security import atomic_write_text, ensure_private_dir


def get_or_create_gateway_token(
    config: AppConfig | None = None,
    *,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Return the local gateway token without ever placing it in source."""

    env = os.environ if environ is None else environ
    env_token = env.get("PONTE_GATEWAY_TOKEN")
    if env_token:
        return env_token
    if config is not None and config.gateway.gateway_token:
        return config.gateway.gateway_token
    path = (home or ponte_home()) / "gateway-token"
    ensure_private_dir(path.parent)
    with FileLock(str(path) + ".lock"):
        if path.exists():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        value = secrets.token_urlsafe(32)
        atomic_write_text(path, value + "\n")
        return value
