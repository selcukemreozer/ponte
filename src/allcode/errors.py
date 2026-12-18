"""Errors shared by the gateway, providers, and CLI."""


class AllCodeError(Exception):
    """Base class for expected AllCode failures."""


class ConfigError(AllCodeError):
    """The local TOML configuration is missing, malformed, or invalid."""


class OAuthError(AllCodeError):
    """An OAuth step failed."""


class OAuthNotLoggedIn(OAuthError):
    """No usable OpenAI OAuth credential exists yet."""


class OAuthScopeError(OAuthError):
    """The credential does not grant ChatGPT plan usage."""


class OAuthRefreshError(OAuthError):
    """An access token could not be refreshed."""

    def __init__(self, message: str, *, code: str | None = None, reauth_required: bool = False):
        super().__init__(message)
        self.code = code
        self.reauth_required = reauth_required


class OAuthConfigError(OAuthError):
    """Configured OAuth endpoints disagree with OpenAI's published metadata."""


class CredentialStoreError(AllCodeError):
    """A protected local credential file is invalid or unsafe."""


class TranslationError(AllCodeError):
    """An Anthropic Messages request cannot be translated safely."""

    def __init__(self, message: str, *, param: str | None = None):
        super().__init__(message)
        self.param = param


class ProviderError(AllCodeError):
    """A provider returned an error that can be represented through Messages API."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        error_type: str = "api_error",
        code: str | None = None,
        param: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_type = error_type
        self.code = code
        self.param = param


class ProviderUnavailableError(ProviderError):
    """A provider is not configured or its credential is missing."""

    def __init__(self, message: str, *, code: str = "provider_unavailable"):
        super().__init__(message, status_code=503, error_type="api_error", code=code)
