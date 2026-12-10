"""Database Session and Engine Management."""
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.core.config import settings

_is_sqlite = "sqlite" in settings.DATABASE_URL

# Create async engine.
#
# SQLite runs use NullPool: a pooled aiosqlite connection is bound to the event
# loop that opened it, so as soon as a worker/event loop is recreated (tests,
# --reload, threadpool calls) the pool hands out a connection owned by a dead
# loop. Opening per session costs microseconds for a local file and removes that
# whole failure mode.
engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    future=True,
    poolclass=NullPool if _is_sqlite else None,
    # SQLite specific connection args for multithreaded/async safety
    connect_args={"check_same_thread": False} if _is_sqlite else {},
)

# Async session factory
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False
)


class Base(DeclarativeBase):
    """SQLAlchemy Declarative Base for all ReRun entities."""
    pass


async def get_db_session():
    """FastAPI dependency for yielding database sessions."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db():
    """Initializes all database tables asynchronously."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
