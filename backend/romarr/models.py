from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Setting(Base):
    """User-facing settings, one JSON document per key."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)


class Library(Base):
    """A folder (usually a Docker volume) that romsets are stored in."""

    __tablename__ = "libraries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    path: Mapped[str] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


FINISHED_STATUSES = (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED)


class Job(Base):
    """A background job. The worker claims queued jobs with FOR UPDATE SKIP LOCKED."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_claim", "status", "priority", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(
        String(20), default=JobStatus.QUEUED, server_default=text("'queued'")
    )
    # Higher runs first. User-started jobs use a higher priority than scheduled ones.
    priority: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    progress: Mapped[float | None] = mapped_column(Float)
    message: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class System(Base):
    """A console or platform, eg "Nintendo - Game Boy Advance". Groups related romsets."""

    __tablename__ = "systems"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(300), unique=True)


class RomsetKind(StrEnum):
    DAT = "dat"  # games come from an imported DAT
    CUSTOM = "custom"  # games are added by the user (hacks, translations, homebrew)


class Romset(Base):
    __tablename__ = "romsets"
    __table_args__ = (UniqueConstraint("library_id", "folder_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(20))
    # The DAT header name; an uploaded DAT with the same name updates this romset.
    dat_name: Mapped[str | None] = mapped_column(String(300), unique=True)
    source: Mapped[str] = mapped_column(String(50))  # No-Intro, Redump, TOSEC, Custom, Other
    system_id: Mapped[int] = mapped_column(ForeignKey("systems.id"))
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"))
    folder_name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    system: Mapped[System] = relationship(lazy="joined")
    library: Mapped["Library"] = relationship(lazy="joined")


class DatVersion(Base):
    """One imported DAT file. Kept as history; the newest is the romset's current DAT."""

    __tablename__ = "dat_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    romset_id: Mapped[int] = mapped_column(ForeignKey("romsets.id", ondelete="CASCADE"), index=True)
    version: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(Text)
    homepage: Mapped[str | None] = mapped_column(Text)
    stored_path: Mapped[str | None] = mapped_column(Text)  # compressed copy under /config/dats
    game_count: Mapped[int] = mapped_column(Integer)
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DatStatus(StrEnum):
    PRESENT = "present"
    REMOVED = "removed"  # no longer in the romset's current DAT; kept


class Game(Base):
    __tablename__ = "games"
    __table_args__ = (
        UniqueConstraint("romset_id", "name"),
        Index(
            "ix_games_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    romset_id: Mapped[int] = mapped_column(ForeignKey("romsets.id", ondelete="CASCADE"), index=True)
    system_id: Mapped[int] = mapped_column(ForeignKey("systems.id"))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    clone_of: Mapped[str | None] = mapped_column(Text)  # parent game's name, from the DAT
    category: Mapped[str | None] = mapped_column(String(100))
    is_bios: Mapped[bool] = mapped_column(Boolean, default=False)
    # Counts toward progress: not BIOS, and has at least one ROM with a checksum.
    countable: Mapped[bool] = mapped_column(Boolean, default=True)
    wanted: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    # All files present in the library. Maintained by imports and scans.
    owned: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    dat_status: Mapped[str] = mapped_column(
        String(20), default=DatStatus.PRESENT, server_default=text("'present'")
    )

    roms: Mapped[list["Rom"]] = relationship(
        order_by="Rom.id", cascade="all, delete-orphan", passive_deletes=True
    )


class RomStatus(StrEnum):
    GOOD = "good"
    BADDUMP = "baddump"  # known bad dump: matchable, but flagged
    NODUMP = "nodump"  # not dumped yet: no checksum, can never be owned


class Rom(Base):
    """A file a game consists of, as listed in the DAT."""

    __tablename__ = "roms"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    size: Mapped[int | None] = mapped_column(BigInteger)
    crc32: Mapped[str | None] = mapped_column(String(8), index=True)
    md5: Mapped[str | None] = mapped_column(String(32), index=True)
    sha1: Mapped[str | None] = mapped_column(String(40), index=True)
    sha256: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default=RomStatus.GOOD)
