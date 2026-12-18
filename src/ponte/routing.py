"""Provider prefix detection and model mapping."""

from __future__ import annotations

from dataclasses import dataclass

from .config import AppConfig, resolve_model_name
from .errors import TranslationError

PROVIDER_NAMES = ("openai", "deepseek")


@dataclass(frozen=True)
class RouteDecision:
    provider: str
    requested_model: str
    upstream_model: str
    explicit_prefix: bool


def route_model(model: object, config: AppConfig) -> RouteDecision:
    if not isinstance(model, str) or not model.strip():
        raise TranslationError("model must be a non-empty string", param="model")
    if "/" in model:
        prefix, remainder = model.split("/", 1)
        if prefix.lower() in PROVIDER_NAMES and remainder:
            provider = prefix.lower()
            upstream = resolve_model_name(remainder, provider, config)
            return RouteDecision(provider, model, upstream, True)
    provider = config.default_provider
    upstream = resolve_model_name(model, provider, config)
    return RouteDecision(provider, model, upstream, False)
