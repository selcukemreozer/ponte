"""TOML configuration for Ponte.

Secrets are never baked into this module or the example file. The gateway token
is generated in the private state directory; DeepSeek is read from an
environment variable or the user's ignored local TOML file.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import os
import threading
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .paths import config_path
from .security import atomic_write_text

DEFAULT_SCOPES = (
    "openid",
    "profile",
    "email",
    "offline_access",
    "resource.invoke",
    "chatgpt.tokens.use.direct",
)
DEFAULT_CLAUDE_ALIASES = (
    "claude-sonnet-5-5",
    "claude-opus-5-5",
    "claude-haiku-5-5",
)

DEFAULT_OPENAI_AUTHORIZE_URL = "https://auth.openai.com/api/accounts/authorize"
DEFAULT_OPENAI_TOKEN_URL = "https://auth.openai.com/api/accounts/oauth/token"
DEFAULT_OPENAI_REVOCATION_URL = "https://auth.openai.com/api/accounts/oauth/revoke"
DEFAULT_OPENAI_DISCOVERY_URL = "https://auth.openai.com/.well-known/openid-configuration"
DEFAULT_OPENAI_JWKS_URL = "https://auth.openai.com/.well-known/jwks.json"
DEFAULT_OPENAI_ISSUER = "https://auth.openai.com"
DEFAULT_OPENAI_RESOURCE = "https://api.openai.com/v1"
DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com/anthropic"
NATIVE_DISCOVERY_PREFIX = "claude-gateway-"


def default_provider_model_maps() -> dict[str, dict[str, str]]:
    return {
        "deepseek": {
            "claude-opus*": "deepseek-v4-pro",
            "claude-sonnet*": "deepseek-flash",
            "claude-haiku*": "deepseek-flash",
        },
        "openai": {
            "claude-opus*": "gpt-6.2-sol",
            "claude-sonnet*": "gpt-6.2-sol",
            "claude-haiku*": "gpt-6.2-sol",
        },
    }


@dataclass(frozen=True)
class GatewaySettings:
    host: str = "127.0.0.1"
    port: int = 8787
    gateway_token: str | None = None
    claude_model_aliases: tuple[str, ...] = DEFAULT_CLAUDE_ALIASES


@dataclass(frozen=True)
class OpenAISettings:
    base_url: str = "https://api.openai.com/v1"
    authorize_url: str = DEFAULT_OPENAI_AUTHORIZE_URL
    token_url: str = DEFAULT_OPENAI_TOKEN_URL
    revocation_url: str = DEFAULT_OPENAI_REVOCATION_URL
    discovery_url: str = DEFAULT_OPENAI_DISCOVERY_URL
    jwks_url: str = DEFAULT_OPENAI_JWKS_URL
    issuer: str = DEFAULT_OPENAI_ISSUER
    resource: str = DEFAULT_OPENAI_RESOURCE
    client_name: str = "Ponte"
    callback_port: int = 1455
    oauth_scopes: tuple[str, ...] = DEFAULT_SCOPES
    default_model: str = "gpt-6.2-sol"
    models: tuple[str, ...] = ("gpt-6.2-sol",)
    model_map: dict[str, str] = field(
        default_factory=lambda: default_provider_model_maps()["openai"]
    )
    tool_format: str = "namespace"
    tool_namespace: str = "ponte"
    timeout_seconds: float = 120.0


@dataclass(frozen=True)
class DeepSeekSettings:
    base_url: str = DEFAULT_DEEPSEEK_BASE_URL
    api_key_env: str = "DEEPSEEK_API_KEY"
    api_key: str | None = None
    default_model: str = "deepseek-flash"
    models: tuple[str, ...] = ("deepseek-flash", "deepseek-v4-pro")
    model_map: dict[str, str] = field(
        default_factory=lambda: default_provider_model_maps()["deepseek"]
    )
    timeout_seconds: float = 120.0


@dataclass(frozen=True)
class AppConfig:
    default_provider: str = "deepseek"
    gateway: GatewaySettings = field(default_factory=GatewaySettings)
    openai: OpenAISettings = field(default_factory=OpenAISettings)
    deepseek: DeepSeekSettings = field(default_factory=DeepSeekSettings)
    verify_oauth_on_startup: bool = True
    max_body_bytes: int = 16 * 1024 * 1024

    def model_map_for(self, provider: str) -> dict[str, str]:
        if provider == "deepseek":
            return self.deepseek.model_map
        if provider == "openai":
            return self.openai.model_map
        raise ConfigError(f"Unknown provider: {provider}")

    def default_model_for(self, provider: str) -> str:
        if provider == "deepseek":
            return self.deepseek.default_model
        if provider == "openai":
            return self.openai.default_model
        raise ConfigError(f"Unknown provider: {provider}")


def _table(parent: dict[str, Any], key: str) -> dict[str, Any]:
    value = parent.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"{key} must be a TOML table")
    return value


def _str(table: dict[str, Any], key: str, default: str) -> str:
    value = table.get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{key} must be a non-empty string")
    return value


def _optional_str(table: dict[str, Any], key: str) -> str | None:
    value = table.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{key} must be a string")
    return value or None


def _int(table: dict[str, Any], key: str, default: int, *, low: int, high: int) -> int:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ConfigError(f"{key} must be an integer in [{low}, {high}]")
    return value


def _float(table: dict[str, Any], key: str, default: float) -> float:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{key} must be a positive number")
    return float(value)


def _bool(table: dict[str, Any], key: str, default: bool) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{key} must be a boolean")
    return value


def _strings(table: dict[str, Any], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    value = table.get(key, list(default))
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) and item for item in value)
    ):
        raise ConfigError(f"{key} must be a non-empty list of strings")
    return tuple(value)


def _model_map(raw: Any, default: dict[str, str]) -> dict[str, str]:
    if raw is None:
        return dict(default)
    if not isinstance(raw, dict) or not all(
        isinstance(pattern, str) and pattern and isinstance(target, str) and target
        for pattern, target in raw.items()
    ):
        raise ConfigError("model_map must map non-empty string patterns to non-empty model IDs")
    return dict(raw)


def parse_config(raw: dict[str, Any]) -> AppConfig:
    default_provider = raw.get("default_provider", "deepseek")
    if default_provider not in {"openai", "deepseek"}:
        raise ConfigError("default_provider must be 'openai' or 'deepseek'")

    gateway_table = _table(raw, "gateway")
    # Accept the common flat form too.
    host = _str(raw, "gateway_host", _str(gateway_table, "host", "127.0.0.1"))
    port = _int(
        raw, "gateway_port", _int(gateway_table, "port", 8787, low=1, high=65535), low=1, high=65535
    )
    token = _optional_str(gateway_table, "gateway_token") or _optional_str(raw, "gateway_token")
    aliases = _strings(
        raw,
        "claude_model_aliases",
        DEFAULT_CLAUDE_ALIASES,
    )
    gateway = GatewaySettings(
        host=host, port=port, gateway_token=token, claude_model_aliases=aliases
    )

    providers = _table(raw, "providers")
    openai_table = _table(providers, "openai")
    deepseek_table = _table(providers, "deepseek")
    shared_map = raw.get("model_map")

    openai_defaults = OpenAISettings()
    openai = OpenAISettings(
        base_url=_str(openai_table, "base_url", openai_defaults.base_url).rstrip("/"),
        authorize_url=_str(openai_table, "authorize_url", openai_defaults.authorize_url),
        token_url=_str(openai_table, "token_url", openai_defaults.token_url),
        revocation_url=_str(openai_table, "revocation_url", openai_defaults.revocation_url),
        discovery_url=_str(openai_table, "discovery_url", openai_defaults.discovery_url),
        jwks_url=_str(openai_table, "jwks_url", openai_defaults.jwks_url),
        issuer=_str(openai_table, "issuer", openai_defaults.issuer).rstrip("/"),
        resource=_str(openai_table, "resource", openai_defaults.resource),
        client_name=_str(openai_table, "client_name", openai_defaults.client_name),
        callback_port=_int(
            openai_table, "callback_port", openai_defaults.callback_port, low=0, high=65535
        ),
        oauth_scopes=_strings(openai_table, "oauth_scopes", DEFAULT_SCOPES),
        default_model=_str(openai_table, "default_model", openai_defaults.default_model),
        models=_strings(openai_table, "models", openai_defaults.models),
        model_map=_model_map(openai_table.get("model_map", shared_map), openai_defaults.model_map),
        tool_format=_str(openai_table, "tool_format", openai_defaults.tool_format).lower(),
        tool_namespace=_str(openai_table, "tool_namespace", openai_defaults.tool_namespace),
        timeout_seconds=_float(openai_table, "timeout_seconds", openai_defaults.timeout_seconds),
    )
    if openai.tool_format not in {"namespace", "top-level", "top_level"}:
        raise ConfigError("providers.openai.tool_format must be 'namespace' or 'top-level'")

    deepseek_defaults = DeepSeekSettings()
    deepseek = DeepSeekSettings(
        base_url=_str(deepseek_table, "base_url", deepseek_defaults.base_url).rstrip("/"),
        api_key_env=_str(deepseek_table, "api_key_env", deepseek_defaults.api_key_env),
        api_key=_optional_str(deepseek_table, "api_key"),
        default_model=_str(deepseek_table, "default_model", deepseek_defaults.default_model),
        models=_strings(deepseek_table, "models", deepseek_defaults.models),
        model_map=_model_map(
            deepseek_table.get("model_map", shared_map), deepseek_defaults.model_map
        ),
        timeout_seconds=_float(
            deepseek_table, "timeout_seconds", deepseek_defaults.timeout_seconds
        ),
    )
    if deepseek.default_model not in deepseek.models:
        raise ConfigError("providers.deepseek.default_model must be in its models list")
    if openai.default_model not in openai.models:
        # A live account catalog may include a different default; keep fallback
        # consistent so offline discovery has a real, full model ID.
        raise ConfigError("providers.openai.default_model must be in its models list")

    return AppConfig(
        default_provider=default_provider,
        gateway=gateway,
        openai=openai,
        deepseek=deepseek,
        verify_oauth_on_startup=_bool(raw, "verify_oauth_on_startup", True),
        max_body_bytes=_int(
            raw, "max_body_bytes", 16 * 1024 * 1024, low=1024, high=256 * 1024 * 1024
        ),
    )


def _with_env(config: AppConfig) -> AppConfig:
    provider = os.environ.get("DEFAULT_PROVIDER")
    if provider:
        provider = provider.lower()
        if provider not in {"openai", "deepseek"}:
            raise ConfigError("DEFAULT_PROVIDER must be 'openai' or 'deepseek'")
        config = dataclasses.replace(config, default_provider=provider)
    base_url = os.environ.get("DEEPSEEK_BASE_URL")
    if base_url:
        config = dataclasses.replace(
            config, deepseek=dataclasses.replace(config.deepseek, base_url=base_url.rstrip("/"))
        )
    host = os.environ.get("PONTE_HOST")
    port = os.environ.get("PONTE_PORT")
    if host or port:
        gateway = config.gateway
        if host:
            gateway = dataclasses.replace(gateway, host=host)
        if port:
            try:
                parsed = int(port)
            except ValueError as exc:
                raise ConfigError("PONTE_PORT must be an integer") from exc
            if not 1 <= parsed <= 65535:
                raise ConfigError("PONTE_PORT must be in [1, 65535]")
            gateway = dataclasses.replace(gateway, port=parsed)
        config = dataclasses.replace(config, gateway=gateway)
    return config


def read_config_file(path: Path) -> AppConfig:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"Configuration file not found: {path}") from exc
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Could not read configuration {path}: {exc}") from exc
    return parse_config(raw)


_DEFAULT_CONFIG_TEXT = """\
# Ponte configuration (created automatically). See config.example.toml.
default_provider = "deepseek"
gateway_host = "127.0.0.1"
gateway_port = 8787

[providers.openai]
default_model = "gpt-6.2-sol"
models = ["gpt-6.2-sol"]

[providers.openai.model_map]
"claude-opus*" = "gpt-6.2-sol"
"claude-sonnet*" = "gpt-6.2-sol"
"claude-haiku*" = "gpt-6.2-sol"

[providers.deepseek]
default_model = "deepseek-flash"
models = ["deepseek-flash", "deepseek-v4-pro"]

[providers.deepseek.model_map]
"claude-opus*" = "deepseek-v4-pro"
"claude-sonnet*" = "deepseek-flash"
"claude-haiku*" = "deepseek-flash"
"""


def ensure_config_file(path: Path) -> Path:
    if not path.exists():
        atomic_write_text(path, _DEFAULT_CONFIG_TEXT, mode=0o600)
    return path


class ConfigStore:
    """Reload TOML when its mtime/size changes, without a process restart."""

    def __init__(self, path: Path | None = None, *, create: bool = True):
        self.path = path or config_path()
        if create:
            ensure_config_file(self.path)
        self._lock = threading.Lock()
        self._signature: tuple[int, int] | None = None
        self._config: AppConfig | None = None

    def get(self) -> AppConfig:
        with self._lock:
            try:
                stat = self.path.stat()
                signature = (stat.st_mtime_ns, stat.st_size)
            except FileNotFoundError as exc:
                raise ConfigError(f"Configuration file not found: {self.path}") from exc
            if signature != self._signature or self._config is None:
                self._config = read_config_file(self.path)
                self._signature = signature
            return _with_env(self._config)

    def reload(self) -> AppConfig:
        with self._lock:
            self._signature = None
            self._config = None
        return self.get()


def resolve_model_name(model: str, provider: str, config: AppConfig) -> str:
    """Return the provider-native model for a gateway-facing model ID.

    Prefix removal happens in the router. This helper applies the configured
    wildcard mapping (for example ``claude-opus*`` -> ``deepseek-v4-pro``).
    """

    lowered = model.lower()
    if lowered == "default":
        return config.default_model_for(provider)
    if lowered in {"opus", "sonnet", "haiku"}:
        for alias in config.gateway.claude_model_aliases:
            if lowered in alias.lower():
                return resolve_model_name(alias, provider, config)
    mapping = config.model_map_for(provider)
    for pattern, target in mapping.items():
        if fnmatch.fnmatchcase(lowered, pattern.lower()):
            return target
    # Discovery aliases for native provider models use the reserved
    # ``claude-gateway-`` prefix. They are shown unprefixed for the default
    # provider so Claude Desktop accepts them, and prefixed for other providers.
    # Unwrap the alias back to the real upstream model ID. OpenAI's ``gpt-`` and
    # DeepSeek's ``deepseek-`` marker are not included in the discovery alias:
    # Claude Desktop rejects model IDs that contain another vendor's name.
    if lowered.startswith(NATIVE_DISCOVERY_PREFIX):
        native_model = model[len(NATIVE_DISCOVERY_PREFIX) :]
        if native_model:
            if provider == "openai" and not native_model.lower().startswith("gpt-"):
                native_model = f"gpt-{native_model}"
            if provider == "deepseek" and not native_model.lower().startswith("deepseek-"):
                native_model = f"deepseek-{native_model}"
            return native_model
    if provider == "deepseek":
        if model in config.deepseek.models or model.startswith("deepseek-"):
            return model
        # DeepSeek's Anthropic endpoint treats every other claude* alias as Flash.
        if lowered.startswith("claude"):
            return config.deepseek.default_model
    if provider == "openai" and lowered.startswith("claude"):
        return config.openai.default_model
    return model
