from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine


@dataclass(frozen=True)
class Database:
    """
    Async SQLAlchemy database wrapper.

    Supports:
    - SQLite for dev (default in config)
    - PostgreSQL for prod (DATABASE_URL=postgresql+asyncpg://...)
    """

    engine: AsyncEngine
    sessionmaker: async_sessionmaker[AsyncSession]


def create_db(database_url: str) -> Database:
    engine = create_async_engine(
        database_url,
        pool_pre_ping=True,
        future=True,
    )
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    return Database(engine=engine, sessionmaker=sessionmaker)

