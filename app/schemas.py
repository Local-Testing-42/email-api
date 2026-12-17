"""Request/response models for the API."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class LoginRequest(BaseModel):
    email: str
    role: str = "user"
    name: str | None = None
    groups: list[str] = []


class LoginResponse(BaseModel):
    token: str
    email: str
    role: str
    name: str
    groups: list[str] = []


class WhoAmI(BaseModel):
    email: str
    role: str
    name: str
    groups: list[str] = []


class FlowCreate(BaseModel):
    name: str
    mailbox_email: str | None = None
    document: dict[str, Any] = {}


class FlowUpdate(BaseModel):
    name: str | None = None
    active: bool | None = None
    document: dict[str, Any] | None = None


class TeamShareRequest(BaseModel):
    flow_id: int


class AddMailboxRequest(BaseModel):
    email: str
    code: str | None = None


class ReplyTemplateCreate(BaseModel):
    name: str
    body: str = ""


class ReplyTemplateUpdate(BaseModel):
    name: str | None = None
    body: str | None = None


class ClassificationTemplateCreate(BaseModel):
    name: str
    categories: str = ""
    rules: str = ""


class ClassificationTemplateUpdate(BaseModel):
    name: str | None = None
    categories: str | None = None
    rules: str | None = None
