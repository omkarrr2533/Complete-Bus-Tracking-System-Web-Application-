from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    declared_attr,
    mapped_column,
    relationship,
    sessionmaker,
)


def now():
    return datetime.now(UTC)


def utc(value):
    # SQLite drops the offset. All writes use UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


class Versioned:
    version: Mapped[int] = mapped_column(default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

    @declared_attr.directive
    def __mapper_args__(cls):
        return {"version_id_col": cls.version}


class Route(Versioned, Base):
    __tablename__ = "routes"
    id: Mapped[int] = mapped_column(primary_key=True)
    route_number: Mapped[int] = mapped_column(unique=True)
    name: Mapped[str] = mapped_column(String(100))
    color: Mapped[str] = mapped_column(String(7))
    first_bus: Mapped[str] = mapped_column(String(5))
    last_bus: Mapped[str] = mapped_column(String(5))
    frequency_minutes: Mapped[int]
    active: Mapped[bool]
    path: Mapped[list] = mapped_column(JSON)
    stops: Mapped[list["Stop"]] = relationship(
        order_by="Stop.position", cascade="all, delete-orphan"
    )


class Stop(Base):
    __tablename__ = "stops"
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"), index=True)
    position: Mapped[int]
    name: Mapped[str] = mapped_column(String(100))
    lat: Mapped[float]
    lng: Mapped[float]


class Bus(Versioned, Base):
    __tablename__ = "buses"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id"), index=True)
    route: Mapped[Route] = relationship()
    active: Mapped[bool]


class Alert(Versioned, Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    message: Mapped[str] = mapped_column(String(500))
    severity: Mapped[str] = mapped_column(String(8))
    route_id: Mapped[int | None] = mapped_column(ForeignKey("routes.id"), index=True)
    route: Mapped[Route | None] = relationship()
    active: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Account(Versioned, Base):
    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint("role IN ('ADMIN', 'DRIVER') AND (role = 'DRIVER' OR bus_id IS NULL)"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(6))
    enabled: Mapped[bool] = mapped_column(default=True)
    bus_id: Mapped[int | None] = mapped_column(ForeignKey("buses.id"), index=True)
    bus: Mapped[Bus | None] = relationship()


class LoginSession(Base):
    __tablename__ = "sessions"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    account: Mapped[Account] = relationship()
    account_version: Mapped[int]
    expires: Mapped[int] = mapped_column(index=True)
    browser: Mapped[bool]


def database(url: str):
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database:
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def sqlite_setup(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=5000")

    return sessionmaker(engine, expire_on_commit=False)


def db_session(request: Request) -> Iterator[Session]:
    with request.app.state.db() as session:
        yield session


DB = Annotated[Session, Depends(db_session)]


def require(db, model, key):
    entity = db.get(model, key) if 0 < key <= 2**31 - 1 else None
    if entity is None:
        raise HTTPException(404, f"{model.__name__} not found")
    return entity
