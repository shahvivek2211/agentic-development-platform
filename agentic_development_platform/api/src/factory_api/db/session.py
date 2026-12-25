"""Engine and session factory. SQLite locally; set FACTORY_DATABASE_URL to PostgreSQL on Azure."""

from __future__ import annotations

import os
from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from factory_api.db.models import Base


def make_session_factory(url: str) -> sessionmaker[Session]:
    kwargs: dict = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in url:
            from sqlalchemy.pool import StaticPool

            kwargs["poolclass"] = StaticPool
        else:
            folder = os.path.dirname(os.path.abspath(url.removeprefix("sqlite:///")))
            os.makedirs(folder, exist_ok=True)
    engine = create_engine(url, **kwargs)
    Base.metadata.create_all(engine)  # swap for Alembic migrations before the first production deploy
    return sessionmaker(engine, expire_on_commit=False)


def aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; treat them as UTC."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt
