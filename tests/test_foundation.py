from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from allcode.auth.host_id import load_or_create_host_id
from allcode.config import ConfigStore, parse_config, resolve_model_name
from allcode.errors import ConfigError
from allcode.security import atomic_write_json


def test_default_config_written_and_reloaded(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    store = ConfigStore(path)
    cfg = store.get()
    assert cfg.default_provider == "deepseek"
    assert path.exists()
    text = path.read_text()
    assert text.count("default_provider") == 1
    assert path.stat().st_mode & 0o077 == 0


def test_config_hot_reload(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        'default_provider = "deepseek"\ngateway_port = 9001\n'
        '[providers.deepseek]\ndefault_model = "deepseek-flash"\nmodels = ["deepseek-flash"]\n',
        encoding="utf-8",
    )
    store = ConfigStore(path)
    assert store.get().gateway.port == 9001
    path.write_text(
        'default_provider = "openai"\ngateway_port = 9002\n'
        '[providers.deepseek]\ndefault_model = "deepseek-flash"\nmodels = ["deepseek-flash"]\n'
        '[providers.openai]\ndefault_model = "gpt-test"\nmodels = ["gpt-test"]\n',
        encoding="utf-8",
    )
    cfg = store.get()
    assert cfg.default_provider == "openai"
    assert cfg.gateway.port == 9002
    assert cfg.openai.default_model == "gpt-test"


def test_env_overrides_do_not_mutate_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.toml"
    store = ConfigStore(path)
    monkeypatch.setenv("DEFAULT_PROVIDER", "openai")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://127.0.0.1:9999/anthropic")
    cfg = store.get()
    assert cfg.default_provider == "openai"
    assert cfg.deepseek.base_url == "http://127.0.0.1:9999/anthropic"
    assert 'default_provider = "deepseek"' in path.read_text()


def test_invalid_config_has_clear_error(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('default_provider = "other"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="default_provider"):
        ConfigStore(path).get()


def test_model_mapping_and_native_models() -> None:
    cfg = parse_config({})
    assert resolve_model_name("claude-opus-5-5", "deepseek", cfg) == "deepseek-v4-pro"
    assert resolve_model_name("claude-sonnet-5-5", "deepseek", cfg) == "deepseek-flash"
    assert resolve_model_name("claude-haiku-5-5", "deepseek", cfg) == "deepseek-flash"
    assert resolve_model_name("deepseek-v4-pro", "deepseek", cfg) == "deepseek-v4-pro"
    assert resolve_model_name("claude-opus-5-5", "openai", cfg) == "gpt-6.2-sol"


def test_host_id_is_uuid_urn_and_stable(tmp_path: Path) -> None:
    first = load_or_create_host_id(tmp_path)
    second = load_or_create_host_id(tmp_path)
    assert first == second
    assert first.startswith("urn:uuid:")
    assert (tmp_path / "host-id.json").stat().st_mode & 0o077 == 0
    import uuid

    assert uuid.UUID(first.removeprefix("urn:uuid:")).version == 4


def test_atomic_json_has_owner_only_mode(tmp_path: Path) -> None:
    target = tmp_path / "private" / "credential.json"
    atomic_write_json(target, {"sentinel": "not-a-real-token"})
    assert json.loads(target.read_text()) == {"sentinel": "not-a-real-token"}
    if os.name == "posix":
        assert target.stat().st_mode & 0o077 == 0
        assert target.parent.stat().st_mode & 0o077 == 0
