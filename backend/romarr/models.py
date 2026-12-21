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
    # How games are stored: auto, torrentzip, raw, chd or rvz (see romarr.importing.formats).
    storage_format: Mapped[str] = mapped_column(
        String(20), default="auto", server_default=text("'auto'")
    )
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


class HashCache(Base):
    """Checksums of files outside the library (import folders), keyed by path, size and mtime,
    so rescans don't read everything again."""

    __tablename__ = "hash_cache"

    path: Mapped[str] = mapped_column(Text, primary_key=True)
    size: Mapped[int] = mapped_column(BigInteger)
    mtime_ns: Mapped[int] = mapped_column(BigInteger)
    hashes: Mapped[dict[str, Any]] = mapped_column(JSONB)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SeenFile(Base):
    """A file an import folder had that matched no game, kept so a DAT added later can find it
    without scanning the folder again. One row per checksum variant: a headered file has
    one for the whole file and one without the header; an archive member skipped by
    pre-matching has only the CRC32 + size from the listing. `path` is the file on disk (the
    archive, for members); rows are replaced whenever that file is scanned again."""

    __tablename__ = "seen_files"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    path: Mapped[str] = mapped_column(Text, index=True)
    source_size: Mapped[int | None] = mapped_column(BigInteger)
    source_mtime_ns: Mapped[int | None] = mapped_column(BigInteger)
    member: Mapped[str | None] = mapped_column(Text)  # inside an archive
    size: Mapped[int | None] = mapped_column(BigInteger)
    crc32: Mapped[str | None] = mapped_column(String(8), index=True)
    md5: Mapped[str | None] = mapped_column(String(32), index=True)
    sha1: Mapped[str | None] = mapped_column(String(40), index=True)
    job_id: Mapped[int | None] = mapped_column(BigInteger)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StoredSheet(Base):
    """The cue store: cue/gdi sheets of games whose other files aren't here (yet), from a
    Redump cue pack or an import. A sheet alone is no sign the user has the game, so it
    starts no partial game; it's used when the game's bins are placed. Keyed by checksum, so
    it outlives DAT updates. `data` is the file's bytes decoded as latin-1 (lossless)."""

    __tablename__ = "sheet_store"

    sha1: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    data: Mapped[str] = mapped_column(Text)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StoredFormat(StrEnum):
    RAW = "raw"
    TORRENTZIP = "torrentzip"
    CHD = "chd"
    RVZ = "rvz"


class StoredFile(Base):
    """A file in a library that holds (part of) a game. A game stored as TorrentZip or CHD has
    one; a raw multi-file game has one per file. Paths are relative to the library root.

    `contents` lists the files inside (one entry for raw), with their checksums, so ownership
    survives DAT updates that replace ROM rows."""

    __tablename__ = "stored_files"
    __table_args__ = (
        UniqueConstraint("library_id", "path"),
        Index("ix_stored_files_sha1", "sha1"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), index=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(Text)
    format: Mapped[str] = mapped_column(String(20))
    size: Mapped[int] = mapped_column(BigInteger)
    sha1: Mapped[str] = mapped_column(String(40))  # of the file as stored
    device: Mapped[int | None] = mapped_column(BigInteger)
    inode: Mapped[int | None] = mapped_column(BigInteger)
    contents: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Original .cue/.gdi text for CHDs, by file name, so bin/cue exports match Redump.
    sheets: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FileOp(Base):
    """Journal of file placements in progress, so an interrupted one is finished or rolled
    back on start."""

    __tablename__ = "file_ops"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    state: Mapped[str] = mapped_column(String(20), default="pending")  # pending, done, rolled_back
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ImportResult(StrEnum):
    IMPORTED = "imported"
    PARTIAL = "partial"  # some files of a multi-file game
    DUPLICATE = "duplicate"  # already owned
    SHEET = "sheet"  # a cue/gdi kept in the cue store until the game's bins arrive
    UNMATCHED = "unmatched"
    FAILED = "failed"


class ImportEvent(Base):
    """History: one row per file an import looked at."""

    __tablename__ = "import_events"
    __table_args__ = (Index("ix_import_events_source", "source_path", "source_size"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    job_id: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(30))  # upload, import_folder, unmatched
    # The file (or archive) as found, and its size/mtime so import folders skip it next time.
    source_path: Mapped[str] = mapped_column(Text)
    source_size: Mapped[int | None] = mapped_column(BigInteger)
    source_mtime_ns: Mapped[int | None] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(Text)  # file name, or archive member
    size: Mapped[int | None] = mapped_column(BigInteger)
    sha1: Mapped[str | None] = mapped_column(String(40))
    result: Mapped[str] = mapped_column(String(20))
    game_id: Mapped[int | None] = mapped_column(ForeignKey("games.id", ondelete="SET NULL"))
    message: Mapped[str | None] = mapped_column(Text)


class UnmatchedStatus(StrEnum):
    PENDING = "pending"
    IGNORED = "ignored"


class UnmatchedFile(Base):
    """A file whose checksum matched no game. Waits for the user, or a new DAT."""

    __tablename__ = "unmatched_files"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    path: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30))
    found_in: Mapped[str | None] = mapped_column(Text)  # original location, for display
    size: Mapped[int] = mapped_column(BigInteger)
    hashes: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default=UnmatchedStatus.PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Stat(Base):
    """Lifetime counters for the Stats page (files processed, bytes saved, ...)."""

    __tablename__ = "stats"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, default=0)


class CollectionKind(StrEnum):
    MANUAL = "manual"  # hand-picked games
    RULES = "rules"  # games matching rules (romsets, search, 1G1R…), worked out when used


class Collection(Base):
    """A selection of games from any romsets. Owns no files; nothing on disk changes."""

    __tablename__ = "collections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    kind: Mapped[str] = mapped_column(String(20))
    rules: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CollectionGame(Base):
    __tablename__ = "collection_games"

    collection_id: Mapped[int] = mapped_column(
        ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True
    )
    game_id: Mapped[int] = mapped_column(
        ForeignKey("games.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class Patch(Base):
    """An uploaded patch (hack, translation), kept in /config/patches so it can be applied
    again. Once applied, the result is a game in a custom romset."""

    __tablename__ = "patches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(Text)  # file name as uploaded
    format: Mapped[str] = mapped_column(String(10))  # ips, bps, ups, xdelta
    path: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger)
    sha1: Mapped[str] = mapped_column(String(40), index=True)
    # BPS/UPS record the checksums of the file they apply to and of the result.
    source_crc32: Mapped[str | None] = mapped_column(String(8))
    source_size: Mapped[int | None] = mapped_column(BigInteger)
    target_crc32: Mapped[str | None] = mapped_column(String(8))
    base_game_id: Mapped[int | None] = mapped_column(
        ForeignKey("games.id", ondelete="SET NULL"), index=True
    )
    result_game_id: Mapped[int | None] = mapped_column(
        ForeignKey("games.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SyncProfile(Base):
    """A device folder kept in sync with a romset or collection (see romarr.api.sync)."""

    __tablename__ = "sync_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    source: Mapped[dict[str, Any]] = mapped_column(JSONB)  # ExportSource
    options: Mapped[dict[str, Any]] = mapped_column(JSONB)  # ExportOptions
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
