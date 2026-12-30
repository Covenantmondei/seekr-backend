import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Engine, MetaData, Uuid, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from core.config import get_settings

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_utc(dt: datetime) -> datetime:
    """SQLite may return naive datetimes even for timezone=True columns."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UUIDPrimaryKeyMixin:
    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )


class SoftDeleteMixin:
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
        index=True,
    )

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None


def register_sqlite_pragmas(db_engine: Engine) -> None:
    @event.listens_for(db_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def normalize_database_url(database_url: str) -> str:
    """Normalize Postgres URLs to use psycopg v3 driver when no driver is specified."""
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url[len("postgres://") :]
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url[len("postgresql://") :]
    return database_url


def create_db_engine(database_url: str, *, poolclass: Any = None) -> Engine:
    normalized_url = normalize_database_url(database_url)
    is_sqlite = normalized_url.startswith("sqlite")
    if is_sqlite:
        connect_args: dict[str, Any] = {"check_same_thread": False}
    else:
        # Supabase / PgBouncer transaction poolers (port 6543) do not support
        # server-side prepared statements in psycopg v3.
        connect_args = {"prepare_threshold": None}
        if (
            "sslmode=" not in normalized_url
            and "localhost" not in normalized_url
            and "127.0.0.1" not in normalized_url
        ):
            connect_args["sslmode"] = "require"

    kwargs: dict[str, Any] = {
        "connect_args": connect_args,
        "future": True,
        "pool_pre_ping": not is_sqlite,
    }
    if not is_sqlite and poolclass is None:
        kwargs["pool_recycle"] = 300
    if poolclass is not None:
        kwargs["poolclass"] = poolclass

    db_engine = create_engine(normalized_url, **kwargs)
    if is_sqlite:
        register_sqlite_pragmas(db_engine)
    return db_engine


settings = get_settings()
engine = create_db_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
