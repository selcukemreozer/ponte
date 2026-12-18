"""Stable, opaque host identifier for Sign in with ChatGPT."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from filelock import FileLock

from ..paths import allcode_home
from ..security import atomic_write_json, ensure_private_dir


def _validate_host_id(value: str) -> str:
    prefix = "urn:uuid:"
    if not isinstance(value, str) or not value.startswith(prefix):
        raise ValueError("ext_agent_host_id must be a urn:uuid: value")
    parsed = uuid.UUID(value[len(prefix) :])
    if str(parsed) != value[len(prefix) :].lower():
        # uuid.UUID accepts many spellings; persist canonical hyphenated UUIDs.
        value = prefix + str(parsed)
    return value


def host_id_file(home: Path | None = None) -> Path:
    return (home or allcode_home()) / "host-id.json"


def load_or_create_host_id(home: Path | None = None) -> str:
    """Return this installation's persistent host ID.

    The value is generated once as a UUIDv4 URN and survives restarts,
    re-logins, and account changes. A lock makes concurrent first launches
    agree on a single value.
    """

    path = host_id_file(home)
    ensure_private_dir(path.parent)
    lock = FileLock(str(path) + ".lock")
    with lock:
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                return _validate_host_id(raw["ext_agent_host_id"])
            except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    f"Invalid host ID file {path}. Remove it only if you accept a new host identity."
                ) from exc
        value = f"urn:uuid:{uuid.uuid4()}"
        atomic_write_json(path, {"ext_agent_host_id": value})
        return value
