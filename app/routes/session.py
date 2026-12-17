"""Mock login + whoami. Real build: Okta OIDC / PIV with groups claims."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session

from app.auth import VALID_ROLES, Principal, current_principal, issue_token
from app.db import get_session
from app.schemas import LoginRequest, LoginResponse, WhoAmI
from app.team_access import sync_memberships_from_groups

router = APIRouter(prefix="/api/session", tags=["session"])


@router.post("/login", response_model=LoginResponse)
def login(
    body: LoginRequest,
    session: Session = Depends(get_session),
) -> LoginResponse:
    email = (body.email or "").strip().lower()
    role = (body.role or "user").strip().lower()
    if not email:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "email is required")
    if role not in VALID_ROLES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"role must be one of {sorted(VALID_ROLES)}")
    name = (body.name or "").strip() or email.split("@", 1)[0]
    groups = [g.strip().lower() for g in (body.groups or []) if g and g.strip()]
    sync_memberships_from_groups(session, email, groups)
    return LoginResponse(
        token=issue_token(email, role, name, groups),
        email=email,
        role=role,
        name=name,
        groups=groups,
    )


@router.get("/whoami", response_model=WhoAmI)
def whoami(
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> WhoAmI:
    sync_memberships_from_groups(session, principal.email, list(principal.groups))
    return WhoAmI(
        email=principal.email,
        role=principal.role,
        name=principal.name,
        groups=list(principal.groups),
    )
