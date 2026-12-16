"""Database initialization and session management."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncGenerator, Optional

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from procureflash.config import get_settings, DatabaseConfig
from procureflash.memory.models import Base

_engine: Optional[AsyncEngine] = None
_session_factory: Optional[async_sessionmaker[AsyncSession]] = None


def get_engine(config: DatabaseConfig | None = None) -> AsyncEngine:
    """Get or create async engine."""
    global _engine
    if _engine is None:
        cfg = config or get_settings().database
        is_sqlite = cfg.url.startswith("sqlite")

        engine_kwargs = {
            "echo": is_sqlite and get_settings().debug,
            "connect_args": {"check_same_thread": False} if is_sqlite else {},
        }

        if is_sqlite:
            engine_kwargs["poolclass"] = NullPool
        else:
            engine_kwargs["pool_size"] = cfg.pool_size
            engine_kwargs["max_overflow"] = cfg.max_overflow

        _engine = create_async_engine(cfg.url, **engine_kwargs)

        # Enable WAL mode for SQLite
        if cfg.url.startswith("sqlite") and cfg.wal_mode:

            @event.listens_for(_engine.sync_engine, "connect")
            def set_sqlite_pragma(dbapi_connection, connection_record):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute("PRAGMA cache_size=-32768")  # 32MB cache
                cursor.close()

    return _engine


def get_session_factory(config: DatabaseConfig | None = None) -> async_sessionmaker[AsyncSession]:
    """Get or create session factory."""
    global _session_factory
    if _session_factory is None:
        engine = get_engine(config)
        _session_factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    return _session_factory


@asynccontextmanager
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Get async database session."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db(config: DatabaseConfig | None = None) -> None:
    """Initialize database tables."""
    engine = get_engine(config)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print("Database initialized")


async def close_db() -> None:
    """Close database connections."""
    global _engine, _session_factory
    if _engine:
        await _engine.dispose()
        _engine = None
        _session_factory = None


# ===========================================
# Repository Factory
# ===========================================

from procureflash.memory.models import (
    SessionRepository,
    RoundRepository,
    ActionRepository,
    ClauseMemoryRepository,
    CheckpointRepository,
)


class RepositoryFactory:
    """Factory for creating repositories with a session."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.sessions = SessionRepository(session)
        self.rounds = RoundRepository(session)
        self.actions = ActionRepository(session)
        self.clause_memory = ClauseMemoryRepository(session)
        self.checkpoints = CheckpointRepository(session)

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()