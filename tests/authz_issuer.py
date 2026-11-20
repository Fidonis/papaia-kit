"""In-process test issuer for the check chain tests.

Keys are generated per test session and never written to disk, so no key
material lives in the repository. The issuer signs tokens shaped like the
access tokens of the realm (security 1.2): ``iss``, ``sub``, ``azp``, ``aud``,
``iat``, ``exp``, ``typ: Bearer``, ``sid`` for persons, ``roles``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass, field
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa

ISSUER = "https://login.example.test/realms/papaia"
NOW = 1_795_000_000


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


@dataclass
class TestIssuer:
    """Signs tokens with an RSA and an EC key and publishes both as a JWKS."""

    __test__ = False  # not a test class, despite the name

    issuer: str = ISSUER
    rsa_key: rsa.RSAPrivateKey = field(
        default_factory=lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)
    )
    ec_key: ec.EllipticCurvePrivateKey = field(
        default_factory=lambda: ec.generate_private_key(ec.SECP256R1())
    )
    rsa_kid: str = "rsa-1"
    ec_kid: str = "ec-1"

    def jwks(self) -> dict[str, Any]:
        rsa_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.rsa_key.public_key()))
        ec_jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self.ec_key.public_key()))
        rsa_jwk.update({"kid": self.rsa_kid, "use": "sig", "alg": "RS256"})
        ec_jwk.update({"kid": self.ec_kid, "use": "sig", "alg": "ES256"})
        return {"keys": [rsa_jwk, ec_jwk]}

    def claims(
        self,
        *,
        sub: str | None = "f3a1c2d4-anna",
        azp: str = "papaia-studio-gateway",
        aud: str | list[str] = "mcp-paperless",
        person: bool = True,
        iat: int = NOW,
        lifetime: int = 240,
        **extra: Any,
    ) -> dict[str, Any]:
        claims: dict[str, Any] = {
            "iss": self.issuer,
            "azp": azp,
            "aud": aud,
            "iat": iat,
            "exp": iat + lifetime,
            "typ": "Bearer",
            "roles": ["paperless-user"],
        }
        if sub is not None:
            claims["sub"] = sub
            if person:
                claims["person_id"] = sub
        if person:
            claims["sid"] = "session-1"
        claims.update(extra)
        return claims

    def token(self, claims: dict[str, Any], *, alg: str = "RS256", kid: str | None = None) -> str:
        if alg == "ES256":
            return jwt.encode(
                claims, self.ec_key, algorithm="ES256", headers={"kid": kid or self.ec_kid}
            )
        return jwt.encode(
            claims, self.rsa_key, algorithm="RS256", headers={"kid": kid or self.rsa_kid}
        )

    def issue(self, *, alg: str = "RS256", **claims: Any) -> str:
        return self.token(self.claims(**claims), alg=alg)


def unsigned_token(claims: dict[str, Any], header: dict[str, Any]) -> str:
    """A token with ``alg: none`` or any other header, built by hand."""
    head = _b64(json.dumps(header).encode())
    body = _b64(json.dumps(claims).encode())
    return f"{head}.{body}."


def hmac_token(claims: dict[str, Any], secret: bytes, kid: str) -> str:
    """HS256 token keyed with ``secret`` (algorithm confusion attempt)."""
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": kid}).encode())
    body = _b64(json.dumps(claims).encode())
    signature = hmac.new(secret, f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(signature)}"
