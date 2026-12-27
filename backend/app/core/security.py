import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from pydantic import BaseModel

from app.core.config import Settings


class AuthenticatedPrincipal(BaseModel):
    """Resolved caller identity and role for RBAC-protected administrative routes."""

    actor: str
    role: str
    auth_method: str


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(
    actor: str,
    role: str,
    secret_key: str,
    ttl_seconds: int = 3600,
) -> str:
    """Create a compact HMAC-SHA256 signed bearer token with actor and role claims."""
    payload = {
        "sub": actor.strip(),
        "role": role.strip().lower(),
        "exp": int(time.time()) + ttl_seconds,
    }
    encoded_payload = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signature = hmac.new(
        secret_key.encode("utf-8"),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{encoded_payload}.{_b64url_encode(signature)}"


def verify_access_token(token: str, secret_key: str) -> AuthenticatedPrincipal:
    """Verify an HMAC-SHA256 signed bearer token and return the authenticated principal."""
    parts = token.strip().split(".")
    if len(parts) != 2:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed bearer token.",
        )
    encoded_payload, encoded_sig = parts
    expected_sig = _b64url_encode(
        hmac.new(
            secret_key.encode("utf-8"),
            encoded_payload.encode("ascii"),
            hashlib.sha256,
        ).digest()
    )
    if not hmac.compare_digest(expected_sig, encoded_sig):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token signature.",
        )

    try:
        decoded: dict[str, Any] = json.loads(_b64url_decode(encoded_payload).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token payload.",
        ) from exc

    exp = decoded.get("exp")
    if not isinstance(exp, int) or exp < int(time.time()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token has expired.",
        )

    actor = str(decoded.get("sub") or "").strip()
    role = str(decoded.get("role") or "").strip().lower()
    if not actor or not role:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token missing required subject or role claims.",
        )

    return AuthenticatedPrincipal(actor=actor, role=role, auth_method="bearer")


def get_current_principal(request: Request) -> AuthenticatedPrincipal:
    """Resolve the caller principal from Bearer token or X-User-Role header."""
    settings: Settings = request.app.state.settings
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header:
        if not auth_header.lower().startswith("bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unsupported Authorization scheme; expected Bearer token.",
            )
        token = auth_header[7:].strip()
        return verify_access_token(token, settings.auth_secret_key)

    role_header = request.headers.get("X-User-Role", "").strip().lower()
    if role_header:
        if settings.app_env.strip().lower() == "production":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bearer token authentication is required in production.",
            )
        actor = request.headers.get("X-Actor", "").strip() or f"role:{role_header}"
        return AuthenticatedPrincipal(actor=actor, role=role_header, auth_method="header")

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required. Provide Authorization: Bearer <token> or X-User-Role.",
    )


def require_roles(*allowed_roles: str) -> Callable[..., AuthenticatedPrincipal]:
    """Build a FastAPI dependency enforcing allowed caller roles."""
    normalized_roles = frozenset(r.strip().lower() for r in allowed_roles if r.strip())

    def _dependency(
        principal: AuthenticatedPrincipal = Depends(get_current_principal),
    ) -> AuthenticatedPrincipal:
        if principal.role not in normalized_roles:
            allowed_display = ", ".join(sorted(normalized_roles))
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Role '{principal.role}' is not authorized for this action. "
                    f"Required role: one of [{allowed_display}]."
                ),
            )
        return principal

    return _dependency
