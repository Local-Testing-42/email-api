"""Environment-backed settings for the demo API.

Loads .env (via python-dotenv) then reads os.environ. Kept intentionally small
- prod would use a real config/secret store per the plan.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _get(key: str, default: str = "") -> str:
    return (os.getenv(key, default) or "").strip()


@dataclass(frozen=True)
class Settings:
    azure_tenant_id: str
    azure_client_id: str
    azure_client_secret: str
    graph_username: str
    graph_password: str
    owui_base_url: str
    owui_api_key: str
    owui_model: str
    litellm_base_url: str
    litellm_api_key: str
    litellm_default_model: str
    litellm_embedding_model: str
    database_url: str
    web_origin: str
    dryrun_max_messages: int

    @property
    def graph_configured(self) -> bool:
        return all([
            self.azure_tenant_id, self.azure_client_id, self.azure_client_secret,
            self.graph_username, self.graph_password,
        ])

    @property
    def owui_configured(self) -> bool:
        return all([self.owui_base_url, self.owui_api_key, self.owui_model])

    @property
    def litellm_configured(self) -> bool:
        return all([self.litellm_base_url, self.litellm_api_key])


def get_settings() -> Settings:
    try:
        max_msgs = int(_get("DRYRUN_MAX_MESSAGES", "15") or "15")
    except ValueError:
        max_msgs = 15
    return Settings(
        azure_tenant_id=_get("AZURE_TENANT_ID"),
        azure_client_id=_get("AZURE_CLIENT_ID"),
        azure_client_secret=_get("AZURE_CLIENT_SECRET"),
        graph_username=_get("GRAPH_USERNAME"),
        graph_password=_get("GRAPH_PASSWORD"),
        owui_base_url=_get("OWUI_BASE_URL"),
        owui_api_key=_get("OWUI_API_KEY"),
        owui_model=_get("OWUI_MODEL"),
        litellm_base_url=_get("LITELLM_BASE_URL"),
        litellm_api_key=_get("LITELLM_API_KEY"),
        litellm_default_model=_get("LITELLM_DEFAULT_MODEL"),
        litellm_embedding_model=_get("LITELLM_EMBEDDING_MODEL", "text-embedding-3-small"),
        database_url=_get(
            "DATABASE_URL",
            "postgresql+psycopg://postgres:postgres@localhost:5432/ccais",
        ),
        web_origin=_get("WEB_ORIGIN", "http://localhost:5173"),
        dryrun_max_messages=max_msgs,
    )


settings = get_settings()
