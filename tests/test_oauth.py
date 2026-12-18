from __future__ import annotations

import base64
import contextlib
import json
import threading
import urllib.parse
import urllib.request
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from allcode.auth import oauth
from allcode.auth.host_id import load_or_create_host_id
from allcode.auth.token_store import CHATGPT_SCOPE, CredentialStore
from allcode.config import parse_config
from allcode.errors import OAuthError


class StaticJWKClient:
    def __init__(self, public_key, *args, **kwargs):
        self.public_key = public_key

    def get_signing_key_from_jwt(self, token):
        return SimpleNamespace(key=self.public_key)


def signed_id_token(private_key, *, aud, nonce, issuer="https://auth.test"):
    now = int(datetime.now(UTC).timestamp())
    return jwt.encode(
        {
            "iss": issuer,
            "aud": aud,
            "sub": "subject-1",
            "email": "person@example.test",
            "nonce": nonce,
            "iat": now,
            "exp": now + 600,
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "kid-1"},
    )


def test_pkce_challenge_matches_verifier() -> None:
    verifier, challenge = oauth.generate_pkce()
    import hashlib

    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    assert challenge == expected
    assert "=" not in challenge


def test_endpoint_verification_reports_mismatch() -> None:
    cfg = parse_config({})

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "issuer": cfg.openai.issuer,
                "authorization_endpoint": "https://auth.openai.com/new-authorize",
                "token_endpoint": cfg.openai.token_url,
                "revocation_endpoint": cfg.openai.revocation_url,
                "jwks_uri": cfg.openai.jwks_url,
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = oauth.verify_openai_endpoints(cfg, client=client)
    assert result.verified is False
    assert any("authorization_endpoint" in item for item in result.mismatches)


def test_full_login_flow_reuses_registration_and_host_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    monkeypatch.setattr(
        oauth.jwt, "PyJWKClient", lambda *args, **kwargs: StaticJWKClient(public_key)
    )

    base = parse_config({})
    cfg = replace(
        base,
        openai=replace(
            base.openai,
            authorize_url="https://auth.test/authorize",
            token_url="https://auth.test/token",
            revocation_url="https://auth.test/revoke",
            discovery_url="https://auth.test/.well-known/openid-configuration",
            jwks_url="https://auth.test/jwks",
            issuer="https://auth.test",
        ),
    )
    calls: list[dict[str, str]] = []
    auth_params: list[dict[str, str]] = []
    issued_nonce: dict[str, str] = {}
    issued_ids = iter(["oaiapp_first", "oaiapp_second"])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": cfg.openai.issuer,
                    "authorization_endpoint": cfg.openai.authorize_url,
                    "token_endpoint": cfg.openai.token_url,
                    "revocation_endpoint": cfg.openai.revocation_url,
                    "jwks_uri": cfg.openai.jwks_url,
                },
            )
        if request.method == "POST" and request.url.path == "/token":
            form = dict(httpx.QueryParams(request.content.decode()))
            calls.append(form)
            assert form["grant_type"] == "authorization_code"
            assert form["code"] == "code-1"
            assert form["redirect_uri"].startswith("http://127.0.0.1:")
            assert form["resource"] == "https://api.openai.com/v1"
            assert form["code_verifier"] != form["code"]
            return httpx.Response(
                200,
                json={
                    "access_token": f"access-{len(calls)}",
                    "refresh_token": f"refresh-{len(calls)}",
                    "id_token": signed_id_token(
                        private_key,
                        aud=form["client_id"],
                        nonce=issued_nonce["nonce"],
                    ),
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "scope": f"openid profile email offline_access resource.invoke {CHATGPT_SCOPE}",
                },
            )
        return httpx.Response(404, json={"error": "not mocked"})

    def open_browser(url: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        params = {key: values[-1] for key, values in urllib.parse.parse_qs(parsed.query).items()}
        auth_params.append(params)
        issued_nonce["nonce"] = params["nonce"]
        callback = urllib.parse.urlparse(params["redirect_uri"])
        client_id = params["client_id"]
        if client_id == "dynamic_agent_client":
            client_id = next(issued_ids)
        query = urllib.parse.urlencode(
            {"code": "code-1", "state": params["state"], "client_id": client_id}
        )

        def send_callback() -> None:
            with contextlib.suppress(Exception):
                urllib.request.urlopen(
                    f"{callback.scheme}://{callback.netloc}{callback.path}?{query}", timeout=4
                ).read()

        threading.Thread(target=send_callback, daemon=True).start()
        return True

    store = CredentialStore(tmp_path)
    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        first = oauth.run_login_flow(
            cfg, store, browser_open=open_browser, timeout=5, client=client, verify_endpoints=True
        )
        assert first.client_id == "oaiapp_first"
        assert auth_params[0]["client_id"] == "dynamic_agent_client"
        assert auth_params[0]["agent_name_hint"] == "AllCode"
        assert set(auth_params[0]["scope"].split()) >= {
            "offline_access",
            "resource.invoke",
            CHATGPT_SCOPE,
        }
        assert auth_params[0]["resource"] == "https://api.openai.com/v1"
        assert auth_params[0]["code_challenge_method"] == "S256"
        assert auth_params[0]["ext_agent_host_id"].startswith("urn:uuid:")
        host = auth_params[0]["ext_agent_host_id"]
        assert store.load_credentials().client_id == "oaiapp_first"
        assert store.load_credentials().chatgpt_plan_enabled

        second = oauth.run_login_flow(
            cfg, store, browser_open=open_browser, timeout=5, client=client, verify_endpoints=True
        )
        assert second.client_id == "oaiapp_first"
        assert auth_params[1]["client_id"] == "oaiapp_first"
        assert "agent_name_hint" not in auth_params[1]
        assert auth_params[1]["id_token_hint"]
        assert auth_params[1]["login_hint"] == "person@example.test"
        assert auth_params[1]["ext_agent_host_id"] == host
        assert load_or_create_host_id(tmp_path) == host
        # Returning OAuth reuses the issued client, so the extra issued ID was
        # never requested. That is the dynamic-registration behavior we want.
        assert list(issued_ids) == ["oaiapp_second"]
        assert store.credentials_path.stat().st_mode & 0o077 == 0
        assert "access-1" not in json.dumps(store.load_registration() or {})


def test_callback_state_mismatch_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(
        oauth.jwt, "PyJWKClient", lambda *args, **kwargs: StaticJWKClient(private_key.public_key())
    )
    cfg = parse_config({})
    store = CredentialStore(tmp_path)

    def open_browser(url: str) -> bool:
        params = {
            key: values[-1]
            for key, values in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()
        }
        callback = urllib.parse.urlparse(params["redirect_uri"])
        query = urllib.parse.urlencode(
            {"code": "bad-code", "state": "wrong", "client_id": "oaiapp_x"}
        )

        def send() -> None:
            with contextlib.suppress(Exception):
                urllib.request.urlopen(
                    f"http://{callback.netloc}{callback.path}?{query}", timeout=3
                ).read()

        threading.Thread(target=send, daemon=True).start()
        return True

    with (
        httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500))) as client,
        pytest.raises(OAuthError, match="state"),
    ):
        oauth.run_login_flow(
            cfg,
            store,
            browser_open=open_browser,
            timeout=4,
            client=client,
            verify_endpoints=False,
        )
    assert not store.credentials_path.exists()
    assert not store.registration_path.exists()
