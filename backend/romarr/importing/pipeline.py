"""The import pipeline: hash files, match them to games, store them in the library.

Used for browser uploads, import folders and the Unmatched queue. Steps:

1. Expand the inputs: folders are walked, archives (zip/7z/rar) and CHDs are extracted to a
   work folder under /config/tmp.
2. Hash every file (CRC32/MD5/SHA-1/SHA-256, with and without header) and match by checksum.
3. Per matched game: if all its files are now present it is built in the romset's format
   (TorrentZip, CHD or raw) and placed safely (see romarr.files.ops); if only some are, they
   are stored raw in `<romset>/<Game>/` until the rest arrive. Identical files already in the
   library are hardlinked instead of written again.
4. Files that match nothing go to the Unmatched queue. Every file gets a history row.
5. A source file or archive is only deleted/moved (per the import folder's setting) when
   everything in it was imported or is already owned.
"""

import asyncio
import functools
import hashlib
import io
import logging
import os
import shutil
import uuid
import zlib
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from romarr.config import get_config
from romarr.files import archives, chd, rvz
from romarr.files.hashing import Hashes, hash_file, hash_stream, sha1_file
from romarr.files.ops import copy_file, new_temp_path, place, recycle, remove_stored
from romarr.files.torrentzip import TooLargeForZip, ZipMember, write_torrentzip
from romarr.importing import cues, sheets
from romarr.importing.formats import is_sheet, resolve_format
from romarr.importing.matching import (
    common_suffix,
    content_entry,
    entry_matches_rom,
    find_roms,
    hashes_match_rom,
    missing_roms,
    refresh_owned,
    required_roms,
)
from romarr.importing.verify import verify_zip
from romarr.jobs.registry import waiting
from romarr.models import (
    Game,
    HashCache,
    ImportEvent,
    ImportResult,
    Library,
    Rom,
    Romset,
    SeenFile,
    StoredFile,
    StoredFormat,
    UnmatchedFile,
)
from romarr.naming import rom_basename, rom_path, sanitize_filename, unique_name
from romarr.stats import bump

log = logging.getLogger(__name__)

MAX_ARCHIVE_DEPTH = 2
BATCH_FILES = 500
BATCH_BYTES = 8 * 1024**3
# Always extracted when pre-matching: headered ROMs (the DAT may list the headerless CRC),
# and nested archives/CHDs (their own CRC means nothing).
ALWAYS_EXTRACT = (
    ".nes",
    ".fds",
    ".a78",
    ".lnx",
    ".smc",
    ".sfc",
    ".swc",
    ".fig",
    ".zip",
    ".7z",
    ".rar",
    ".chd",
    *rvz.SUFFIXES,
    # Cue/gdi sheets are tiny, and a cue naming the bins of a renamed game only matches
    # once those names are fixed (see romarr.importing.cues).
    ".cue",
    ".gdi",
)
FREE_SPACE_MARGIN = 100 * 1024 * 1024
HIDDEN_PREFIXES = (".", "@eaDir", "#recycle")

# One import at a time per process, so two jobs never place the same game concurrently.
_IMPORT_LOCK = asyncio.Lock()


@asynccontextmanager
async def import_lock() -> AsyncIterator[None]:
    """Holds _IMPORT_LOCK. A job waiting for it doesn't take up a worker slot meanwhile, so
    a long import doesn't stop scheduled jobs from running."""
    with waiting():
        await _IMPORT_LOCK.acquire()
    try:
        yield
    finally:
        _IMPORT_LOCK.release()


Progress = Callable[[float | None, str | None], Awaitable[None]]


class After(StrEnum):
    """What happens to a source file once everything in it was imported."""

    LEAVE = "leave"
    MOVE = "move"
    DELETE = "delete"
    RECYCLE = "recycle"  # library scan: leftovers go to the library's recycle bin


def work_root() -> Path:
    return get_config().config_dir / "tmp"


def unmatched_dir() -> Path:
    return get_config().config_dir / "unmatched"


@dataclass(eq=False)
class Source:
    """A file as found: a ROM, an archive or a CHD."""

    path: Path
    size: int | None = None
    mtime_ns: int | None = None
    candidates: list["Candidate"] = field(default_factory=list)
    error: str | None = None
    # Archive members skipped by pre-matching (their CRC32 + size matches no ROM).
    skipped: list[str] = field(default_factory=list)
    # The same, with what the listing says: (member path inside the source, size, CRC32).
    skipped_members: list[tuple[str, int | None, str | None]] = field(default_factory=list)


@dataclass(eq=False)
class Candidate:
    """A single file to match: the source itself, or a file extracted from it."""

    source: Source
    path: Path
    name: str
    extracted: bool = False
    from_chd: bool = False
    from_rvz: bool = False  # the .iso of an RVZ/GCZ/WIA
    container: Path | None = None  # the CHD/RVZ it came out of (may be inside an archive)
    hashes: Hashes | None = None
    queued: bool = False  # went to the Unmatched queue
    matches: list[Rom] = field(default_factory=list)
    result: ImportResult | None = None
    game_id: int | None = None
    message: str | None = None

    def set(self, result: ImportResult, game_id: int | None, message: str | None = None) -> None:
        # Imported beats partial beats duplicate: a file that matched several games reports
        # the most useful outcome.
        order = [
            ImportResult.IMPORTED,
            ImportResult.PARTIAL,
            ImportResult.SHEET,
            ImportResult.DUPLICATE,
        ]
        if (
            self.result in order
            and result in order
            and order.index(self.result) <= order.index(result)
        ):
            return
        self.result, self.game_id, self.message = result, game_id, message


@dataclass
class ImportSummary:
    imported: int = 0
    partial: int = 0
    duplicate: int = 0
    sheet: int = 0
    unmatched: int = 0
    failed: int = 0
    games: list[int] = field(default_factory=list)
    files: int = 0  # files looked at, including archive members
    sources: int = 0  # files as found (an archive counts once)
    bytes_read: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "imported": self.imported,
            "partial": self.partial,
            "duplicates": self.duplicate,
            "sheets": self.sheet,
            "unmatched": self.unmatched,
            "failed": self.failed,
            "games": len(self.games),
            "files": self.files,
            "sources": self.sources,
            "bytes_read": self.bytes_read,
        }

    def message(self) -> str:
        parts = [
            f"{len(self.games)} games imported",
            f"{self.duplicate} already owned" if self.duplicate else "",
            f"{self.sheet} cue sheets kept for later" if self.sheet else "",
            f"{self.unmatched} unmatched" if self.unmatched else "",
            f"{self.failed} failed" if self.failed else "",
        ]
        return ", ".join(p for p in parts if p)


def _is_hidden(name: str) -> bool:
    return name.startswith(HIDDEN_PREFIXES)


def walk_files(path: Path, skip: set[Path] | None = None) -> list[Path]:
    """Files under a path, without hidden files/folders or symlinks, sorted."""
    skip = {p.resolve() for p in (skip or set())}
    if path.is_file():
        return [path]
    out = []
    for dirpath, dirs, files in os.walk(path, followlinks=False):
        here = Path(dirpath)
        dirs[:] = sorted(d for d in dirs if not _is_hidden(d) and (here / d).resolve() not in skip)
        for name in sorted(files):
            p = here / name
            if not _is_hidden(name) and not p.is_symlink():
                out.append(p)
    return out


MIN_PARTIAL_START = 64  # bytes
MAX_FILLER_CHECK = 1024 * 1024  # bytes


@functools.lru_cache(maxsize=256)
def _filler_sha1s(size: int) -> frozenset[str]:
    """SHA-1s of a blank file of this size: all 00 or all FF bytes."""
    return frozenset(hashlib.sha1(bytes([b]) * size).hexdigest() for b in (0x00, 0xFF))


@functools.lru_cache(maxsize=256)
def _filler_crcs(size: int) -> frozenset[str]:
    return frozenset(f"{zlib.crc32(bytes([b]) * size):08x}" for b in (0x00, 0xFF))


def is_filler_crc(size: int | None, crc32: str | None) -> bool:
    """is_filler for an archive member, judged by the CRC32 + size from its listing."""
    if size is None or crc32 is None:
        return False
    return size < MIN_PARTIAL_START or (size <= MAX_FILLER_CHECK and crc32 in _filler_crcs(size))


def is_filler(size: int, sha1: str | None) -> bool:
    """A placeholder (under 64 bytes) or blank filler (only 00 or FF bytes, up to 1 MiB)."""
    if size < MIN_PARTIAL_START:
        return True
    return size <= MAX_FILLER_CHECK and sha1 in _filler_sha1s(size)


def _is_filler(c: "Candidate") -> bool:
    return c.hashes is not None and is_filler(c.hashes.size, c.hashes.full.sha1)


def _not_enough_to_start(game: Game, new: dict[int, "Candidate"]) -> bool:
    """Whether these files are no sign the user has this game, so they shouldn't start a
    partial game: placeholders (`.keep`, empty files) and blank filler (all 00 or FF bytes)
    that happen to match a small file of some multi-file game. Cue/gdi sheets always count."""
    names = {r.id: r.name for r in game.roms}
    if any(is_sheet(names[rom_id]) for rom_id in new):
        return False
    return all(_is_filler(c) for c in new.values())


_zip_member_name = rom_path
_flat_name = rom_basename


class Importer:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        source_kind: str,
        after: After = After.LEAVE,
        move_to: Path | None = None,
        job_id: int | None = None,
        progress: Progress | None = None,
        use_cache: bool = True,
        root: Path | None = None,
        prematch: bool = False,
        queue_unmatched: str = "all",
        adopt: bool = False,
        recycle_root: Path | None = None,
        replace: set[int] | None = None,
        history: bool = True,
        remember_unmatched: bool = False,
        unmatched_after: After = After.LEAVE,
        unmatched_to: Path | None = None,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.source_kind = source_kind
        self.after = after
        self.move_to = move_to
        self.job_id = job_id
        self._progress = progress
        self.use_cache = use_cache
        self.root = root  # the import folder: emptied subfolders are removed up to here
        # Skip archive members whose CRC32 + size (from the listing) match no ROM.
        self.prematch = prematch
        # Which unmatched files go to the queue: all, loose (not from archives) or none.
        self.queue_unmatched = queue_unmatched
        # Library scan: sources are in the library, so link them into place instead of copying.
        self.adopt = adopt
        self.recycle_root = recycle_root  # library root, for After.RECYCLE
        # Games to store again from the given files (renames, format changes): their current
        # files are retired once the new ones are in place.
        self.replace = replace or set()
        self.history = history  # record import history and stats
        # Import folders: keep the checksums of files that match nothing (and aren't queued), so
        # a DAT added later finds them without a rescan (see romarr.jobs.importing).
        self.remember_unmatched = remember_unmatched
        # Import folders: what happens to a file in which nothing matched a game (files that
        # failed or couldn't be read always stay).
        self.unmatched_after = unmatched_after
        self.unmatched_to = unmatched_to
        self.placed: set[Path] = set()
        # Per batch: the candidates that matched each game, and every candidate by path.
        self._claims: dict[int, set[Candidate]] = defaultdict(set)
        self._by_path: dict[Path, Candidate] = {}
        self._batch = (0, 1)
        self.work = work_root() / f"import-{uuid.uuid4().hex}"
        self.summary = ImportSummary()

    async def progress(self, fraction: float | None, message: str | None) -> None:
        if self._progress:
            if fraction is not None:
                i, n = self._batch
                fraction = (i + fraction) / n
            await self._progress(fraction, message)

    async def run(self, files: list[Path]) -> ImportSummary:
        """Import in batches, so a big scan never extracts everything at once. A multi-file
        game split over two batches is stored partly, then completed: same result."""
        batches = _batches(files)
        if _IMPORT_LOCK.locked():
            await self.progress(None, "Waiting for another import to finish")
        async with import_lock():
            for i, batch in enumerate(batches):
                self._batch = (i, len(batches))
                try:
                    await self._run(batch)
                finally:
                    await asyncio.to_thread(shutil.rmtree, self.work, True)
        if not self.history:
            return self.summary
        async with self.sessionmaker() as session:
            await bump(
                session,
                files_processed=self.summary.files,
                bytes_read=self.summary.bytes_read,
                games_imported=len(self.summary.games),
                duplicates_found=self.summary.duplicate,
                files_adopted=self.summary.imported + self.summary.partial if self.adopt else 0,
            )
            await session.commit()
        return self.summary

    async def _run(self, files: list[Path]) -> ImportSummary:
        """One file at a time: read, hash, match, place, record, then the next. A game that
        still misses files waits while files from its folder are still to come (cue + bins),
        then is placed, partly if need be."""
        sources = [Source(path=p) for p in files]
        self.summary.sources += len(sources)
        games: dict[int, list[tuple[Rom, Candidate]]] = {}  # matched, not placed yet
        folders: dict[int, set[Path]] = defaultdict(set)  # where a waiting game's files are
        waiting: dict[Source, set[int]] = {}
        self._claims.clear()
        self._by_path.clear()
        async with self.sessionmaker() as session:
            for i, source in enumerate(sources):
                fraction = i / len(sources)
                await self.progress(fraction, f"Reading {source.path.name}")
                await self._read(session, source)
                for c in source.candidates:
                    for rom in c.matches:
                        games.setdefault(rom.game_id, []).append((rom, c))
                        self._claims[rom.game_id].add(c)
                        folders[rom.game_id].add(source.path.parent)
                waiting[source] = {r.game_id for c in source.candidates for r in c.matches}
                to_come = {s.path.parent for s in sources[i + 1 :]}
                for gid in list(games):
                    if gid in self.replace and to_come:
                        continue  # a repack: its files (eg the saved cue) come from anywhere
                    if folders[gid] & to_come and await self._needs_more(session, gid, games[gid]):
                        continue
                    await self.progress(fraction, f"Importing {games[gid][0][1].name}")
                    await self._place_game(session, gid, games.pop(gid), waiting)
                await self._finish_ready(session, waiting)
        return self.summary

    async def _read(self, session: AsyncSession, source: Source) -> None:
        """Expand a source (archive members, CHD tracks), hash and match what's in it."""
        await self._expand(session, source)
        self.summary.files += len(source.candidates) + len(source.skipped)
        for c in source.candidates:
            try:
                c.hashes = await self._hash(session, c)
            except OSError as exc:
                log.warning("Could not read %s: %s", c.path, exc)
                c.set(ImportResult.FAILED, None, f"Could not read {c.name}: {exc}")
        await session.commit()  # the checksum cache, so a restart doesn't hash again
        hashed = [c for c in source.candidates if c.hashes is not None]
        for c, roms in zip(
            hashed, await find_roms(session, [c.hashes for c in hashed]), strict=True
        ):
            c.matches = roms
        for c in source.candidates:
            self._by_path[c.path] = c
        for c in hashed:
            if c.name.lower().endswith(".cue"):
                await self._fix_cue_names(session, c)

    async def _fix_cue_names(self, session: AsyncSession, c: Candidate) -> None:
        """A cue that doesn't match the game its bins belong to may only name the bins
        differently (the game was renamed in the DAT): with the DAT's names written in, it
        is used if it then matches that game's cue exactly."""
        assert c.hashes is not None
        if c.hashes.size > cues.MAX_CUE_SIZE:
            return
        text = await asyncio.to_thread(c.path.read_bytes)
        refs = cues.referenced_files(text)
        bins: list[tuple[str, list[Rom]]] = []
        for ref in refs:
            name = cues.basename(ref)
            if name in ("", ".", ".."):
                return
            path = c.path.parent / name
            other = self._by_path.get(path)
            if other is None:
                if not await asyncio.to_thread(path.is_file):
                    return
                other = Candidate(c.source, path, name, extracted=c.extracted)
                other.hashes = await self._hash(session, other)
                other.matches = (await find_roms(session, [other.hashes]))[0]
            if other.hashes is None:
                return
            bins.append((ref, other.matches))
        if not bins:
            return
        game_ids = set.intersection(*({r.game_id for r in roms} for _ref, roms in bins))
        if any(r.game_id in game_ids for r in c.matches):
            return  # already the cue of the game its bins belong to
        for game_id in sorted(game_ids):
            game = await session.get(Game, game_id, options=[selectinload(Game.roms)])
            sheet = (
                next((r for r in game.roms if r.name.lower().endswith(".cue")), None)
                if game
                else None
            )
            if sheet is None:
                continue
            names = {}
            for ref, roms in bins:
                ours = [r for r in roms if r.game_id == game_id]
                names[ref] = rom_basename(max(ours, key=lambda r: common_suffix(r.name, ref)).name)
            for text_ in cues.variants(cues.rename_files(text, names)):
                hashes = hash_stream(io.BytesIO(text_), len(text_), sheet.name)
                if not hashes_match_rom(hashes, sheet):
                    continue
                fixed = self.work / uuid.uuid4().hex / _flat_name(sheet.name)
                await asyncio.to_thread(fixed.parent.mkdir, parents=True, exist_ok=True)
                await asyncio.to_thread(fixed.write_bytes, text_)
                log.info("%s: its file names updated, it matches %s", c.name, sheet.name)
                c.path, c.hashes, c.extracted, c.matches = fixed, hashes, True, [sheet]
                return

    def _shadowed(self, game_id: int) -> bool:
        """Whether every file that matched this game also belongs to another game that more
        of this batch's files matched: a track shared between regions (an identical audio
        track) is no sign the user has the other regions."""
        mine = self._claims.get(game_id, set())
        others = {r.game_id for c in mine for r in c.matches} - {game_id}
        return bool(mine) and any(mine < self._claims.get(g, set()) for g in others)

    async def _needs_more(
        self, session: AsyncSession, game_id: int, matches: list[tuple[Rom, Candidate]]
    ) -> bool:
        """Whether the game would still miss files after these."""
        game = await session.get(Game, game_id, options=[selectinload(Game.roms)])
        if game is None:
            return False
        stored = list(
            await session.scalars(select(StoredFile).where(StoredFile.game_id == game_id))
        )
        missing = {r.id for r in missing_roms(game.roms, stored)}
        have = {rom.id for rom, _c in matches}
        from_chd = any(c.from_chd for _r, c in matches)
        return any(
            r.id in missing and r.id not in have and not (from_chd and is_sheet(r.name))
            for r in required_roms(game.roms)
        )

    async def _place_game(
        self,
        session: AsyncSession,
        game_id: int,
        matches: list[tuple[Rom, Candidate]],
        waiting: dict[Source, set[int]],
    ) -> None:
        await self._import_game(session, game_id, matches)
        for pending in waiting.values():
            pending.discard(game_id)

    # -- expanding sources ---------------------------------------------------------------

    async def _expand(self, session: AsyncSession, source: Source) -> None:
        try:
            st = await asyncio.to_thread(source.path.stat)
            source.size, source.mtime_ns = st.st_size, st.st_mtime_ns
            source.candidates = await self._expand_file(
                session, source, source.path, source.path.name, 0
            )
        except Exception as exc:
            # One unreadable file never stops the rest of the batch.
            log.warning("Could not read %s: %s", source.path, exc)
            source.error = _short_error(exc)
            source.candidates = []

    async def _expand_file(
        self,
        session: AsyncSession,
        source: Source,
        path: Path,
        name: str,
        depth: int,
        extracted: bool = False,
    ) -> list[Candidate]:
        lower = path.name.lower()
        if archives.is_archive(path) and depth < MAX_ARCHIVE_DEPTH:
            only = None
            if self.prematch:
                only, skipped = await self._prematch(session, path)
                source.skipped += [f"{name}/{m.name}" for m in skipped]
                inner = name.split("/", 1)[1] + "/" if "/" in name else ""
                source.skipped_members += [
                    (inner + m.name.replace("\\", "/"), m.size, m.crc32) for m in skipped
                ]
                if only is not None and not only:
                    return []
            dest = self.work / uuid.uuid4().hex
            members = await asyncio.to_thread(archives.extract, path, dest, only)
            out = []
            for m in members:
                rel = m.relative_to(dest).as_posix()
                if only is not None and rel not in only:
                    continue  # 7z extracts everything; ignore what pre-matching ruled out
                out += await self._expand_file(session, source, m, f"{name}/{rel}", depth + 1, True)
            return out
        if lower.endswith(".chd") and depth < MAX_ARCHIVE_DEPTH:
            dest = self.work / uuid.uuid4().hex
            members = await chd.extract(path, dest)
            return [
                Candidate(
                    source, m, f"{name}/{m.name}", extracted=True, from_chd=True, container=path
                )
                for m in members
            ]
        if lower.endswith(rvz.SUFFIXES) and depth < MAX_ARCHIVE_DEPTH and rvz.available():
            iso = await rvz.extract(path, self.work / uuid.uuid4().hex)
            c = Candidate(source, iso, f"{name}/{iso.name}", extracted=True, from_rvz=True)
            c.container = path
            return [c]
        return [Candidate(source, path, name, extracted=extracted)]

    async def _prematch(
        self, session: AsyncSession, archive: Path
    ) -> tuple[set[str] | None, list[archives.Member]]:
        """Members worth extracting, judged by CRC32 + size from the archive listing.
        Returns (None, []) when the archive can't be listed: then everything is extracted."""
        members = await asyncio.to_thread(archives.list_members, archive)
        if members is None:
            return None, []
        crcs = {m.crc32 for m in members if m.crc32}
        known: set[tuple[str, int | None]] = set()
        crc_list = list(crcs)
        for i in range(0, len(crc_list), 2000):
            rows = await session.execute(
                select(Rom.crc32, Rom.size).where(Rom.crc32.in_(crc_list[i : i + 2000]))
            )
            known.update((crc, size) for crc, size in rows)
        only: set[str] = set()
        skipped: list[archives.Member] = []
        for m in members:
            lower = m.name.lower()
            if (
                m.crc32 is None
                or lower.endswith(ALWAYS_EXTRACT)
                or (m.crc32, m.size) in known
                or (m.crc32, None) in known
            ):
                only.add(m.name.replace("\\", "/"))
            else:
                skipped.append(m)
        return only, skipped

    async def _hash(self, session: AsyncSession, c: Candidate) -> Hashes:
        if c.extracted or not self.use_cache:
            self.summary.bytes_read += await asyncio.to_thread(lambda: c.path.stat().st_size)
            return await asyncio.to_thread(hash_file, c.path)
        st = await asyncio.to_thread(c.path.stat)
        key = str(c.path)
        cached = await session.get(HashCache, key)
        if cached and cached.size == st.st_size and cached.mtime_ns == st.st_mtime_ns:
            return Hashes.from_json(cached.hashes)
        hashes = await asyncio.to_thread(hash_file, c.path)
        self.summary.bytes_read += hashes.size
        await session.merge(
            HashCache(path=key, size=st.st_size, mtime_ns=st.st_mtime_ns, hashes=hashes.to_json())
        )
        return hashes

    # -- placing games -------------------------------------------------------------------

    async def _import_game(
        self, session: AsyncSession, game_id: int, matches: list[tuple[Rom, Candidate]]
    ) -> None:
        game = await session.get(
            Game, game_id, options=[selectinload(Game.roms)], populate_existing=True
        )
        if game is None:
            return
        game_name = game.name  # still readable after a rollback
        romset = await session.get(Romset, game.romset_id)
        assert romset is not None
        library = romset.library
        stored = list(
            await session.scalars(select(StoredFile).where(StoredFile.game_id == game.id))
        )
        replacing = game.id in self.replace
        old: list[dict[str, Any]] = []
        if replacing:
            # Forget the current files for now (they stay on disk) so the game is placed
            # from scratch; they're retired after, or recorded again if anything fails.
            old = [_snapshot(s) for s in stored]
            for s in stored:
                await session.delete(s)
            await session.flush()
            stored = []
        missing_before = {r.id for r in missing_roms(game.roms, stored)}

        new: dict[int, Candidate] = {}
        for rom, c in matches:
            if rom.id in missing_before and rom.id not in new:
                new[rom.id] = c
        if not new:
            for _rom, c in matches:
                c.set(ImportResult.DUPLICATE, game.id, f"Already have {game.name}")
            return

        stale = [
            st
            for st in stored
            if not any(entry_matches_rom(e, r) for e in st.contents for r in game.roms)
        ]
        if stale:
            # Files that no longer match any ROM of the game (its DAT entry changed): they
            # make way for the good dump like in replace mode, and are recycled after.
            old += [_snapshot(st) for st in stale]
            for st in stale:
                await session.delete(st)
            await session.flush()
            stored = [st for st in stored if st not in stale]

        from_chd = [c for c in new.values() if c.from_chd]
        roms = {r.id: r for r in game.roms}
        if not from_chd and any(not is_sheet(roms[rom_id].name) for rom_id in new):
            await self._sheets_from_store(session, game, missing_before, new)
        still_missing = [
            r
            for r in required_roms(game.roms)
            if r.id in missing_before and r.id not in new and not (from_chd and is_sheet(r.name))
        ]
        if (
            still_missing
            and not stored
            and not replacing
            and all(is_sheet(roms[rom_id].name) for rom_id in new)
        ):
            # A cue alone is no sign the user has the game (a Redump cue pack has one for
            # every game): kept in the cue store until the bins arrive.
            for rom_id, c in new.items():
                assert c.hashes is not None
                data = await asyncio.to_thread(c.path.read_bytes)
                await sheets.keep(session, c.hashes.sha1, _flat_name(roms[rom_id].name), data)
                c.set(ImportResult.SHEET, game.id, f"Kept until the rest of {game.name} arrives")
            await session.commit()
            return
        if (
            still_missing
            and not stored
            and not replacing
            and (_not_enough_to_start(game, new) or self._shadowed(game.id))
        ):
            # A placeholder (`.keep`, an empty file, a lone newline) matching a tiny file of
            # some multi-file game is no sign the user has that game: left unmatched, unless
            # it matched something else. Nor is a track it shares with the game it came with.
            return
        try:
            needed = sum(c.hashes.size for c in new.values() if c.hashes)
            free = (await asyncio.to_thread(shutil.disk_usage, library.path)).free
            if free < needed + FREE_SPACE_MARGIN:
                raise OSError(f"Not enough free space in {library.name}")
            if still_missing and replacing:
                raise OSError(f"{len(still_missing)} file(s) of {game.name} could not be read")
            if still_missing:
                await self._place_raw(session, game, romset, new, folder=True)
                result = ImportResult.PARTIAL
                message = f"{len(still_missing)} more file(s) needed for {game.name}"
            else:
                await self._place_complete(session, game, romset, stored, new, fresh=replacing)
                result, message = ImportResult.IMPORTED, None
            for o in old:
                path = Path(library.path) / o["path"]
                if path not in self.placed and await asyncio.to_thread(path.exists):
                    await asyncio.to_thread(recycle, Path(library.path), path)
            await refresh_owned(session, [game.id])
            await session.commit()
        except Exception as exc:
            await session.rollback()
            log.exception("Could not import %s", game_name)
            if old:
                await _restore_rows(session, library, old)
            for c in new.values():
                c.set(ImportResult.FAILED, game_id, f"{game_name}: {_short_error(exc)}")
            # Some files may have been placed before the failure.
            await refresh_owned(session, [game_id])
            await session.commit()
            return

        if result == ImportResult.IMPORTED:
            self.summary.games.append(game.id)
        for rom, c in matches:
            if rom.id in new and new[rom.id] is c:
                c.set(result, game.id, message)
            else:
                c.set(ImportResult.DUPLICATE, game.id, f"Already have {game.name}")

    async def _sheets_from_store(
        self, session: AsyncSession, game: Game, missing: set[int], new: dict[int, Candidate]
    ) -> None:
        """Add the game's missing cue/gdi from the cue store to the files being placed."""
        source = next(iter(new.values())).source
        for rom in required_roms(game.roms):
            if rom.id not in missing or rom.id in new or not is_sheet(rom.name):
                continue
            data = await sheets.get(session, rom.sha1)
            if data is None:
                continue
            path = self.work / uuid.uuid4().hex / _flat_name(rom.name)
            await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(path.write_bytes, data)
            c = Candidate(source, path, f"{_flat_name(rom.name)} (cue store)", extracted=True)
            c.hashes = hash_stream(io.BytesIO(data), len(data), rom.name)
            c.matches = [rom]
            new[rom.id] = c

    async def _taken_names(self, session: AsyncSession, game: Game, romset: Romset) -> set[str]:
        """Top-level names in the romset folder used by other games (case-insensitive)."""
        prefix = romset.folder_name + "/"
        rows = await session.execute(
            select(StoredFile.path).where(
                StoredFile.library_id == romset.library_id,
                StoredFile.path.startswith(prefix, autoescape=True),
                StoredFile.game_id != game.id,
            )
        )
        names = set()
        for (path,) in rows:
            rest = path[len(prefix) :]
            names.add(rest.split("/")[0] if "/" in rest else PurePosixPath(rest).stem)
        return names

    async def _base_name(
        self, session: AsyncSession, game: Game, romset: Romset, fresh: bool = False
    ) -> str:
        stored = await session.scalar(
            select(StoredFile.path).where(StoredFile.game_id == game.id).limit(1)
        )
        if stored and not fresh:  # keep using the name the game already has on disk
            rest = stored[len(romset.folder_name) + 1 :]
            return rest.split("/")[0] if "/" in rest else PurePosixPath(rest).stem
        return unique_name(
            sanitize_filename(game.name), await self._taken_names(session, game, romset)
        )

    async def _twin(self, session: AsyncSession, library: Library, sha1: str) -> Path | None:
        """An identical file already in this library, to hardlink instead of writing again."""
        rows = await session.scalars(
            select(StoredFile.path).where(
                StoredFile.library_id == library.id, StoredFile.sha1 == sha1
            )
        )
        for rel in rows:
            path = Path(library.path) / rel
            if await asyncio.to_thread(path.is_file):
                return path
        return None

    async def _place_file(
        self,
        session: AsyncSession,
        library: Library,
        rel: str,
        source: Path,
        sha1: str,
        data: dict[str, Any],
        extracted: bool = False,
    ) -> None:
        """Place one raw file: hardlink an identical one, else copy, verify and rename."""
        data = {**data, "sha1": sha1}
        root = Path(library.path)
        self.placed.add(root / rel)
        twin = await self._twin(session, library, sha1)
        if twin is not None and (twin.resolve() != (root / rel).resolve()):
            await place(session, library, rel, data, link_from=twin)
            return
        tmp = new_temp_path(root, PurePosixPath(rel).suffix)
        if self.adopt and not extracted:
            # The source is already in this library: link it into place (no copy). The
            # source name is removed afterwards, so this is a rename that can't lose data.
            try:
                await asyncio.to_thread(os.link, source, tmp)
                await place(session, library, rel, data, temp=tmp)
                return
            except OSError:
                pass

        def copy_and_check() -> None:
            copy_file(source, tmp)
            if sha1_file(tmp) != sha1:
                tmp.unlink(missing_ok=True)
                raise OSError(f"The copy of {source.name} does not match the original")

        await asyncio.to_thread(copy_and_check)
        await place(session, library, rel, data, temp=tmp)

    async def _place_raw(
        self,
        session: AsyncSession,
        game: Game,
        romset: Romset,
        new: dict[int, Candidate],
        folder: bool,
        fresh: bool = False,
    ) -> None:
        """Raw files: flat `<romset>/<Game>.<ext>` for one file, else `<romset>/<Game>/`."""
        library = romset.library
        base = await self._base_name(session, game, romset, fresh)
        roms = {r.id: r for r in game.roms}
        for rom_id, c in new.items():
            rom = roms[rom_id]
            assert c.hashes is not None
            if folder:
                rel = f"{romset.folder_name}/{base}/{rom_path(rom.name)}"
            else:
                rel = f"{romset.folder_name}/{base}{PurePosixPath(_flat_name(rom.name)).suffix}"
            await self._place_file(
                session,
                library,
                rel,
                c.path,
                c.hashes.sha1,
                extracted=c.extracted,
                data={
                    "game_id": game.id,
                    "format": StoredFormat.RAW,
                    "contents": [content_entry(rom.name, c.hashes)],
                    "sheets": None,
                },
            )

    async def _place_complete(
        self,
        session: AsyncSession,
        game: Game,
        romset: Romset,
        stored: list[StoredFile],
        new: dict[int, Candidate],
        fresh: bool = False,
    ) -> None:
        library = romset.library
        root = Path(library.path)
        fmt = resolve_format(romset.storage_format, romset.system.name, game.roms)

        # Every file of the game: newly found ones, plus the raw files of a partial game.
        files: list[tuple[Rom, Path, Hashes]] = []
        for rom in required_roms(game.roms):
            if rom.id in new and new[rom.id].hashes is not None:
                files.append((rom, new[rom.id].path, new[rom.id].hashes))  # type: ignore[arg-type]
                continue
            for s in stored:
                entry = next((e for e in s.contents if entry_matches_rom(e, rom)), None)
                if entry is not None and s.format == StoredFormat.RAW:
                    path = root / s.path
                    files.append((rom, path, await asyncio.to_thread(hash_file, path)))
                    break

        if fmt == StoredFormat.CHD and not all(c.from_chd for c in new.values()):
            sheet = next(((r, p) for r, p, _h in files if is_sheet(r.name)), None)
            if sheet is not None:
                data = await asyncio.to_thread(sheet[1].read_bytes)
                if not chd.sheet_has_tracks(sheet[0].name, data):
                    log.warning("%s: its %s lists no tracks, storing it zipped", game.name,
                                sheet[0].name)  # fmt: skip
                    fmt = StoredFormat.TORRENTZIP
        if fmt == StoredFormat.RAW:
            multi = len(required_roms(game.roms)) > 1 or bool(stored)
            await self._place_raw(session, game, romset, new, folder=multi, fresh=fresh)
            return

        base = await self._base_name(session, game, romset, fresh)
        if fmt == StoredFormat.TORRENTZIP:
            rel = f"{romset.folder_name}/{base}.zip"
            tmp = new_temp_path(root, ".zip")
            members = [ZipMember(_zip_member_name(rom.name), path) for rom, path, _h in files]
            try:
                await asyncio.to_thread(write_torrentzip, tmp, members)
            except TooLargeForZip:
                tmp.unlink(missing_ok=True)
                await self._place_raw(
                    session, game, romset, new, folder=len(files) > 1, fresh=fresh
                )
                return
            expected = {_zip_member_name(rom.name): h.full.sha1 for rom, _p, h in files}
            await asyncio.to_thread(verify_zip, tmp, expected)
            contents = [content_entry(rom.name, h) for rom, _p, h in files]
            await self._place_container(session, library, rel, tmp, fmt, game, contents, None)
        elif fmt == StoredFormat.RVZ:
            rel = f"{romset.folder_name}/{base}.rvz"
            await self._place_rvz(session, game, library, rel, files, new)
        else:  # CHD
            rel = f"{romset.folder_name}/{base}.chd"
            await self._place_chd(session, game, library, rel, files, new)

        # The game is now one file: retire the raw files of the partial game.
        for s in stored:
            await remove_stored(session, s, library)

    async def _place_container(
        self,
        session: AsyncSession,
        library: Library,
        rel: str,
        tmp: Path,
        fmt: StoredFormat,
        game: Game,
        contents: list[dict[str, Any]],
        sheets: dict[str, str] | None,
    ) -> None:
        self.placed.add(Path(library.path) / rel)
        sha1 = await asyncio.to_thread(sha1_file, tmp)
        data = {
            "game_id": game.id,
            "format": fmt,
            "sha1": sha1,
            "contents": contents,
            "sheets": sheets,
        }
        twin = await self._twin(session, library, sha1)
        if twin is not None:
            await asyncio.to_thread(tmp.unlink)
            await place(session, library, rel, data, link_from=twin)
        else:
            await place(session, library, rel, data, temp=tmp)

    async def _place_chd(
        self,
        session: AsyncSession,
        game: Game,
        library: Library,
        rel: str,
        files: list[tuple[Rom, Path, Hashes]],
        new: dict[int, Candidate],
    ) -> None:
        root = Path(library.path)
        contents = [content_entry(rom.name, h) for rom, _p, h in files]
        chd_sources = {c.container for c in new.values() if c.from_chd}
        tmp = new_temp_path(root, ".chd")
        sheets: dict[str, str] | None = None
        if len(chd_sources) == 1 and all(c.from_chd for c in new.values()):
            # Already a CHD of exactly these tracks: keep it as it is.
            src = next(iter(chd_sources))
            assert src is not None
            try:  # a CHD from this library (a rename): link instead of copying gigabytes
                await asyncio.to_thread(os.link, src, tmp)
            except OSError:
                await asyncio.to_thread(copy_file, src, tmp)
            contents = [e for e in contents if not is_sheet(e["name"])]
        else:
            build = new_temp_path(root)
            await asyncio.to_thread(build.mkdir)
            try:
                for rom, path, _h in files:
                    target = build / _flat_name(rom.name)
                    try:
                        await asyncio.to_thread(os.link, path, target)
                    except OSError:
                        await asyncio.to_thread(copy_file, path, target)
                sheet = next((r for r, _p, _h in files if is_sheet(r.name)), None)
                if sheet is not None:
                    raw = (build / _flat_name(sheet.name)).read_bytes()
                    # Keep it byte for byte (CRLF line endings included): Redump checksums it.
                    try:
                        text = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        text = raw.decode("latin-1")
                    sheets = {sheet.name: text}
                    await chd.create_cd(build / _flat_name(sheet.name), tmp)
                else:
                    iso = build / _flat_name(files[0][0].name)
                    await chd.create_dvd(iso, tmp)
            finally:
                await asyncio.to_thread(shutil.rmtree, build, True)
        try:
            await chd.verify(tmp)
        except chd.ChdError:
            tmp.unlink(missing_ok=True)
            raise
        await self._place_container(
            session, library, rel, tmp, StoredFormat.CHD, game, contents, sheets
        )

    async def _place_rvz(
        self,
        session: AsyncSession,
        game: Game,
        library: Library,
        rel: str,
        files: list[tuple[Rom, Path, Hashes]],
        new: dict[int, Candidate],
    ) -> None:
        root = Path(library.path)
        (rom, iso, hashes) = files[0]
        tmp = new_temp_path(root, ".rvz")
        sources = [c for c in new.values() if c.from_rvz]
        if (
            len(new) == 1
            and len(sources) == 1
            and sources[0].container is not None
            and sources[0].container.suffix.lower() == ".rvz"
            and sources[0].path == iso
        ):
            # Already an RVZ of this disc: keep it as it is (link it if it's in the library).
            src = sources[0].container
            try:
                await asyncio.to_thread(os.link, src, tmp)
            except OSError:
                await asyncio.to_thread(copy_file, src, tmp)
        else:
            await rvz.create(iso, tmp)
        try:
            if await rvz.sha1(tmp) != hashes.full.sha1:
                raise rvz.RvzError(f"{rel} doesn't match the disc after converting")
        except rvz.RvzError:
            tmp.unlink(missing_ok=True)
            raise
        contents = [content_entry(rom.name, hashes)]
        await self._place_container(
            session, library, rel, tmp, StoredFormat.RVZ, game, contents, None
        )

    # -- unmatched files and sources -----------------------------------------------------

    async def _unmatched(self, session: AsyncSession, c: Candidate) -> None:
        assert c.hashes is not None
        c.result = ImportResult.UNMATCHED
        c.message = "No game in any romset has this checksum"
        if self.queue_unmatched == "none" or (self.queue_unmatched == "loose" and c.extracted):
            return
        if is_junk(c.path.name):
            c.message = "Not a ROM (by its file type)"
            return
        c.queued = True  # the Unmatched queue is checked again after DAT imports anyway
        keep_in_place = not c.extracted and self.source_kind != "upload"
        existing = await session.scalar(
            select(UnmatchedFile).where(UnmatchedFile.path == str(c.path))
        )
        if existing is None:
            path = c.path
            if not keep_in_place:
                dest = unmatched_dir() / uuid.uuid4().hex / sanitize_filename(c.path.name)

                def move() -> None:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(c.path, dest)

                await asyncio.to_thread(move)
                path = dest
            found_in = (
                f"Uploaded: {c.name}"
                if self.source_kind == "upload"
                else str(c.source.path)
                + ("/" + c.name.split("/", 1)[1] if c.extracted and "/" in c.name else "")
            )
            session.add(
                UnmatchedFile(
                    path=str(path),
                    name=c.path.name,
                    source=self.source_kind,
                    found_in=found_in,
                    size=c.hashes.size,
                    hashes=c.hashes.to_json(),
                )
            )
        await session.commit()

    async def _finish_ready(self, session: AsyncSession, waiting: dict[Source, set[int]]) -> None:
        ready = [source for source, pending in waiting.items() if not pending]
        for source in ready:
            del waiting[source]
            if self.unmatched_after != After.LEAVE and _nothing_matched(source):
                await asyncio.to_thread(self._clear_unmatched, source)
                if self.unmatched_after == After.DELETE:
                    continue  # recorded as unmatched in the history, not queued
            for c in source.candidates:
                if c.result is None and c.hashes is not None:
                    await self._unmatched(session, c)
        if ready:
            await self._finish_sources(session, ready)

    async def _finish_sources(self, session: AsyncSession, sources: list[Source]) -> None:
        handled = {
            ImportResult.IMPORTED,
            ImportResult.PARTIAL,
            ImportResult.SHEET,
            ImportResult.DUPLICATE,
        }
        for source in sources:
            if self.remember_unmatched:
                await self._remember(session, source)
            common = {
                "job_id": self.job_id,
                "source": self.source_kind,
                "source_path": str(source.path),
                "source_size": source.size,
                "source_mtime_ns": source.mtime_ns,
            }
            if not self.history:
                continue
            if source.skipped:
                self.summary.unmatched += len(source.skipped)
                session.add(
                    ImportEvent(
                        **common,
                        name=source.path.name,
                        result=ImportResult.UNMATCHED,
                        message=f"{len(source.skipped)} file(s) inside match no game "
                        "(not extracted)",
                    )
                )
                if not source.candidates:
                    continue
            if source.error or not source.candidates:
                log.info("%s: failed (%s)", source.path, source.error or "nothing to import inside")
                self.summary.failed += 1
                session.add(
                    ImportEvent(
                        **common,
                        name=source.path.name,
                        result=ImportResult.FAILED,
                        message=source.error or "Nothing to import inside",
                    )
                )
                continue
            for c in source.candidates:
                assert c.result is not None
                log.info("%s: %s%s", c.name, c.result.value, f" ({c.message})" if c.message else "")
                setattr(
                    self.summary,
                    c.result.value,
                    getattr(self.summary, c.result.value) + 1,
                )
                session.add(
                    ImportEvent(
                        **common,
                        name=c.name,
                        size=c.hashes.size if c.hashes else None,
                        sha1=c.hashes.sha1 if c.hashes else None,
                        result=c.result,
                        game_id=c.game_id,
                        message=c.message,
                    )
                )
            if not source.skipped and all(c.result in handled for c in source.candidates):
                # Everything in it is in the library now: it left the Unmatched queue if it
                # was there, and the import folder's "after" setting applies.
                await session.execute(
                    delete(UnmatchedFile).where(UnmatchedFile.path == str(source.path))
                )
                await asyncio.to_thread(self._apply_after, source.path)

        await session.commit()

    async def _remember(self, session: AsyncSession, source: Source) -> None:
        """Replace what is remembered about this file with what matched nothing this time."""
        await session.execute(delete(SeenFile).where(SeenFile.path == str(source.path)))
        if not await asyncio.to_thread(source.path.exists):
            return  # deleted as unmatched
        common = {
            "path": str(source.path),
            "source_size": source.size,
            "source_mtime_ns": source.mtime_ns,
            "job_id": self.job_id,
        }
        for member, size, crc in source.skipped_members:
            if crc is not None and not is_filler_crc(size, crc):
                session.add(SeenFile(**common, member=member, size=size, crc32=crc))
        for c in source.candidates:
            h = c.hashes
            # Failed ones too: they match a game, so the next check after a DAT import (or
            # "Check import folders' unmatched files again") tries them again.
            remember = c.result == ImportResult.FAILED or (
                c.result == ImportResult.UNMATCHED and not c.queued
            )
            if not remember or h is None:
                continue
            if is_filler(h.size, h.full.sha1):
                continue  # would match some tiny file somewhere, and never be imported
            member = c.name.split("/", 1)[1] if c.extracted and "/" in c.name else None
            for d in h.variants():
                session.add(
                    SeenFile(
                        **common, member=member, size=d.size, crc32=d.crc32, md5=d.md5, sha1=d.sha1
                    )
                )

    def _clear_unmatched(self, source: Source) -> None:
        """Delete or move a source in which nothing matched, per the import folder."""
        old = source.path
        new = self._apply_after(old, self.unmatched_after, self.unmatched_to)
        for c in source.candidates:
            if self.unmatched_after == After.DELETE:
                c.result = ImportResult.UNMATCHED
                c.message = "Matched no game: deleted from the import folder"
            elif new is not None and c.path == old:
                c.path = new  # the Unmatched queue points at where it is now
        if new is not None:
            source.path = new

    def _apply_after(
        self, path: Path, action: After | None = None, move_to: Path | None = None
    ) -> Path | None:
        """Returns where the file went, for a move."""
        if action is None:
            action, move_to = self.after, self.move_to
        if path in self.placed:
            return None  # adopted in place: this is now the library's copy
        try:
            if action == After.DELETE:
                path.unlink(missing_ok=True)
                if self.root is not None:
                    _remove_empty_dirs(path.parent, self.root)
            elif action == After.RECYCLE and self.recycle_root is not None:
                if path.exists():
                    recycle(self.recycle_root, path)
            elif action == After.MOVE and move_to is not None:
                move_to.mkdir(parents=True, exist_ok=True)
                target = move_to / path.name
                if target.exists():
                    target = target.with_name(f"{path.stem}.{uuid.uuid4().hex[:8]}{path.suffix}")
                shutil.move(path, target)
                if self.root is not None:
                    _remove_empty_dirs(path.parent, self.root)
                return target
        except OSError:
            log.warning("Could not clean up %s", path, exc_info=True)
        return None


# Files that come with ROM collections but are never ROMs: counted, never queued as Unmatched.
JUNK_SUFFIXES = frozenset(
    ".txt .nfo .diz .md .pdf .htm .html .url .lnk .log .ini .db .jpg .jpeg .png .gif .bmp .webp"
    " .sfv .md5 .sha1 .torrent .par2".split()
)
JUNK_NAMES = frozenset({"thumbs.db", "desktop.ini", ".ds_store"})


def is_junk(name: str) -> bool:
    lower = name.lower()
    return (
        lower in JUNK_NAMES
        or lower.startswith("._")
        or PurePosixPath(lower).suffix in JUNK_SUFFIXES
    )


def _short_error(exc: BaseException) -> str:
    """The database's own message rather than SQLAlchemy's, which repeats the whole statement
    and its parameters."""
    orig = getattr(exc, "orig", None)
    text = str(orig if orig is not None else exc)
    return text if len(text) <= 300 else text[:300] + "…"


def _snapshot(s: StoredFile) -> dict[str, Any]:
    cols = ("game_id", "library_id", "path", "format", "size", "sha1", "device", "inode")
    return {c: getattr(s, c) for c in (*cols, "contents", "sheets", "verified_at")}


async def _restore_rows(session: AsyncSession, library: Library, old: list[dict[str, Any]]) -> None:
    """Record a game's previous files again after a failed replace."""
    root = Path(library.path)
    for o in old:
        taken = await session.scalar(
            select(StoredFile.id).where(
                StoredFile.library_id == o["library_id"], StoredFile.path == o["path"]
            )
        )
        if taken is None and await asyncio.to_thread((root / o["path"]).is_file):
            session.add(StoredFile(**o))
    await session.commit()


def _batches(files: list[Path]) -> list[list[Path]]:
    """Split into batches of at most BATCH_FILES files or about BATCH_BYTES, keeping each
    folder's files together where possible (cue + bins)."""
    out: list[list[Path]] = []
    current: list[Path] = []
    size = 0
    for f in files:
        try:
            fsize = f.stat().st_size
        except OSError:
            fsize = 0
        full = len(current) >= BATCH_FILES or size + fsize > BATCH_BYTES
        if current and full and f.parent != current[-1].parent:
            out.append(current)
            current, size = [], 0
        current.append(f)
        size += fsize
    if current:
        out.append(current)
    return out or [[]]


def _nothing_matched(source: Source) -> bool:
    """Everything in it was read and none of it matches a game (archive members skipped by
    pre-matching included). A file that failed or couldn't be read doesn't count."""
    return (
        source.error is None
        and bool(source.candidates or source.skipped)
        and all(
            c.hashes is not None and not c.matches and c.result is None for c in source.candidates
        )
    )


def _remove_empty_dirs(folder: Path, root: Path) -> None:
    """After deleting an imported file, remove the folders it leaves empty (eg a game's
    folder in the import folder), never the import folder itself."""
    while folder != root and folder.is_relative_to(root):
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent
