"""Provider adapter interface shared by OpenAI OAuth and DeepSeek."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ModelInfo:
    """A provider-native, active model entry (without the gateway prefix)."""

    id: str
    display_name: str
    description: str = ""


@dataclass
class ProviderResult:
    """A response ready for the gateway to send to an Anthropic client.

    JSON results carry ``body``. Streaming results carry an async iterator of
    encoded Anthropic SSE chunks. Exactly one of the two is populated.
    """

    status_code: int = 200
    media_type: str = "application/json"
    body: dict[str, Any] | None = None
    stream: AsyncIterator[bytes] | None = None
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def is_streaming(self) -> bool:
        return self.stream is not None


class ProviderAdapter(ABC):
    """A protocol-local adapter behind the router."""

    name: str

    @abstractmethod
    async def list_models(self) -> list[ModelInfo]:
        """Return active provider-native models, best effort."""

    @abstractmethod
    async def create_message(
        self,
        payload: dict[str, Any],
        *,
        upstream_model: str,
        stream: bool,
    ) -> ProviderResult:
        """Translate or pass through one Messages API request."""
