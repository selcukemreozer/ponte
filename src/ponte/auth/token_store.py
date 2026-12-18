"""Protected token storage and serialized OpenAI refresh-token rotation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from filelock import FileLock, Timeout

from ..config import AppConfig
from ..errors import (
    CredentialStoreError,
    OAuthNotLoggedIn,
    OAuthRefreshError,
    OAuthScopeError,
)
from ..paths import ponte_home
from ..security import atomic_write_json, ensure_private_dir, read_json, warn_if_permissive

CHATGPT_SCOPE = "chatgpt.tokens.use.direct"
REFRESH_ERROR_CODES = {
    "invalid_grant",
    "invalid_refresh_token",
    "token_expired",
    "refresh_token_expired",
    "refresh_token_invalidated",
    "refresh_token_reused",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def format_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


@dataclass(frozen=True)
class CredentialRecord:
    client_id: str
    ext_agent_host_id: str
    access_token: str
    refresh_token: str
    token_type: str
    expires_in: int
    expires_at: str
    saved_at: str
    scopes: tuple[str, ...]
    id_token: str | None = None
    subject: str | None = None
    email: str | None = None
    issuer: str | None = None
    earliest_refresh_at: str | None = None
    reauth_required: bool = False
    version: int = 1

    @property
    def chatgpt_plan_enabled(self) -> bool:
        return CHATGPT_SCOPE in self.scopes

    def expiry(self) -> datetime:
        parsed = parse_timestamp(self.expires_at)
        if parsed is None:
            raise CredentialStoreError("Credential expiry is invalid; sign in again")
        return parsed

    def is_refresh_due(self, now: datetime, skew_seconds: int = 300) -> bool:
        if now + timedelta(seconds=skew_seconds) < self.expiry():
            return False
        earliest = parse_timestamp(self.earliest_refresh_at)
        return not (earliest is not None and now < earliest)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CredentialRecord:
        if not isinstance(raw, dict):
            raise CredentialStoreError("Credential file is not a JSON object")
        required = [
            "client_id",
            "ext_agent_host_id",
            "access_token",
            "refresh_token",
            "token_type",
            "expires_in",
            "expires_at",
            "saved_at",
            "scopes",
        ]
        missing = [field for field in required if field not in raw]
        if missing:
            raise CredentialStoreError(f"Credential file is missing: {', '.join(missing)}")
        scopes = raw.get("scopes", [])
        if not isinstance(scopes, list) or not all(isinstance(scope, str) for scope in scopes):
            raise CredentialStoreError("Credential scopes must be a list of strings")
        try:
            return cls(
                client_id=str(raw["client_id"]),
                ext_agent_host_id=str(raw["ext_agent_host_id"]),
                access_token=str(raw["access_token"]),
                refresh_token=str(raw["refresh_token"]),
                token_type=str(raw["token_type"]),
                expires_in=int(raw["expires_in"]),
                expires_at=str(raw["expires_at"]),
                saved_at=str(raw["saved_at"]),
                scopes=tuple(scopes),
                id_token=raw.get("id_token"),
                subject=raw.get("subject"),
                email=raw.get("email"),
                issuer=raw.get("issuer"),
                earliest_refresh_at=raw.get("earliest_refresh_at"),
                reauth_required=bool(raw.get("reauth_required", False)),
                version=int(raw.get("version", 1)),
            )
        except (TypeError, ValueError) as exc:
            raise CredentialStoreError(f"Credential file is invalid: {exc}") from exc

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["scopes"] = list(self.scopes)
        return value


def _error_details(response: httpx.Response) -> tuple[str | None, str]:
    try:
        payload = response.json()
    except ValueError:
        return None, response.text[:500]
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        return error.get("code") or error.get("type"), error.get("message") or response.text[:500]
    if isinstance(error, str):
        return error, payload.get("error_description") or payload.get("message") or error
    return None, str(payload.get("error_description") or payload.get("message") or payload)[:500]


class CredentialStore:
    """Owner-only JSON storage with cross-process refresh serialization."""

    def __init__(
        self,
        home: Path | None = None,
        *,
        client_factory: Callable[[], httpx.Client] | None = None,
    ):
        self.home = (home or ponte_home()).expanduser()
        self.credentials_path = self.home / "credentials.json"
        self.registration_path = self.home / "openai-registration.json"
        self.lock_path = self.home / "credentials.lock"
        self._client_factory = client_factory or (
            lambda: httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0), follow_redirects=False)
        )

    def load_credentials(self) -> CredentialRecord:
        if not self.credentials_path.exists():
            raise OAuthNotLoggedIn("OpenAI oturumu yok. Önce `ponte login openai` çalıştırın.")
        warn_if_permissive(self.credentials_path)
        raw = read_json(self.credentials_path)
        return CredentialRecord.from_dict(raw)

    def save_credentials(self, record: CredentialRecord) -> None:
        atomic_write_json(self.credentials_path, record.to_dict())

    def load_registration(self) -> dict[str, Any] | None:
        if not self.registration_path.exists():
            return None
        raw = read_json(self.registration_path)
        if not isinstance(raw, dict) or not isinstance(raw.get("client_id"), str):
            raise CredentialStoreError("OpenAI registration file is invalid")
        return raw

    def save_registration(self, registration: dict[str, Any]) -> None:
        atomic_write_json(self.registration_path, registration)

    def refresh_if_needed(
        self,
        config: AppConfig,
        *,
        now: datetime | None = None,
        skew_seconds: int = 300,
        force: bool = False,
    ) -> str:
        """Return a usable access token, refreshing and rotating under a lock."""

        ensure_private_dir(self.home)
        lock = FileLock(str(self.lock_path), timeout=45)
        try:
            with lock:
                record = self.load_credentials()
                current = now or utcnow()
                if not record.chatgpt_plan_enabled:
                    raise OAuthScopeError(
                        "OpenAI oturumu `chatgpt.tokens.use.direct` kapsamına sahip değil. "
                        "`ponte login openai` ile ChatGPT plan kullanımını yeniden onaylayın."
                    )
                if record.reauth_required:
                    raise OAuthRefreshError(
                        "OpenAI oturumunun yenilenmesi gerekiyor. `ponte login openai` çalıştırın.",
                        reauth_required=True,
                    )
                if not force and not record.is_refresh_due(current, skew_seconds):
                    return record.access_token
                refreshed = self._refresh_locked(record, config, current)
                return refreshed.access_token
        except Timeout as exc:
            raise OAuthRefreshError("Token yenileme kilidi zaman aşımına uğradı.") from exc

    def _refresh_locked(
        self, record: CredentialRecord, config: AppConfig, now: datetime
    ) -> CredentialRecord:
        if not record.refresh_token:
            raise OAuthRefreshError(
                "OpenAI refresh token bulunamadı. `ponte login openai` çalıştırın.",
                reauth_required=True,
            )
        data = {
            "grant_type": "refresh_token",
            "client_id": record.client_id,
            "refresh_token": record.refresh_token,
            "resource": config.openai.resource,
        }
        try:
            with self._client_factory() as client:
                response = client.post(config.openai.token_url, data=data)
        except httpx.HTTPError as exc:
            raise OAuthRefreshError(
                f"OpenAI token yenileme isteği başarısız: {exc.__class__.__name__}. "
                "Kimlik bilgileri korundu; biraz sonra tekrar deneyin."
            ) from exc

        if response.status_code >= 400:
            code, detail = _error_details(response)
            if code in REFRESH_ERROR_CODES or (not code and response.status_code in {400, 401}):
                invalidated = replace(
                    record,
                    access_token="",
                    refresh_token="",
                    reauth_required=True,
                )
                self.save_credentials(invalidated)
                raise OAuthRefreshError(
                    f"OpenAI refresh token artık kullanılamıyor ({code or response.status_code}). "
                    "`ponte login openai` ile yeniden giriş yapın.",
                    code=code,
                    reauth_required=True,
                )
            raise OAuthRefreshError(
                f"OpenAI token yenileme hatası (HTTP {response.status_code}): {detail[:300]}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise OAuthRefreshError("OpenAI token yenileme yanıtı geçerli JSON değil.") from exc
        if not isinstance(payload, dict):
            raise OAuthRefreshError("OpenAI token yenileme yanıtı beklenmeyen biçimde.")
        access_token = payload.get("access_token")
        refresh_token = payload.get("refresh_token")
        if not isinstance(access_token, str) or not access_token:
            raise OAuthRefreshError("OpenAI token yenileme yanıtında access_token yok.")
        if not isinstance(refresh_token, str) or not refresh_token:
            # Never overwrite a potentially still-usable rotating token with
            # an older value when the upstream response is malformed.
            raise OAuthRefreshError("OpenAI token yenileme yanıtında rotasyonlu refresh_token yok.")

        scopes = record.scopes
        raw_scope = payload.get("scope")
        if isinstance(raw_scope, str) and raw_scope.strip():
            scopes = tuple(raw_scope.split())
        try:
            expires_in = int(payload.get("expires_in", record.expires_in))
        except (TypeError, ValueError) as exc:
            raise OAuthRefreshError(
                "OpenAI token yenileme yanıtındaki expires_in geçersiz."
            ) from exc
        saved_at = utcnow() if now is None else now
        earliest = payload.get("earliest_refresh_at")
        if earliest is not None and parse_timestamp(earliest) is None:
            earliest = record.earliest_refresh_at
        if earliest is None:
            earliest = None
        updated = replace(
            record,
            access_token=access_token,
            refresh_token=refresh_token,
            token_type=str(payload.get("token_type") or record.token_type),
            expires_in=expires_in,
            expires_at=format_timestamp(saved_at + timedelta(seconds=expires_in)),
            saved_at=format_timestamp(saved_at),
            scopes=scopes,
            id_token=payload.get("id_token")
            if isinstance(payload.get("id_token"), str)
            else record.id_token,
            earliest_refresh_at=earliest,
            reauth_required=False,
        )
        # The new access and replacement refresh tokens are persisted together
        # in one atomic replace while the inter-process lock is still held.
        self.save_credentials(updated)
        return updated
