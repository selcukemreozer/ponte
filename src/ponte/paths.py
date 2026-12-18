"""Locations of Ponte's user-private local files."""

from __future__ import annotations

import os
from pathlib import Path


def ponte_home() -> Path:
    """Return the single private home used for configuration and credentials."""

    override = os.environ.get("PONTE_HOME")
    base = Path(override).expanduser() if override else Path.home() / ".ponte"
    return base.resolve()


def config_path() -> Path:
    """Resolve the TOML config path.

    Explicit ``PONTE_CONFIG`` wins. A ``config.toml`` in the current directory
    is intentionally next so a local checkout can be configured without editing
    the per-user file. Otherwise the private per-user location is used.
    """

    explicit = os.environ.get("PONTE_CONFIG")
    if explicit:
        return Path(explicit).expanduser().resolve()
    local = Path.cwd() / "config.toml"
    if local.is_file():
        return local.resolve()
    return ponte_home() / "config.toml"


def credentials_path() -> Path:
    return ponte_home() / "credentials.json"


def registration_path() -> Path:
    return ponte_home() / "openai-registration.json"


def host_id_path() -> Path:
    return ponte_home() / "host-id.json"


def gateway_token_path() -> Path:
    return ponte_home() / "gateway-token"
