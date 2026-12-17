"""Mock PIV/SSO auth for the demo.

A real build authenticates the PIV card via Okta OIDC and reads the UPN/email +
role + groups claims from the token. For the demo we skip the identity provider:
the frontend "logs in" by choosing an email + role + groups, and we hand back an
opaque base64 token carrying those claims. RBAC is still enforced server-side.
"""
from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass, field

from fastapi import Depends, Header, HTTPException, status

VALID_ROLES = {"admin", "user"}


@dataclass(frozen=True)
class Principal:
    email: str
    role: str
    name: str
    groups: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def issue_token(email: str, role: str, name: str, groups: list[str] | None = None) -> str:
    payload = json.dumps({
        "email": email,
        "role": role,
        "name": name,
        "groups": [g.strip().lower() for g in (groups or []) if g and g.strip()],
    })
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")


def _decode_token(token: str) -> Principal:
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii"))
        data = json.loads(raw)
    except (binascii.Error, ValueError, json.JSONDecodeError) as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token") from e
    email = str(data.get("email") or "").strip().lower()
    role = str(data.get("role") or "").strip().lower()
    if not email or role not in VALID_ROLES:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Malformed token")
    raw_groups = data.get("groups") or []
    if not isinstance(raw_groups, list):
        raw_groups = []
    groups = tuple(str(g).strip().lower() for g in raw_groups if str(g).strip())
    return Principal(
        email=email,
        role=role,
        name=str(data.get("name") or email),
        groups=groups,
    )


def current_principal(authorization: str = Header(default="")) -> Principal:
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    return _decode_token(parts[1].strip())


def require_admin(principal: Principal = Depends(current_principal)) -> Principal:
    if not principal.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin role required")
    return principal
