"""Gateway model discovery with Claude-compatible routing aliases."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .config import NATIVE_DISCOVERY_PREFIX, AppConfig, resolve_model_name
from .providers.base import ModelInfo

PROVIDER_LABELS = {"openai": "OpenAI", "deepseek": "DeepSeek"}


def _tier(alias: str) -> str | None:
    lowered = alias.lower()
    for tier in ("opus", "sonnet", "haiku"):
        if tier in lowered:
            return tier
    return None


def _provider_label(provider: str) -> str:
    return PROVIDER_LABELS.get(provider, provider.title())


def _discoverable_native_display(provider: str, info: ModelInfo) -> str:
    label = _provider_label(provider)
    if info.display_name.lower().startswith(provider.lower()):
        return info.display_name
    return f"{label} · {info.display_name}"


def _native_discovery_suffix(provider: str, native_model: str) -> str | None:
    """Return the vendor-free suffix used by a native-model discovery alias."""

    vendor_prefix = {"openai": "gpt-", "deepseek": "deepseek-"}.get(provider)
    if vendor_prefix and native_model.startswith(vendor_prefix):
        suffix = native_model[len(vendor_prefix) :]
        if suffix:
            return suffix
    return None


def _alias_entry(
    provider: str,
    model_id: str,
    alias: str,
    config: AppConfig,
    *,
    family_default: bool = False,
) -> dict:
    tier = _tier(alias)
    upstream = resolve_model_name(alias, provider, config)
    entry: dict = {
        "id": model_id,
        "display_name": f"{_provider_label(provider)} {upstream} ({tier.title() if tier else 'Claude'} alias)",
        "description": f"Claude-compatible alias for {provider}/{upstream}.",
        "provider": provider,
        "upstream_model": upstream,
        "type": "model",
    }
    if tier:
        entry["anthropic_family_tier"] = tier
        entry["is_family_default"] = family_default
    return entry


def _provider_models(
    config: AppConfig, native: Mapping[str, Sequence[ModelInfo]]
) -> dict[str, list[ModelInfo]]:
    return {provider: list(items) for provider, items in native.items()}


def gateway_model_entries(
    config: AppConfig,
    native: Mapping[str, Sequence[ModelInfo]],
) -> list[dict]:
    """Build a discovery list with the active default provider first.

    Claude Code keeps IDs containing ``claude``/``anthropic``. Claude Desktop
    additionally rejects any ID containing another vendor's name (for example
    ``openai``, ``deepseek``, or ``gpt``). The default provider therefore gets
    unprefixed Claude family aliases and unprefixed, vendor-free
    ``claude-gateway-...`` aliases for its native models. Other providers keep
    explicitly prefixed IDs for per-session routing.
    """

    order = [config.default_provider] + [
        name for name in ("openai", "deepseek") if name != config.default_provider
    ]
    out: list[dict] = []
    seen: set[str] = set()

    # Claude Desktop only discovers "recognizably Claude" IDs: the ID may not
    # contain another provider's name. Offer the default provider's aliases
    # unprefixed, ahead of the explicitly prefixed entries for other providers.
    for alias in config.gateway.claude_model_aliases:
        if alias in seen:
            continue
        seen.add(alias)
        out.append(
            _alias_entry(
                config.default_provider,
                alias,
                alias,
                config,
                family_default=_tier(alias) == "sonnet",
            )
        )

    for provider in order:
        models = _provider_models(config, native).get(provider, [])
        if not models and provider == "openai":
            models = [ModelInfo(model, model) for model in config.openai.models]
        if not models and provider == "deepseek":
            models = [ModelInfo(model, model) for model in config.deepseek.models]
        for alias in config.gateway.claude_model_aliases:
            if provider == config.default_provider:
                continue  # unprefixed entry added above for Claude Desktop
            model_id = f"{provider}/{alias}"
            if model_id in seen:
                continue
            seen.add(model_id)
            out.append(_alias_entry(provider, model_id, alias, config))
        for info in models:
            model_id = f"{provider}/{info.id}"
            if model_id in seen:
                continue
            seen.add(model_id)
            out.append(
                {
                    "id": model_id,
                    "display_name": info.display_name,
                    "description": info.description
                    or f"{_provider_label(provider)} model {info.id}",
                    "provider": provider,
                    "upstream_model": info.id,
                    "type": "model",
                }
            )
        for info in models:
            model_id = f"{provider}/{info.id}"
            if "claude" in model_id.lower() or "anthropic" in model_id.lower():
                continue
            suffix = _native_discovery_suffix(provider, info.id)
            if suffix is None:
                continue
            discovery_id = f"{NATIVE_DISCOVERY_PREFIX}{suffix}"
            if provider != config.default_provider:
                discovery_id = f"{provider}/{discovery_id}"
            if discovery_id in seen:
                continue
            seen.add(discovery_id)
            description = info.description or f"{_provider_label(provider)} model {info.id}"
            out.append(
                {
                    "id": discovery_id,
                    "display_name": _discoverable_native_display(provider, info),
                    "description": f"{description} Claude discovery alias.",
                    "provider": provider,
                    "upstream_model": info.id,
                    "type": "model",
                }
            )
    return out


def model_list_payload(entries: Sequence[dict]) -> dict:
    return {
        "data": list(entries),
        "has_more": False,
        "first_id": entries[0]["id"] if entries else None,
        "last_id": entries[-1]["id"] if entries else None,
    }
