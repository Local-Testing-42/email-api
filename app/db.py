"""Database engine + session helpers. Schema is managed by Alembic."""
from __future__ import annotations
from collections.abc import Iterator
from sqlalchemy import text
from sqlmodel import Session, create_engine
from app.settings import settings

_is_sqlite = settings.database_url.startswith("sqlite")
_connect_args = {"check_same_thread": False} if _is_sqlite else {}
_engine_kwargs: dict = {
    "echo": False,
    "connect_args": _connect_args,
}
if not _is_sqlite:
    _engine_kwargs["pool_pre_ping"] = True

engine = create_engine(settings.database_url, **_engine_kwargs)


def init_db() -> None:
    import app.models  # noqa: F401

    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
