"""OIDC bearer-token verification (Req 12.1).

The identity provider is a placeholder in config, so the real verifier refuses to run
until ``OIDC_ISSUER`` and ``OIDC_AUDIENCE`` are set. Tests use ``FakeTokenVerifier``.
"""
from dataclasses import dataclass
from typing import Protocol

from app.config import (
    PLACEHOLDER_OIDC_AUDIENCE,
    PLACEHOLDER_OIDC_ISSUER,
    ConfigurationError,
    Settings,
)


IAP_ISSUER = "https://cloud.google.com/iap"
IAP_CERTS_URL = "https://www.gstatic.com/iap/verify/public_key"


class InvalidTokenError(Exception):
    """The token is missing, malformed, expired, or not issued for this service."""


@dataclass(frozen=True)
class TokenClaims:
    email: str


class TokenVerifier(Protocol):
    def verify(self, token: str) -> TokenClaims: ...


class FakeTokenVerifier:
    """Maps a literal token string to an email. Unknown tokens are invalid."""

    def __init__(self, tokens: dict[str, str] | None = None) -> None:
        self.tokens = dict(tokens or {})

    def verify(self, token: str) -> TokenClaims:
        try:
            return TokenClaims(email=self.tokens[token])
        except KeyError:
            raise InvalidTokenError("unknown token") from None


class GoogleOIDCTokenVerifier:
    """Verifies Google-signed OIDC ID tokens (IAP, Identity Platform) with google-auth.
    Needs the ``gcp`` extra. Checks signature, expiry, audience and issuer."""

    def __init__(self, issuer: str, audience: str) -> None:
        self.issuer = issuer
        self.audience = audience

    def verify(self, token: str) -> TokenClaims:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token

        # IAP assertions are ES256-signed with IAP's own keys, not Google's default certs.
        kwargs = {"certs_url": IAP_CERTS_URL} if self.issuer == IAP_ISSUER else {}
        try:
            claims = id_token.verify_token(
                token, google_requests.Request(), audience=self.audience, **kwargs
            )
        except ValueError as exc:
            raise InvalidTokenError(str(exc)) from exc
        if claims.get("iss") != self.issuer:
            raise InvalidTokenError("unexpected issuer")
        email = claims.get("email")
        if not email:
            raise InvalidTokenError("token has no email claim")
        return TokenClaims(email=str(email))


def build_token_verifier(settings: Settings) -> TokenVerifier:
    if PLACEHOLDER_OIDC_ISSUER in (settings.oidc_issuer, "") or PLACEHOLDER_OIDC_AUDIENCE in (
        settings.oidc_audience,
        "",
    ):
        raise ConfigurationError("Set OIDC_ISSUER and OIDC_AUDIENCE before enabling authentication.")
    return GoogleOIDCTokenVerifier(settings.oidc_issuer, settings.oidc_audience)
