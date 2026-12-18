"""Sign in with ChatGPT OAuth 2.0 authorization-code flow with PKCE.

The flow follows OpenAI's local/self-serve agent-host documentation:
dynamic registration through ``dynamic_agent_client``, a loopback callback on
127.0.0.1, resilient state/nonce/PKCE checks, and a rotating refresh token.
"""

from __future__ import annotations

import base64
import hashlib
import html
import secrets
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Self
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import jwt

from ..config import AppConfig
from ..errors import OAuthConfigError, OAuthError, OAuthScopeError
from .host_id import load_or_create_host_id
from .token_store import (
    CHATGPT_SCOPE,
    CredentialRecord,
    CredentialStore,
    format_timestamp,
    utcnow,
)

DYNAMIC_CLIENT_ID = "dynamic_agent_client"


def generate_pkce() -> tuple[str, str]:
    """Return a fresh high-entropy verifier and its S256 challenge."""

    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


@dataclass(frozen=True)
class PendingAuthorization:
    state: str
    nonce: str
    code_verifier: str
    code_challenge: str
    redirect_uri: str
    client_id: str
    is_new_registration: bool


@dataclass(frozen=True)
class CallbackResult:
    code: str | None
    state: str | None
    client_id: str | None
    scope: str | None
    error: str | None
    error_description: str | None


def _value(params: dict[str, list[str]], key: str) -> str | None:
    values = params.get(key)
    return values[-1] if values else None


class LoopbackCallbackServer:
    """One-shot OAuth callback listener bound to 127.0.0.1 only."""

    def __init__(self, port: int = 0, *, host: str = "127.0.0.1"):
        if host != "127.0.0.1":
            raise ValueError("OAuth callback must bind to 127.0.0.1")
        self._captured: CallbackResult | None = None
        self._event = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "AllCodeCallback/1.0"

            def log_message(self, format: str, *args: Any) -> None:
                # Query strings contain one-time codes and must never be logged.
                return

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                if parsed.path != "/callback":
                    self.send_response(404)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(b"Not found")
                    return
                params = parse_qs(parsed.query, keep_blank_values=True)
                result = CallbackResult(
                    code=_value(params, "code"),
                    state=_value(params, "state"),
                    client_id=_value(params, "client_id"),
                    scope=_value(params, "scope"),
                    error=_value(params, "error"),
                    error_description=_value(params, "error_description"),
                )
                outer._captured = result
                failed = bool(result.error or not result.code)
                if failed:
                    title = "AllCode sign-in was not completed"
                    message = html.escape(
                        result.error_description or result.error or "No code returned."
                    )
                else:
                    title = "AllCode sign-in received"
                    message = "You can close this window and return to the terminal."
                body = (
                    "<!doctype html><html><head><meta charset='utf-8'>"
                    f"<title>{html.escape(title)}</title></head>"
                    "<body style='font-family:system-ui;max-width:42rem;margin:4rem auto'>"
                    f"<h1>{html.escape(title)}</h1><p>{message}</p></body></html>"
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                outer._event.set()

        self._server = ThreadingHTTPServer((host, port), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self.redirect_uri = f"http://127.0.0.1:{self.port}/callback"
        self._thread: threading.Thread | None = None

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def wait(self, timeout_seconds: float) -> CallbackResult:
        if not self._event.wait(timeout_seconds):
            raise OAuthError(
                f"OAuth callback {timeout_seconds:.0f} saniye içinde gelmedi. "
                "Tarayıcıda girişi tamamladıktan sonra `gw login openai` komutunu yeniden çalıştırın."
            )
        if self._captured is None:
            raise OAuthError("OAuth callback sonucu okunamadı.")
        return self._captured

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)


def build_authorization_url(
    config: AppConfig,
    *,
    host_id: str,
    pending: PendingAuthorization,
    registration: dict[str, Any] | None,
    id_token_hint: str | None = None,
    login_hint: str | None = None,
) -> str:
    """Build the browser authorization URL without logging any token hints."""

    params: dict[str, str] = {
        "client_id": pending.client_id,
        "ext_agent_host_id": host_id,
        "response_type": "code",
        "redirect_uri": pending.redirect_uri,
        "scope": " ".join(config.openai.oauth_scopes),
        "resource": config.openai.resource,
        "state": pending.state,
        "nonce": pending.nonce,
        "code_challenge_method": "S256",
        "code_challenge": pending.code_challenge,
    }
    if pending.is_new_registration:
        params["agent_name_hint"] = config.openai.client_name
    else:
        # Hints identify an already-registered account; never include the
        # registration-only agent_name_hint on returning sign-ins.
        if id_token_hint:
            params["id_token_hint"] = id_token_hint
        if login_hint:
            params["login_hint"] = login_hint
    return f"{config.openai.authorize_url}?{urlencode(params)}"


def _make_pending(
    redirect_uri: str,
    registration: dict[str, Any] | None,
    *,
    force_new_registration: bool = False,
) -> PendingAuthorization:
    verifier, challenge = generate_pkce()
    saved_client = registration.get("client_id") if registration else None
    is_new = force_new_registration or not isinstance(saved_client, str) or not saved_client
    return PendingAuthorization(
        state=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        code_verifier=verifier,
        code_challenge=challenge,
        redirect_uri=redirect_uri,
        client_id=DYNAMIC_CLIENT_ID if is_new else saved_client,
        is_new_registration=is_new,
    )


def _read_token_response(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise OAuthError("OpenAI token yanıtı geçerli JSON değil.") from exc
    if not isinstance(payload, dict):
        raise OAuthError("OpenAI token yanıtı beklenmeyen biçimde.")
    return payload


def _validate_id_token(
    id_token: str,
    *,
    config: AppConfig,
    client_id: str,
    nonce: str,
    jwk_client: jwt.PyJWKClient | None = None,
) -> dict[str, Any]:
    try:
        jwk_client = jwk_client or jwt.PyJWKClient(config.openai.jwks_url, timeout=15)
        signing_key = jwk_client.get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token,
            signing_key.key,
            algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "ES512"],
            audience=client_id,
            issuer=config.openai.issuer,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.InvalidTokenError as exc:
        raise OAuthError(f"OpenAI ID token doğrulanamadı: {exc}") from exc
    except Exception as exc:  # network/JWKS errors must not leak token material
        raise OAuthError(f"OpenAI ID token imzası doğrulanamadı: {exc.__class__.__name__}") from exc
    if not isinstance(claims, dict) or not secrets.compare_digest(
        str(claims.get("nonce", "")), nonce
    ):
        raise OAuthError("OpenAI ID token nonce değeri bu giriş denemesiyle eşleşmiyor.")
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise OAuthError("OpenAI ID token içinde doğrulanmış bir subject yok.")
    return claims


@dataclass(frozen=True)
class EndpointVerification:
    checked_url: str
    verified: bool
    mismatches: tuple[str, ...] = ()
    error: str | None = None


def verify_openai_endpoints(
    config: AppConfig,
    *,
    client: httpx.Client | None = None,
    timeout: float = 10.0,
) -> EndpointVerification:
    """Compare configured OAuth endpoints to OpenAI's live OIDC metadata."""

    owns_client = client is None
    client = client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        response = client.get(config.openai.discovery_url)
        response.raise_for_status()
        metadata = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        return EndpointVerification(
            checked_url=config.openai.discovery_url,
            verified=False,
            error=f"{exc.__class__.__name__}: {str(exc)[:200]}",
        )
    finally:
        if owns_client:
            client.close()
    if not isinstance(metadata, dict):
        return EndpointVerification(
            checked_url=config.openai.discovery_url,
            verified=False,
            error="OIDC discovery response is not an object",
        )
    expected = {
        "issuer": config.openai.issuer,
        "authorization_endpoint": config.openai.authorize_url,
        "token_endpoint": config.openai.token_url,
        "revocation_endpoint": config.openai.revocation_url,
        "jwks_uri": config.openai.jwks_url,
    }
    mismatches: list[str] = []
    for key, configured in expected.items():
        published = metadata.get(key)
        if published is None and key == "revocation_endpoint":
            continue
        if isinstance(published, str) and published.rstrip("/") != configured.rstrip("/"):
            mismatches.append(f"{key}: configured={configured} published={published}")
    return EndpointVerification(
        checked_url=config.openai.discovery_url,
        verified=not mismatches,
        mismatches=tuple(mismatches),
        error=None,
    )


def verify_openai_endpoints_or_raise(
    config: AppConfig, *, client: httpx.Client | None = None
) -> None:
    result = verify_openai_endpoints(config, client=client)
    if result.error:
        raise OAuthConfigError(
            "OpenAI OAuth uç noktaları doğrulanamadı. İnternet bağlantınızı ve "
            f"{config.openai.discovery_url} adresini kontrol edin ({result.error})."
        )
    if not result.verified:
        raise OAuthConfigError(
            "Yapılandırılmış OpenAI OAuth uç noktaları güncel resmi OIDC belgesiyle "
            f"eşleşmiyor: {'; '.join(result.mismatches)}"
        )


def _exchange_code(
    *,
    config: AppConfig,
    client: httpx.Client,
    client_id: str,
    code: str,
    code_verifier: str,
    redirect_uri: str,
) -> dict[str, Any]:
    response = client.post(
        config.openai.token_url,
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "code_verifier": code_verifier,
            "redirect_uri": redirect_uri,
            "resource": config.openai.resource,
        },
    )
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.status_code >= 400:
        error = payload.get("error") if isinstance(payload, dict) else None
        description = payload.get("error_description") if isinstance(payload, dict) else None
        code_name = error.get("code") if isinstance(error, dict) else error
        message = error.get("message") if isinstance(error, dict) else description
        raise OAuthError(
            f"OpenAI yetkilendirme kodu değiştirilemedi ({code_name or response.status_code}): "
            f"{message or 'token endpoint isteği reddetti'}"
        )
    return _read_token_response(response)


def run_login_flow(
    config: AppConfig,
    store: CredentialStore,
    *,
    browser_open: Callable[[str], bool] | None = None,
    callback_port: int | None = None,
    timeout: float = 300.0,
    client: httpx.Client | None = None,
    verify_endpoints: bool = True,
    force_new_registration: bool = False,
    now: datetime | None = None,
) -> CredentialRecord:
    """Run the interactive OAuth flow and return the saved credential record."""

    browser_open = browser_open or webbrowser.open
    client_owned = client is None
    client = client or httpx.Client(
        timeout=httpx.Timeout(30.0, connect=10.0), follow_redirects=False
    )
    callback: LoopbackCallbackServer | None = None
    try:
        if verify_endpoints:
            verify_openai_endpoints_or_raise(config, client=client)
        host_id = load_or_create_host_id(store.home)
        registration = store.load_registration()
        try:
            existing_record = store.load_credentials()
        except Exception as exc:
            from ..errors import OAuthNotLoggedIn

            if not isinstance(exc, OAuthNotLoggedIn):
                raise
            existing_record = None

        preferred_port = config.openai.callback_port if callback_port is None else callback_port
        try:
            callback = LoopbackCallbackServer(port=preferred_port)
        except OSError:
            # Ports on loopback may vary between attempts, but the exact URI
            # generated below is used unchanged in both authorize and token calls.
            callback = LoopbackCallbackServer(port=0)

        pending = _make_pending(
            callback.redirect_uri,
            registration,
            force_new_registration=force_new_registration,
        )
        url = build_authorization_url(
            config,
            host_id=host_id,
            pending=pending,
            registration=registration,
            id_token_hint=existing_record.id_token if existing_record else None,
            login_hint=existing_record.email if existing_record else None,
        )
        callback.start()
        opened = browser_open(url)
        if opened is False:
            # A headless environment cannot open a browser automatically; the
            # CLI still prints the URL so the user can continue manually.
            pass
        result = callback.wait(timeout)
    finally:
        if callback is not None:
            callback.close()
        if client_owned:
            client.close()

    if not result.state or not secrets.compare_digest(result.state, pending.state):
        raise OAuthError("OAuth callback state değeri bu giriş denemesiyle eşleşmiyor.")
    if result.error:
        raise OAuthError(f"OpenAI girişi reddedildi: {result.error_description or result.error}")
    if not result.code:
        raise OAuthError("OpenAI callback yetkilendirme kodu içermiyor.")

    if pending.is_new_registration:
        if not result.client_id or result.client_id == DYNAMIC_CLIENT_ID:
            raise OAuthError(
                "Dinamik kayıt callback'i issued client_id döndürmedi. Girişi yeniden başlatın."
            )
        client_id = result.client_id
        # Save the issued registration before exchanging the one-time code, so
        # a failed/expired exchange never causes a duplicate registration.
        stamp = format_timestamp(now or utcnow())
        store.save_registration(
            {
                "client_id": client_id,
                "ext_agent_host_id": host_id,
                "client_name": config.openai.client_name,
                "created_at": stamp,
                "updated_at": stamp,
            }
        )
    else:
        client_id = pending.client_id
        if result.client_id and not secrets.compare_digest(result.client_id, client_id):
            raise OAuthError(
                "Callback bilinen kayıttan farklı bir client_id döndürdü; oturum değiştirilmedi."
            )

    # From here on the exchange is intentionally made with a client created by
    # the caller; if the first client was closed we use a temporary one.
    requested_now = now or utcnow()
    exchange_client = client
    temp_client: httpx.Client | None = None
    if client_owned:
        temp_client = httpx.Client(
            timeout=httpx.Timeout(30.0, connect=10.0), follow_redirects=False
        )
        exchange_client = temp_client
    try:
        payload = _exchange_code(
            config=config,
            client=exchange_client,
            client_id=client_id,
            code=result.code,
            code_verifier=pending.code_verifier,
            redirect_uri=pending.redirect_uri,
        )
        access_token = payload.get("access_token")
        refresh_token = payload.get("refresh_token")
        id_token = payload.get("id_token")
        if not isinstance(access_token, str) or not access_token:
            raise OAuthError("OpenAI token yanıtında access_token yok.")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise OAuthError(
                "OpenAI token yanıtında refresh_token yok; offline_access kapsamı onaylanmamış olabilir."
            )
        if not isinstance(id_token, str) or not id_token:
            raise OAuthError("OpenAI token yanıtında ID token yok; hesap kimliği doğrulanamadı.")
        raw_scope = payload.get("scope")
        if isinstance(raw_scope, str):
            scopes = tuple(raw_scope.split())
        elif isinstance(payload.get("scopes"), list):
            scopes = tuple(str(item) for item in payload["scopes"])
        else:
            scopes = ()
        if not scopes:
            raise OAuthError("OpenAI token yanıtında verilen kapsam bilgisi yok.")
        claims = _validate_id_token(
            id_token,
            config=config,
            client_id=client_id,
            nonce=pending.nonce,
        )
        try:
            expires_in = int(payload.get("expires_in", 3600))
        except (TypeError, ValueError) as exc:
            raise OAuthError("OpenAI token yanıtındaki expires_in geçersiz.") from exc
        if expires_in <= 0:
            raise OAuthError("OpenAI token yanıtındaki expires_in pozitif değil.")
        earliest = payload.get("earliest_refresh_at")
        if earliest is not None and not isinstance(earliest, str):
            earliest = None
        record = CredentialRecord(
            client_id=client_id,
            ext_agent_host_id=host_id,
            access_token=access_token,
            refresh_token=refresh_token,
            id_token=id_token,
            token_type=str(payload.get("token_type") or "Bearer"),
            expires_in=expires_in,
            expires_at=format_timestamp(requested_now + timedelta(seconds=expires_in)),
            earliest_refresh_at=earliest,
            saved_at=format_timestamp(requested_now),
            scopes=scopes,
            subject=str(claims["sub"]),
            email=claims.get("email") if isinstance(claims.get("email"), str) else None,
            issuer=str(claims.get("iss")) if claims.get("iss") else config.openai.issuer,
        )
        store.save_credentials(record)
    finally:
        if temp_client is not None:
            temp_client.close()
    if CHATGPT_SCOPE not in record.scopes:
        raise OAuthScopeError(
            "OpenAI girişi yapıldı ancak `chatgpt.tokens.use.direct` kapsamı verilmedi. "
            "ChatGPT plan kullanımına izin vererek yeniden giriş yapın."
        )
    return record


def endpoint_is_loopback(host: str) -> bool:
    return host in {"127.0.0.1", "localhost", "::1"}
