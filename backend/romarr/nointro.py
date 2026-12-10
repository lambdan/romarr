"""The No-Intro / Redump naming convention: `Title (Region) (Languages) (Rev 1) (Flags)`.

Used for 1G1R (regions, revisions, betas…), grouping discs, and GoodSet-style names.
"""

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

REGIONS = {
    "USA", "Europe", "Japan", "World", "Asia", "Australia", "Brazil", "Canada", "China",
    "France", "Germany", "Hong Kong", "Italy", "Korea", "Netherlands", "Spain", "Sweden",
    "Taiwan", "UK", "Russia", "Scandinavia", "Denmark", "Finland", "Greece", "Norway",
    "Portugal", "Poland", "Mexico", "New Zealand", "India", "Latin America", "Belgium",
    "Austria", "Switzerland", "Ireland", "Israel", "South Africa", "Turkey", "Argentina",
    "Croatia", "Czech", "Hungary", "Slovakia", "Unknown",
}  # fmt: skip

# Flags that 1G1R skips by default (lowercased tag, matched as prefix).
UNRELEASED = ("beta", "proto", "demo", "sample", "kiosk", "preview", "promo", "test program")

_PAREN = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")
_LANG = re.compile(r"^[A-Z][a-z](?:-[A-Z][a-z]+)?(?:[,+][A-Z][a-z](?:-[A-Z][a-z]+)?)*$")
_REV = re.compile(r"^Rev ([0-9A-Z.]+)$", re.I)
_VER = re.compile(r"^v(\d+(?:\.\d+)*)[a-z]?$", re.I)
_DISC = re.compile(r"^Dis[ck] (\d+)(?: of \d+)?$", re.I)


@dataclass
class ParsedName:
    title: str
    regions: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    revision: tuple[int, ...] = ()  # Rev 1 -> (1,), Rev A -> (1,), v1.1 -> (1, 1)
    disc: int | None = None
    flags: list[str] = field(default_factory=list)  # every other tag, eg "Beta 2", "Unl"
    bios: bool = False

    @property
    def unreleased(self) -> bool:
        return any(f.lower().startswith(UNRELEASED) for f in self.flags)

    def has_flag(self, prefix: str) -> bool:
        return any(f.lower().startswith(prefix.lower()) for f in self.flags)


def _revision(text: str) -> tuple[int, ...]:
    if text.isdigit():
        return (int(text),)
    if len(text) == 1 and text.isalpha():
        return (ord(text.upper()) - ord("A") + 1,)
    try:
        return tuple(int(p) for p in text.split("."))
    except ValueError:
        return (0,)


def parse_name(name: str) -> ParsedName:
    """Parse a game name (no file extension)."""
    bios = name.startswith("[BIOS]")
    if bios:
        name = name[len("[BIOS]") :].strip()
    first = name.find(" (")
    bracket = name.find(" [")
    cut = min(i for i in (first, bracket, len(name)) if i >= 0)
    parsed = ParsedName(title=name[:cut].strip(), bios=bios)
    for m in _PAREN.finditer(name[cut:]):
        tag = (m.group(1) or m.group(2) or "").strip()
        if not tag:
            continue
        parts = [p.strip() for p in tag.split(",")]
        if not parsed.regions and all(p in REGIONS for p in parts):
            parsed.regions = parts
        elif not parsed.languages and _LANG.match(tag):
            parsed.languages = [p.split("-")[0] for p in re.split(r"[,+]", tag)]
        elif m_rev := _REV.match(tag):
            parsed.revision = _revision(m_rev.group(1))
        elif m_ver := _VER.match(tag):
            parsed.revision = _revision(m_ver.group(1))
        elif m_disc := _DISC.match(tag):
            parsed.disc = int(m_disc.group(1))
        else:
            parsed.flags.append(tag)
    return parsed


def without_disc(name: str) -> str:
    """The name with its (Disc N) tag removed: the same for every disc of a game."""
    return re.sub(r"\s*\(Dis[ck] \d+(?: of \d+)?\)", "", name, flags=re.I)


def title_key(name: str) -> str:
    """Grouping key when a DAT has no parent/clone info: the title, normalized."""
    title = parse_name(name).title.lower()
    title = re.sub(r"[^a-z0-9]+", " ", title)
    return " ".join(title.split())


# GoodTools region codes
_GOOD_REGIONS = {
    "USA": "U", "Europe": "E", "Japan": "J", "World": "W", "Asia": "As", "Australia": "A",
    "Brazil": "B", "Canada": "C", "China": "Ch", "France": "F", "Germany": "G",
    "Hong Kong": "HK", "Italy": "I", "Korea": "K", "Netherlands": "D", "Spain": "S",
    "Sweden": "Sw", "Taiwan": "Tw", "UK": "UK", "Russia": "R", "Scandinavia": "Sc",
    "Unknown": "Unk",
}  # fmt: skip
_GOOD_FLAGS = {"unl": "Unl", "proto": "Prototype", "beta": "Beta", "demo": "Demo",
               "sample": "Sample", "pirate": "Pirate", "aftermarket": "PD"}  # fmt: skip


def goodset_name(name: str, verified: bool = True) -> str:
    """A GoodTools-style name: `Super Mario Bros. (World).nes` -> `Super Mario Bros. (W) [!].nes`.

    An approximation: GoodTools names were made per ROM by hand, so they can't be derived
    exactly. Regions become codes (USA+Europe -> UE), revisions `(V1.1)`, extra languages
    `(M3)`, and verified dumps get `[!]`.
    """
    path = PurePosixPath(name)
    suffix = path.suffix if len(path.suffix) <= 5 and not path.suffix[1:].isdigit() else ""
    stem = name[: -len(suffix)] if suffix else name
    p = parse_name(stem)
    out = p.title
    if p.regions:
        codes = [_GOOD_REGIONS.get(r, r) for r in p.regions]
        if all(len(c) == 1 for c in codes):
            out += f" ({''.join(codes)})"
        else:
            out += f" ({','.join(codes)})"
    if len(p.languages) > 1:
        out += f" (M{len(p.languages)})"
    if p.revision:
        major = p.revision[0]
        out += f" (V1.{major})" if len(p.revision) == 1 else f" (V{'.'.join(map(str, p.revision))})"
    if p.disc:
        out += f" (Disc {p.disc})"
    for flag in p.flags:
        key = flag.split()[0].lower()
        if key in _GOOD_FLAGS:
            out += f" ({_GOOD_FLAGS[key]})"
    if p.bios:
        out = f"[BIOS] {out}"
    if verified and not p.unreleased:
        out += " [!]"
    return out + suffix
