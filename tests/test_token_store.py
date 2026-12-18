from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from allcode.auth.token_store import (
    CHATGPT_SCOPE,
    CredentialRecord,
    CredentialStore,
    format_timestamp,
    utcnow,
)
from allcode.config import parse_config
from allcode.errors import OAuthNotLoggedIn, OAuthRefreshError, OAuthScopeError


def make_record(
    store: CredentialStore, *, expires_in: int = 3600, scopes: tuple[str, ...] | None = None
) -> CredentialRecord:
    now = utcnow()
    record = CredentialRecord(
        client_id="oaiapp_test",
        ext_agent_host_id="urn:uuid:00000000-0000-4000-8000-000000000001",
        access_token="access-old",
        refresh_token="refresh-old",
        token_type="Bearer",
        expires_in=expires_in,
        expires_at=format_timestamp(now + timedelta(seconds=expires_in)),
        saved_at=format_timestamp(now),
        scopes=scopes or ("openid", CHATGPT_SCOPE),
        id_token="id-token-placeholder",
        subject="subject-1",
        email="person@example.test",
        issuer="https://auth.openai.com",
    )
    store.save_credentials(record)
    return record


def test_missing_credentials_are_rejected(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path)
    with pytest.raises(OAuthNotLoggedIn):
        store.refresh_if_needed(parse_config({}))


def test_valid_access_token_is_returned_without_network(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path)
    make_record(store)
    assert store.refresh_if_needed(parse_config({})) == "access-old"


def test_refresh_rotation_is_persisted(tmp_path: Path) -> None:
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://auth.openai.com/api/accounts/oauth/token"
        seen.append(dict(httpx.QueryParams(request.content.decode())))
        return httpx.Response(
            200,
            json={
                "access_token": "access-new",
                "refresh_token": "refresh-new",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": f"openid offline_access {CHATGPT_SCOPE}",
            },
        )

    store = CredentialStore(
        tmp_path, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler))
    )
    record = make_record(store, expires_in=10)
    token = store.refresh_if_needed(parse_config({}))
    assert token == "access-new"
    saved = store.load_credentials()
    assert saved.access_token == "access-new"
    assert saved.refresh_token == "refresh-new"
    assert seen[0]["grant_type"] == "refresh_token"
    assert seen[0]["client_id"] == "oaiapp_test"
    assert seen[0]["refresh_token"] == "refresh-old"
    assert seen[0]["resource"] == "https://api.openai.com/v1"
    assert "scope" not in seen[0]
    assert record.refresh_token != saved.refresh_token


def test_concurrent_refresh_only_uses_old_refresh_token_once(tmp_path: Path) -> None:
    calls: list[str] = []
    calls_lock = threading.Lock()
    started = threading.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        data = dict(httpx.QueryParams(request.content.decode()))
        with calls_lock:
            calls.append(data["refresh_token"])
            n = len(calls)
        if n == 1:
            started.set()
            time.sleep(0.15)
        return httpx.Response(
            200,
            json={
                "access_token": f"access-{n}",
                "refresh_token": f"refresh-{n}",
                "expires_in": 3600,
                "scope": f"openid offline_access {CHATGPT_SCOPE}",
            },
        )

    store = CredentialStore(
        tmp_path, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler))
    )
    make_record(store, expires_in=10)
    cfg = parse_config({})

    def worker() -> str:
        return store.refresh_if_needed(cfg)

    with ThreadPoolExecutor(max_workers=4) as pool:
        future = pool.submit(worker)
        assert started.wait(2)
        futures = [pool.submit(worker) for _ in range(3)]
        tokens = {future.result()} | {item.result() for item in futures}
    assert calls == ["refresh-old"]
    assert len(tokens) == 1
    assert store.load_credentials().refresh_token == "refresh-1"


def test_invalid_refresh_token_clears_tokens_and_keeps_client_registration(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant", "error_description": "expired"})

    store = CredentialStore(
        tmp_path, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler))
    )
    make_record(store, expires_in=1)
    with pytest.raises(OAuthRefreshError) as error:
        store.refresh_if_needed(parse_config({}))
    assert error.value.reauth_required is True
    saved = store.load_credentials()
    assert saved.reauth_required is True
    assert saved.access_token == ""
    assert saved.refresh_token == ""
    assert saved.client_id == "oaiapp_test"
    with pytest.raises(OAuthRefreshError):
        store.refresh_if_needed(parse_config({}))


def test_refresh_without_replacement_is_not_saved(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"access_token": "new", "expires_in": 3600})

    store = CredentialStore(
        tmp_path, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler))
    )
    make_record(store, expires_in=1)
    with pytest.raises(OAuthRefreshError, match="refresh_token"):
        store.refresh_if_needed(parse_config({}))
    assert store.load_credentials().refresh_token == "refresh-old"


def test_missing_plan_scope_is_not_used(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path)
    make_record(store, scopes=("openid", "offline_access"))
    with pytest.raises(OAuthScopeError, match="chatgpt.tokens.use.direct"):
        store.refresh_if_needed(parse_config({}))


def test_auth_failure_preserves_refresh_token_when_error_is_invalid_client(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": "invalid_client", "error_description": "bad client"}
        )

    store = CredentialStore(
        tmp_path, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler))
    )
    make_record(store, expires_in=1)
    with pytest.raises(OAuthRefreshError) as error:
        store.refresh_if_needed(parse_config({}))
    assert error.value.reauth_required is False
    assert store.load_credentials().refresh_token == "refresh-old"
