"""What a bulk scan found, per file in the scanned folder: useful (something was imported),
already had, junk (matches no game), or unreadable. Built from the scan's import history."""

import csv
import io
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.models import ImportEvent, ImportResult

VERDICTS = ("useful", "have", "junk", "unreadable")
FOLDER_LIMIT = 200


@dataclass
class SourceRow:
    path: str
    size: int
    imported: int
    duplicates: int
    unmatched: int
    failed: int

    @property
    def verdict(self) -> str:
        if self.imported:
            return "useful"  # imported something (maybe next to junk, eg a readme)
        if self.duplicates:
            return "have"
        if self.failed and not self.unmatched:
            return "unreadable"
        return "junk"


@dataclass
class Tally:
    files: int = 0
    bytes: int = 0

    def add(self, size: int) -> None:
        self.files += 1
        self.bytes += size


@dataclass
class FolderTally:
    folder: str
    files: int = 0
    bytes: int = 0
    by_verdict: dict[str, int] = field(default_factory=lambda: dict.fromkeys(VERDICTS, 0))


async def source_rows(session: AsyncSession, job_id: int) -> list[SourceRow]:
    def count(*results: ImportResult):  # noqa: ANN202
        return func.count().filter(ImportEvent.result.in_(results))

    rows = await session.execute(
        select(
            ImportEvent.source_path,
            func.max(ImportEvent.source_size),
            count(ImportResult.IMPORTED, ImportResult.PARTIAL),
            count(ImportResult.DUPLICATE),
            count(ImportResult.UNMATCHED),
            count(ImportResult.FAILED),
        )
        .where(ImportEvent.job_id == job_id)
        .group_by(ImportEvent.source_path)
        .order_by(ImportEvent.source_path)
    )
    return [SourceRow(p, int(s or 0), i, d, u, f) for p, s, i, d, u, f in rows]


def _relative(path: str, root: str) -> PurePosixPath:
    p = PurePosixPath(path)
    try:
        return p.relative_to(root)
    except ValueError:
        return p


def summarize(rows: list[SourceRow], root: str) -> dict:
    totals = {v: Tally() for v in VERDICTS}
    folders: dict[str, FolderTally] = {}
    junk_types: dict[str, Tally] = defaultdict(Tally)
    for r in rows:
        v = r.verdict
        totals[v].add(r.size)
        rel = _relative(r.path, root)
        folder = str(rel.parent) if str(rel.parent) != "." else ""
        f = folders.setdefault(folder, FolderTally(folder))
        f.files += 1
        f.bytes += r.size
        f.by_verdict[v] += r.size
        if v == "junk":
            junk_types[rel.suffix.lower() or "(no extension)"].add(r.size)
    # Folders with the most junk first: that's what the report is for.
    ranked = sorted(folders.values(), key=lambda f: (-f.by_verdict["junk"], -f.bytes, f.folder))
    return {
        "root": root,
        "totals": {v: t.__dict__ for v, t in totals.items()},
        "folders": [f.__dict__ for f in ranked[:FOLDER_LIMIT]],
        "folders_total": len(folders),
        "junk_types": sorted(
            ({"ext": e, **t.__dict__} for e, t in junk_types.items()),
            key=lambda t: (-t["bytes"], t["ext"]),
        )[:50],
    }


def to_csv(rows: list[SourceRow], root: str) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["path", "size", "verdict", "imported", "already_had", "unmatched", "unreadable"])
    for r in rows:
        w.writerow([str(_relative(r.path, root)), r.size, r.verdict, r.imported, r.duplicates,
                    r.unmatched, r.failed])  # fmt: skip
    return out.getvalue()
