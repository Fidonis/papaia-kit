"""In-process issuer double for the exchange client tests.

It models the token exchange rules of the core realm as documented in security
1.4 and 1.5 (architecture V-13; Keycloak spike on 26.7.0) for the parts the
exchange client depends on. Error codes for an inactive subject token are taken
from RFC 6749 and RFC 8693, not observed on Keycloak; the kit test issuer
(KIT-015) runs the same cases against the realm.

- the pairing is the assignment of the optional scope ``aud-<a>`` to a client;
  ``audience`` alone yields nothing (``Requested audience not available``);
- a request with two ``aud-*`` scopes is rejected (pair policies with
  ``reject-request``, ``Request not allowed``);
- a subject token with an invalid signature, an expired or a revoked one is
  ``invalid_token``;
- a client exchanges its own tokens; a foreign token only if it is in the
  token's ``aud`` (``Client is not within the token audience``);
- policy ``data-chain`` applies to every exchange of the chain holder: the
  subject token's ``azp`` is in ``upstream_origins`` and its ``aud`` is exactly
  the chain holder, so its own tokens and a third hop are refused;
- the issued token carries exactly one audience and keeps ``sub``, ``sid`` and
  ``auth_time``; no refresh token;
- client authentication by ``private_key_jwt`` or client secret.

Tokens are JWT-shaped but signed with a test HMAC that only the double checks;
the exchange client never verifies signatures (the resource server does,
``papaia_kit.authz``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from urllib.parse import unquote_plus

TOKEN_ENDPOINT = "http://issuer.test/realms/papaia/protocol/openid-connect/token"
ISSUER = "http://issuer.test/realms/papaia"
GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"
ACCESS = "urn:ietf:params:oauth:token-type:access_token"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
_ISSUER_KEY = b"issuer-double-signing-key-not-a-secret"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_jwt(claims: Mapping[str, object], key: bytes = _ISSUER_KEY, alg: str = "RS256") -> str:
    header = b64(json.dumps({"alg": alg, "typ": "JWT", "kid": "test"}).encode())
    body = b64(json.dumps(dict(claims)).encode())
    signing_input = f"{header}.{body}".encode("ascii")
    return f"{header}.{body}.{b64(hmac.new(key, signing_input, hashlib.sha256).digest())}"


def signed_by_issuer(token: str) -> bool:
    header, body, sig = token.split(".")
    expected = hmac.new(_ISSUER_KEY, f"{header}.{body}".encode("ascii"), hashlib.sha256)
    return hmac.compare_digest(expected.digest(), unb64(sig))


def read_jwt(token: str) -> dict[str, object]:
    header, body, _ = token.split(".")
    claims = json.loads(unb64(body))
    assert isinstance(claims, dict)
    return claims


class TestSigner:
    """Signer double for ``PrivateKeyJwt``: HMAC under a declared asymmetric alg.

    Only the issuer double can check it; it exists to test the assertion the
    client builds, not cryptography.
    """

    __test__ = False

    def __init__(self, key: bytes, alg: str = "ES256", kid: str = "k1") -> None:
        self.key = key
        self.alg = alg
        self.kid = kid

    def sign(self, signing_input: bytes) -> bytes:
        return hmac.new(self.key, signing_input, hashlib.sha256).digest()


@dataclass
class ClientSpec:
    key: bytes | None = None  # private_key_jwt verification key
    secret: str | None = None  # client secret (fallback)
    token_exchange: bool = True
    scopes: frozenset[str] = frozenset()
    chain_holder: bool = False
    upstream_origins: frozenset[str] = frozenset()


@dataclass
class Request:
    form: dict[str, str]
    headers: dict[str, str]


@dataclass
class IssuerDouble:
    clock: Callable[[], float]
    clients: dict[str, ClientSpec] = field(default_factory=dict)
    lifetime: int = 300
    expires_in: int | None = None  # override of the response field
    revoked: set[str] = field(default_factory=set)
    requests: list[Request] = field(default_factory=list)
    seen_jti: set[str] = field(default_factory=set)
    # Hooks to break the contract on purpose.
    mutate_claims: Callable[[dict[str, object]], None] | None = None
    mutate_body: Callable[[dict[str, object]], None] | None = None

    def session_token(
        self,
        sub: str,
        azp: str,
        aud: str | list[str],
        *,
        sid: str | None = "sid-1",
        auth_time: int = 1_700_000_000,
        lifetime: int = 240,
    ) -> str:
        now = int(self.clock())
        claims: dict[str, object] = {
            "iss": ISSUER,
            "sub": sub,
            "azp": azp,
            "aud": aud,
            "iat": now,
            "exp": now + lifetime,
            "auth_time": auth_time,
            "jti": str(uuid.uuid4()),
        }
        if sid is not None:
            claims["sid"] = sid
        return make_jwt(claims)

    # Transport protocol of papaia_kit.exchange
    def post_form(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        assert url == TOKEN_ENDPOINT
        assert timeout > 0
        self.requests.append(Request(dict(form), dict(headers)))
        status, body = self._answer(dict(form), dict(headers))
        return status, json.dumps(body).encode()

    def _error(self, error: str, description: str) -> tuple[int, dict[str, object]]:
        return 400, {"error": error, "error_description": description}

    def _client(self, form: dict[str, str], headers: dict[str, str]) -> str | None:
        auth = headers.get("Authorization", "")
        if auth.startswith("Basic "):
            client_id, _, secret = base64.b64decode(auth[6:]).decode().partition(":")
            client_id, secret = unquote_plus(client_id), unquote_plus(secret)
            spec = self.clients.get(client_id)
            if spec and spec.secret is not None and hmac.compare_digest(spec.secret, secret):
                return client_id
            return None
        if form.get("client_assertion_type") != ASSERTION_TYPE:
            return None
        assertion = form.get("client_assertion", "")
        head, body, sig = assertion.split(".")
        header = json.loads(unb64(head))
        claims = json.loads(unb64(body))
        client_id = claims.get("iss")
        spec = self.clients.get(client_id) if isinstance(client_id, str) else None
        if spec is None or spec.key is None or header.get("alg") not in ("RS256", "ES256"):
            return None
        expected = hmac.new(spec.key, f"{head}.{body}".encode(), hashlib.sha256).digest()
        now = self.clock()
        ok = (
            hmac.compare_digest(expected, unb64(sig))
            and claims.get("sub") == client_id
            and claims.get("aud") == TOKEN_ENDPOINT
            and form.get("client_id", client_id) == client_id
            and claims["iat"] <= now < claims["exp"]
            and claims["exp"] - claims["iat"] <= 60
            and claims["jti"] not in self.seen_jti
        )
        if not ok:
            return None
        self.seen_jti.add(claims["jti"])
        return str(client_id)

    def _answer(  # noqa: PLR0911, PLR0912 - one return per check, in the issuer's order
        self, form: dict[str, str], headers: dict[str, str]
    ) -> tuple[int, dict[str, object]]:
        client_id = self._client(form, headers)
        if client_id is None:
            return 401, {"error": "invalid_client", "error_description": "Invalid client"}
        spec = self.clients[client_id]
        if form.get("grant_type") != GRANT or not spec.token_exchange:
            return self._error("unauthorized_client", "Client not allowed to exchange")
        if form.get("subject_token_type") != ACCESS or form.get("requested_token_type") != ACCESS:
            return self._error("invalid_request", "Unsupported token type")
        subject = read_jwt(form["subject_token"])
        if (
            not signed_by_issuer(form["subject_token"])
            or subject["sub"] in self.revoked
            or subject["exp"] <= self.clock()  # type: ignore[operator]
        ):
            return self._error("invalid_token", "Invalid token")
        scopes = [s for s in form.get("scope", "").split() if s.startswith("aud-")]
        if len(scopes) > 1:
            return self._error("invalid_request", "Request not allowed")
        audience = form.get("audience", "")
        if not scopes or scopes[0] != f"aud-{audience}" or scopes[0] not in spec.scopes:
            return self._error("invalid_request", "Requested audience not available")
        aud = subject["aud"]
        if subject["azp"] != client_id:
            in_aud = aud == client_id or (isinstance(aud, list) and client_id in aud)
            if not in_aud:
                return self._error("access_denied", "Client is not within the token audience")
        if spec.chain_holder and (
            subject["azp"] not in spec.upstream_origins or aud not in (client_id, [client_id])
        ):
            return self._error("access_denied", "Request not allowed")
        now = int(self.clock())
        claims: dict[str, object] = {
            "iss": ISSUER,
            "sub": subject["sub"],
            "azp": client_id,
            "aud": audience,
            "iat": now,
            "exp": now + self.lifetime,
            "scope": scopes[0],
            "jti": str(uuid.uuid4()),
        }
        for kept in ("sid", "auth_time"):
            if kept in subject:
                claims[kept] = subject[kept]
        if self.mutate_claims:
            self.mutate_claims(claims)
        body: dict[str, object] = {
            "access_token": make_jwt(claims),
            "expires_in": self.lifetime if self.expires_in is None else self.expires_in,
            "token_type": "Bearer",
            "issued_token_type": ACCESS,
            "scope": scopes[0],
            "not-before-policy": 0,
        }
        if self.mutate_body:
            self.mutate_body(body)
        return 200, body
