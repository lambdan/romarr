"""Writing an export plan to a folder (eg a mounted /export volume or an SD card).

Files are written to `<dest>/.romarr-export-tmp` and renamed into place. Unchanged files
(same size) are skipped, so exporting again only writes what changed. Files from the library
are hardlinked when possible (instant, no space used); archives are built and CHDs extracted
as needed.
"""

import asyncio
import logging
import os
import shutil
import subprocess
import uuid
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from romarr.exports.plan import (
    ArchiveSource,
    ChdTrackSource,
    Entry,
    ExportOptions,
    FileSource,
    Plan,
    RvzSource,
    Source,
    TextSource,
    ZipMemberSource,
)
from romarr.files import chd, rvz
from romarr.files.hashing import CHUNK, sha1_file
from romarr.files.torrentzip import ZipMember, write_torrentzip
from romarr.tools import find_executable, gentle, tool_finished, tool_started, tool_threads

STAGING = ".romarr-export-tmp"

log = logging.getLogger(__name__)


class ExportError(Exception):
    pass


@dataclass
class WriteResult:
    written: int = 0
    linked: int = 0
    skipped: int = 0
    bytes: int = 0
    failed: list[str] = field(default_factory=list)  # "<path>: <error>"

    def as_dict(self) -> dict[str, Any]:
        return {**self.__dict__, "failed": list(self.failed)}


def _copy(src_iter, dst: Path) -> int:
    n = 0
    with dst.open("wb") as out:
        for chunk in src_iter:
            out.write(chunk)
            n += len(chunk)
    return n


def _zip_member_chunks(src: ZipMemberSource):
    with zipfile.ZipFile(src.zip) as zf, zf.open(src.member) as fh:
        while chunk := fh.read(CHUNK):
            yield chunk


def _file_chunks(path: Path):
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            yield chunk


class FolderWriter:
    def __init__(self, dest: Path, options: ExportOptions,
                 progress: Callable[[float | None, str | None], Awaitable[None]] | None = None
                 ) -> None:  # fmt: skip
        self.dest = dest
        self.options = options
        self.progress = progress
        self.staging = dest / STAGING
        self.result = WriteResult()
        self._chd_files: dict[Path, dict[str, Path]] = {}  # chd -> sha1 -> extracted file
        self._chd_cues: dict[Path, Path] = {}

    async def write(self, plan: Plan) -> WriteResult:
        await asyncio.to_thread(self.dest.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(self.staging.mkdir, exist_ok=True)
        try:
            await self._check_space(plan)
            total = len(plan.entries) or 1
            for i, entry in enumerate(plan.entries):
                if self.progress:
                    await self.progress(i / total, f"Writing {entry.path}")
                try:
                    await self._write_entry(entry)
                except Exception as exc:
                    # A damaged library file never stops the rest of the export.
                    log.warning("Could not export %s: %s", entry.path, exc)
                    self.result.failed.append(f"{entry.path}: {exc}")
        finally:
            await asyncio.to_thread(shutil.rmtree, self.staging, True)
        return self.result

    async def _check_space(self, plan: Plan) -> None:
        needed = 0
        for e in plan.entries:
            if isinstance(e.source, FileSource) and self.options.hardlinks:
                continue  # probably a hardlink; copies are checked by the OS anyway
            needed += e.size or _estimate(e.source)
        free = (await asyncio.to_thread(shutil.disk_usage, self.dest)).free
        if needed > free:
            raise ExportError(f"Not enough free space in {self.dest}: {needed} bytes needed")

    def _target(self, entry: Entry) -> Path:
        target = (self.dest / entry.path).resolve()
        if not target.is_relative_to(self.dest.resolve()):
            raise ExportError(f"Unsafe path {entry.path}")
        return target

    async def _write_entry(self, entry: Entry) -> None:
        target = self._target(entry)
        if await asyncio.to_thread(_unchanged, target, entry):
            self.result.skipped += 1
            return
        tmp = self.staging / uuid.uuid4().hex
        linked = await self._materialize(entry.source, tmp, allow_link=True)
        await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(os.replace, tmp, target)
        size = (await asyncio.to_thread(target.stat)).st_size
        if linked:
            self.result.linked += 1
        else:
            self.result.written += 1
            self.result.bytes += size

    async def _materialize(self, src: Source, out: Path, allow_link: bool) -> bool:
        """Write a source to `out`. Returns True if it was hardlinked."""
        if isinstance(src, FileSource):
            if allow_link and self.options.hardlinks:
                try:
                    await asyncio.to_thread(os.link, src.path, out)
                    return True
                except OSError:
                    pass
            await asyncio.to_thread(_copy, _file_chunks(src.path), out)
        elif isinstance(src, ZipMemberSource):
            await asyncio.to_thread(_copy, _zip_member_chunks(src), out)
        elif isinstance(src, TextSource):
            await asyncio.to_thread(out.write_bytes, src.data)
        elif isinstance(src, ChdTrackSource):
            await self._chd_track(src, out)
        elif isinstance(src, RvzSource):
            await self._rvz(src, out)
        elif isinstance(src, ArchiveSource):
            await self._archive(src, out)
        return False

    async def _extract_chd(self, path: Path) -> dict[str, Path]:
        if path not in self._chd_files:
            folder = self.staging / f"chd-{uuid.uuid4().hex}"
            files = await chd.extract(path, folder)
            by_sha1 = {}
            for f in files:
                if f.suffix.lower() == ".cue":
                    self._chd_cues[path] = f
                else:
                    by_sha1[await asyncio.to_thread(sha1_file, f)] = f
            self._chd_files[path] = by_sha1
        return self._chd_files[path]

    async def _chd_track(self, src: ChdTrackSource, out: Path) -> None:
        if src.sha1 is None:  # the cue sheet
            if src.sheet_text is not None:
                await asyncio.to_thread(out.write_bytes, src.sheet_text.encode())
                return
            await self._extract_chd(src.chd)
            cue = self._chd_cues.get(src.chd)
            if cue is None:
                raise ExportError(f"No cue sheet for {src.chd.name}")
            await asyncio.to_thread(shutil.copyfile, cue, out)
            return
        files = await self._extract_chd(src.chd)
        if src.sha1 not in files:
            raise ExportError(f"A track of {src.chd.name} doesn't match after extracting")
        await asyncio.to_thread(shutil.copyfile, files[src.sha1], out)

    async def _rvz(self, src: RvzSource, out: Path) -> None:
        folder = self.staging / f"rvz-{uuid.uuid4().hex}"
        try:
            iso = await rvz.extract(src.rvz, folder)
            if src.sha1 and await asyncio.to_thread(sha1_file, iso) != src.sha1:
                raise ExportError(f"{src.rvz.name} doesn't match after converting")
            await asyncio.to_thread(os.replace, iso, out)
        except rvz.RvzError as exc:
            raise ExportError(str(exc)) from exc
        finally:
            await asyncio.to_thread(shutil.rmtree, folder, True)

    async def _archive(self, src: ArchiveSource, out: Path) -> None:
        folder = self.staging / f"build-{uuid.uuid4().hex}"
        try:
            members = []
            for name, member_src in src.members:
                path = folder / name
                await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
                if isinstance(member_src, FileSource):
                    path = member_src.path  # read in place
                else:
                    await self._materialize(member_src, path, allow_link=False)
                members.append((name, path))
            if src.fmt == "zip":
                await asyncio.to_thread(
                    write_torrentzip, out, [ZipMember(n, p) for n, p in members]
                )
            else:
                await asyncio.to_thread(_seven_zip, out, folder, members)
        finally:
            await asyncio.to_thread(shutil.rmtree, folder, True)


def _seven_zip(out: Path, folder: Path, members: list[tuple[str, Path]]) -> None:
    exe = find_executable("7-Zip")
    if exe is None:
        raise ExportError("7-Zip is needed for 7z exports")
    # 7-Zip stores paths relative to the working folder: link everything into it first.
    for name, path in members:
        target = folder / name
        if path != target:
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(path, target)
            except OSError:
                shutil.copyfile(path, target)
    archive = out.with_suffix(".7z")
    cmd = gentle(
        exe, "a", "-t7z", "-mx=9", f"-mmt{tool_threads()}", "-bd", "-y", str(archive),
        "--", *[n for n, _p in members],
    )  # fmt: skip
    started = tool_started(cmd)
    proc = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, check=False)
    tool_finished(cmd, proc.returncode, started)
    if proc.returncode != 0:
        raise ExportError(f"7-Zip failed: {(proc.stderr or proc.stdout).strip()[-200:]}")
    os.replace(archive, out)


def _estimate(src: Source) -> int:
    if isinstance(src, ArchiveSource):
        return sum(_estimate(s) for _n, s in src.members)
    if isinstance(src, FileSource):
        try:
            return src.path.stat().st_size
        except OSError:
            return 0
    if isinstance(src, TextSource):
        return len(src.data)
    return 0


def _unchanged(target: Path, entry: Entry) -> bool:
    try:
        st = target.stat()
    except FileNotFoundError:
        return False
    if isinstance(entry.source, TextSource):
        return target.read_bytes() == entry.source.data
    if isinstance(entry.source, FileSource):
        try:
            if os.path.samefile(target, entry.source.path):
                return True
        except OSError:
            pass
    if entry.size is None:
        return True  # archives: rebuilt only when missing
    return st.st_size == entry.size
