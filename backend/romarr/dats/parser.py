"""Parsers for DAT files: Logiqx XML (No-Intro, Redump, most tools) and clrmamepro text."""

import io
import re
from dataclasses import dataclass, field
from typing import Any

from defusedxml.ElementTree import iterparse


class DatParseError(ValueError):
    pass


@dataclass
class ParsedRom:
    name: str
    size: int | None = None
    crc32: str | None = None
    md5: str | None = None
    sha1: str | None = None
    sha256: str | None = None
    status: str = "good"  # good, baddump, nodump


@dataclass
class ParsedGame:
    name: str
    description: str | None = None
    clone_of: str | None = None
    category: str | None = None
    is_bios: bool = False
    roms: list[ParsedRom] = field(default_factory=list)


@dataclass
class DatHeader:
    name: str
    description: str | None = None
    version: str | None = None
    author: str | None = None
    homepage: str | None = None
    url: str | None = None


@dataclass
class ParsedDat:
    header: DatHeader
    games: list[ParsedGame]


def parse_dat(data: bytes) -> ParsedDat:
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"<"):
        return _parse_xml(data)
    if re.match(rb"(clrmamepro|game|resource|machine)\s*\(", head):
        return _parse_clrmamepro(data.decode("utf-8", errors="replace"))
    raise DatParseError("Not a DAT file (expected Logiqx XML or clrmamepro format)")


# --- shared normalisation ---------------------------------------------------------------

_HEX = re.compile(r"^[0-9a-fA-F]+$")


def _hash(value: str | None, length: int) -> str | None:
    if not value:
        return None
    value = value.strip().lower()
    if len(value) != length or not _HEX.match(value):
        return None
    return value


def _size(value: str | None) -> int | None:
    if value is None:
        return None
    value = value.strip()
    try:
        return int(value, 16) if value.lower().startswith("0x") else int(value)
    except ValueError:
        return None


def _rom(attrs: dict[str, str]) -> ParsedRom:
    status = (attrs.get("status") or "good").lower()
    rom = ParsedRom(
        name=attrs.get("name", ""),
        size=_size(attrs.get("size")),
        crc32=_hash(attrs.get("crc"), 8),
        md5=_hash(attrs.get("md5"), 32),
        sha1=_hash(attrs.get("sha1"), 40),
        sha256=_hash(attrs.get("sha256"), 64),
        status=status if status in ("baddump", "nodump") else "good",
    )
    if not (rom.crc32 or rom.md5 or rom.sha1 or rom.sha256):
        rom.status = "nodump"
    return rom


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


# --- Logiqx XML -------------------------------------------------------------------------


def _parse_xml(data: bytes) -> ParsedDat:
    header = DatHeader(name="")
    games: list[ParsedGame] = []
    ids: dict[str, str] = {}  # No-Intro "standard" DATs link clones by id
    clone_ids: list[tuple[ParsedGame, str]] = []
    try:
        for _event, elem in iterparse(io.BytesIO(data), events=("end",)):
            tag = elem.tag
            if tag == "header":
                header = DatHeader(
                    name=_clean(elem.findtext("name")) or "",
                    description=_clean(elem.findtext("description")),
                    version=_clean(elem.findtext("version")),
                    author=_clean(elem.findtext("author")),
                    homepage=_clean(elem.findtext("homepage")),
                    url=_clean(elem.findtext("url")),
                )
                elem.clear()
            elif tag in ("game", "machine"):
                game = ParsedGame(
                    name=_clean(elem.get("name")) or "",
                    description=_clean(elem.findtext("description")),
                    clone_of=_clean(elem.get("cloneof")),
                    category=_clean(elem.findtext("category")),
                    is_bios=(elem.get("isbios") or "").lower() == "yes",
                    roms=[_rom(dict(r.attrib)) for r in elem.findall("rom")],
                )
                if not game.name:
                    elem.clear()
                    continue
                if elem.get("id"):
                    ids[elem.get("id")] = game.name
                if not game.clone_of and elem.get("cloneofid"):
                    clone_ids.append((game, elem.get("cloneofid")))
                if game.category and game.category.lower() == "bios":
                    game.is_bios = True
                games.append(game)
                elem.clear()
    except Exception as exc:  # defusedxml and expat raise a variety of errors
        raise DatParseError(f"Invalid XML: {exc}") from exc
    for game, parent_id in clone_ids:
        game.clone_of = ids.get(parent_id)
    if not header.name:
        raise DatParseError("The DAT has no <header><name>")
    return ParsedDat(header, games)


# --- clrmamepro text --------------------------------------------------------------------

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"([^"]*)"|([^\s()"]+))')


def _tokens(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip():
                raise DatParseError(f"Unexpected text at position {pos}")
            break
        pos = m.end()
        if m.group(1):
            out.append(("(", "("))
        elif m.group(2):
            out.append((")", ")"))
        elif m.group(3) is not None:
            out.append(("str", m.group(3)))
        elif m.group(4):
            out.append(("str", m.group(4)))
    return out


def _group(tokens: list[tuple[str, str]], i: int) -> tuple[list[tuple[str, Any]], int]:
    """Parse `key value key ( ... ) ...` until the closing parenthesis."""
    items: list[tuple[str, Any]] = []
    while i < len(tokens):
        kind, value = tokens[i]
        if kind == ")":
            return items, i + 1
        if kind != "str":
            raise DatParseError("Expected a key")
        key = value.lower()
        if i + 1 >= len(tokens):
            raise DatParseError(f"Missing value for {key}")
        nkind, nvalue = tokens[i + 1]
        if nkind == "(":
            sub, i = _group(tokens, i + 2)
            items.append((key, sub))
        elif nkind == "str":
            items.append((key, nvalue))
            i += 2
        else:
            raise DatParseError(f"Unexpected ) after {key}")
    return items, i


def _parse_clrmamepro(text: str) -> ParsedDat:
    items, _ = _group(_tokens(text), 0)
    header = DatHeader(name="")
    games: list[ParsedGame] = []
    for key, value in items:
        if not isinstance(value, list):
            continue
        fields: dict[str, Any] = {}
        roms: list[ParsedRom] = []
        for k, v in value:
            if k == "rom" and isinstance(v, list):
                roms.append(_rom({rk: rv for rk, rv in v if isinstance(rv, str)}))
            elif isinstance(v, str):
                fields.setdefault(k, v)
        if key == "clrmamepro":
            header = DatHeader(
                name=_clean(fields.get("name")) or "",
                description=_clean(fields.get("description")),
                version=_clean(fields.get("version")),
                author=_clean(fields.get("author")),
                homepage=_clean(fields.get("homepage")),
                url=_clean(fields.get("url")),
            )
        elif key in ("game", "machine", "resource") and _clean(fields.get("name")):
            games.append(
                ParsedGame(
                    name=fields["name"].strip(),
                    description=_clean(fields.get("description")),
                    clone_of=_clean(fields.get("cloneof")),
                    is_bios=key == "resource" or fields.get("isbios", "").lower() == "yes",
                    roms=roms,
                )
            )
    if not header.name:
        raise DatParseError("The DAT has no clrmamepro ( name ... ) header")
    return ParsedDat(header, games)


# --- metadata helpers -------------------------------------------------------------------


def detect_source(header: DatHeader) -> str:
    text = " ".join(
        v.lower() for v in (header.homepage, header.url, header.author, header.description) if v
    )
    if "no-intro" in text or "nointro" in text:
        return "No-Intro"
    if "redump" in text:
        return "Redump"
    if "tosec" in text:
        return "TOSEC"
    return "Other"


_TRAILING_TAGS = re.compile(r"(\s*\([^()]*\))+\s*$")


def system_name(dat_name: str) -> str:
    """The system a DAT belongs to: its name without trailing tags.

    "Nintendo - Game Boy Advance (e-Reader)" and "Nintendo - Game Boy Advance" are the same
    system.
    """
    return _TRAILING_TAGS.sub("", dat_name).strip() or dat_name
