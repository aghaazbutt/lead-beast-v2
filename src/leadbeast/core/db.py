"""SQLAlchemy 2 session factory — one engine per process.

Dev Spec §4: `sqlalchemy[asyncio]` + `psycopg 3`.
Sessions use the app role (cannot UPDATE/DELETE evidence_event per §5 enforcement).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from leadbeast.core.config import get_settings

_engine = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def _ensure_engine() -> async_sessionmaker[AsyncSession]:
    global _engine, _sessionmaker
    if _sessionmaker is None:
        settings = get_settings()
        _engine = create_async_engine(
            str(settings.database_url),
            future=True,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
        )
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _sessionmaker


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Transactional async session. Commits on success, rolls back on exception."""
    sm = _ensure_engine()
    async with sm() as s:
        try:
            yield s
            await s.commit()
        except Exception:
            await s.rollback()
            raise
