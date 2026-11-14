"""OAuth 2.1 RS256 JWKS verifier and local/CI demo token issuer for the MCP Resource Server."""

from __future__ import annotations

import base64
import hashlib
import time
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from pregunta_dades.domain.errors import DomainError
from pregunta_dades.domain.models import RegionScope, Scope, SecurityPrincipal


class DevIssuerDisabledError(DomainError):
    """Raised when attempting to mint a demo token while the dev issuer is disabled."""

    def __init__(self) -> None:
        super().__init__(
            code="dev_issuer_disabled",
            message="Local OAuth 2.1 demo token issuer is disabled in this environment.",
        )


def generate_rsa_private_key_b64() -> str:
    """Generate a fresh 2048-bit RSA private key encoded as URL-safe single-line base64 PEM."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return base64.b64encode(pem).decode("ascii")


def _load_or_create_rsa_key(private_key_b64: str) -> rsa.RSAPrivateKey:
    if private_key_b64.strip():
        pem_bytes = base64.b64decode(private_key_b64.strip().encode("ascii"))
        loaded = serialization.load_pem_private_key(pem_bytes, password=None)
        if not isinstance(loaded, rsa.RSAPrivateKey):
            raise TypeError("PD_OAUTH_DEV_RSA_PRIVATE_KEY_B64 must encode an RSA private key.")
        return loaded
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _compute_kid(public_jwk: dict[str, Any]) -> str:
    thumb_material = f"{public_jwk.get('kty')}:{public_jwk.get('n')}:{public_jwk.get('e')}"
    digest = hashlib.sha256(thumb_material.encode("utf-8")).hexdigest()[:12]
    return f"pd-rs256-{digest}"


class OAuthJwtService:
    """RS256 JWT verifier with RFC 7517 JWKS support (embedded keypair + optional remote JWKS URL)."""

    def __init__(
        self,
        *,
        issuer_url: str,
        resource_audience: str,
        jwks_url: str = "",
        dev_issuer_enabled: bool = True,
        dev_private_key_b64: str = "",
        http_client: httpx.AsyncClient | None = None,
        jwks_cache_ttl_seconds: int = 300,
        clock_skew_seconds: int = 10,
    ) -> None:
        self._issuer_url = issuer_url.rstrip("/")
        self._resource_audience = resource_audience.rstrip("/")
        self._jwks_url = jwks_url.strip()
        self._dev_issuer_enabled = dev_issuer_enabled
        self._http_client = http_client
        self._jwks_cache_ttl = jwks_cache_ttl_seconds
        self._clock_skew = clock_skew_seconds

        self._private_key = _load_or_create_rsa_key(dev_private_key_b64)
        self._public_key = self._private_key.public_key()
        raw_jwk: dict[str, Any] = RSAAlgorithm.to_jwk(self._public_key, as_dict=True)
        self._kid = _compute_kid(raw_jwk)
        self._embedded_jwk: dict[str, Any] = {
            "kty": raw_jwk["kty"],
            "use": "sig",
            "alg": "RS256",
            "kid": self._kid,
            "n": raw_jwk["n"],
            "e": raw_jwk["e"],
        }
        self._remote_jwks_cache: tuple[float, dict[str, rsa.RSAPublicKey]] | None = None

    @property
    def issuer_url(self) -> str:
        return self._issuer_url

    @property
    def resource_audience(self) -> str:
        return self._resource_audience

    @property
    def dev_issuer_enabled(self) -> bool:
        return self._dev_issuer_enabled

    @property
    def kid(self) -> str:
        return self._kid

    def jwks_document(self) -> dict[str, Any]:
        """Return the RFC 7517 JSON Web Key Set for the embedded RS256 public key."""
        return {"keys": [dict(self._embedded_jwk)]}

    def mint_token(
        self,
        principal: SecurityPrincipal,
        *,
        ttl_seconds: int = 3600,
        audience: str | None = None,
        issuer: str | None = None,
    ) -> str:
        """Sign an RFC 9068 RS256 OAuth 2.1 access token when dev/demo issuance is enabled."""
        if not self._dev_issuer_enabled:
            raise DevIssuerDisabledError
        now = int(time.time())
        sorted_scopes = sorted(s.value for s in principal.scopes)
        sorted_regions = sorted(r.value for r in principal.allowed_regions)
        payload: dict[str, Any] = {
            "iss": (issuer or self._issuer_url).rstrip("/"),
            "aud": (audience or self._resource_audience).rstrip("/"),
            "sub": principal.subject,
            "client_id": principal.subject,
            "name": principal.display_name,
            "tenant_id": principal.tenant_id,
            "scope": " ".join(sorted_scopes),
            "scopes": sorted_scopes,
            "allowed_regions": sorted_regions,
            "iat": now,
            "exp": now + ttl_seconds,
        }
        headers = {"kid": self._kid, "typ": "at+jwt"}
        return jwt.encode(payload, self._private_key, algorithm="RS256", headers=headers)

    async def _fetch_remote_keys(self) -> dict[str, rsa.RSAPublicKey]:
        now = time.monotonic()
        if self._remote_jwks_cache is not None:
            expires_at, cached_map = self._remote_jwks_cache
            if now < expires_at:
                return cached_map

        if self._http_client is not None:
            resp = await self._http_client.get(self._jwks_url)
        else:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(self._jwks_url)
        resp.raise_for_status()
        doc: dict[str, Any] = resp.json()
        key_map: dict[str, rsa.RSAPublicKey] = {}
        for item in doc.get("keys") or []:
            if isinstance(item, dict) and item.get("kty") == "RSA" and item.get("kid"):
                pub = RSAAlgorithm.from_jwk(item)
                if isinstance(pub, rsa.RSAPublicKey):
                    key_map[str(item["kid"])] = pub

        self._remote_jwks_cache = (now + self._jwks_cache_ttl, key_map)
        return key_map

    async def _resolve_public_key(self, kid: str | None) -> rsa.RSAPublicKey | None:
        if self._jwks_url:
            try:
                remote_keys = await self._fetch_remote_keys()
            except httpx.HTTPError:
                return None
            if kid and kid in remote_keys:
                return remote_keys[kid]
            if not kid and len(remote_keys) == 1:
                return next(iter(remote_keys.values()))
        if self._dev_issuer_enabled and (kid is None or kid == self._kid):
            return self._public_key
        return None

    async def verify_access_token(self, token: str) -> SecurityPrincipal | None:
        """Verify RS256 signature, issuer, audience, and expiry; map claims to SecurityPrincipal."""
        raw = token.strip()
        if not raw:
            return None
        try:
            header = jwt.get_unverified_header(raw)
        except jwt.PyJWTError:
            return None

        if header.get("alg") != "RS256":
            return None
        kid_raw = header.get("kid")
        kid = str(kid_raw) if kid_raw is not None else None

        pub_key = await self._resolve_public_key(kid)
        if pub_key is None:
            return None

        try:
            claims: dict[str, Any] = jwt.decode(
                raw,
                pub_key,
                algorithms=["RS256"],
                audience=self._resource_audience,
                issuer=self._issuer_url,
                leeway=self._clock_skew,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError:
            return None

        raw_scopes: set[str] = set()
        scope_str = claims.get("scope")
        if isinstance(scope_str, str):
            raw_scopes.update(s for s in scope_str.split() if s)
        scopes_list = claims.get("scopes")
        if isinstance(scopes_list, list):
            raw_scopes.update(str(s) for s in scopes_list if s)

        valid_scope_values = {s.value for s in Scope}
        parsed_scopes = frozenset(Scope(s) for s in raw_scopes if s in valid_scope_values)

        valid_region_values = {r.value for r in RegionScope}
        raw_regions = claims.get("allowed_regions")
        parsed_regions: frozenset[RegionScope] = frozenset()
        if isinstance(raw_regions, list):
            parsed_regions = frozenset(
                RegionScope(str(r)) for r in raw_regions if str(r) in valid_region_values
            )
        elif isinstance(raw_regions, str) and raw_regions in valid_region_values:
            parsed_regions = frozenset({RegionScope(raw_regions)})

        subject = str(claims["sub"])
        display_name = str(claims.get("name") or subject)
        tenant_id = str(claims.get("tenant_id") or "default")
        return SecurityPrincipal(
            subject=subject,
            display_name=display_name,
            tenant_id=tenant_id,
            scopes=parsed_scopes,
            allowed_regions=parsed_regions,
        )
