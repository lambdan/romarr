"""Queries over games shared by the romset, game and search APIs."""

import re
from enum import StrEnum

from sqlalchemy import Select, and_, func, select

from romarr.models import DatStatus, Game, Rom


class GameFilter(StrEnum):
    ALL = "all"  # everything currently in the DAT
    OWNED = "owned"
    MISSING = "missing"  # wanted but not owned
    UNWANTED = "unwanted"
    REMOVED = "removed"  # no longer in the DAT
    BIOS = "bios"


def _like(word: str) -> str:
    return "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def name_matches(query: str):
    """Every word must appear in the name (case-insensitive). Uses the trigram index."""
    words = [w for w in query.split() if w]
    return and_(*(Game.name.ilike(_like(w), escape="\\") for w in words)) if words else None


def apply_filter(stmt: Select, game_filter: GameFilter) -> Select:
    present = Game.dat_status == DatStatus.PRESENT
    match game_filter:
        case GameFilter.ALL:
            return stmt.where(present)
        case GameFilter.OWNED:
            return stmt.where(Game.owned)
        case GameFilter.MISSING:
            return stmt.where(present, Game.countable, Game.wanted, ~Game.owned)
        case GameFilter.UNWANTED:
            return stmt.where(present, ~Game.wanted)
        case GameFilter.REMOVED:
            return stmt.where(Game.dat_status == DatStatus.REMOVED)
        case GameFilter.BIOS:
            return stmt.where(present, Game.is_bios)
    return stmt


_HEX = re.compile(r"^[0-9a-fA-F]+$")


def checksum_matches(query: str):
    """If the query looks like a CRC32/MD5/SHA-1/SHA-256, a condition on Rom; else None."""
    q = query.strip().lower()
    if not _HEX.match(q):
        return None
    column = {8: Rom.crc32, 32: Rom.md5, 40: Rom.sha1, 64: Rom.sha256}.get(len(q))
    return column == q if column is not None else None


def counts_query():
    """Per-romset counts: total (in DAT, countable), wanted, owned, missing, unwanted, ..."""
    present = Game.dat_status == DatStatus.PRESENT
    counted = and_(present, Game.countable)
    return select(
        Game.romset_id,
        func.count().filter(counted).label("total"),
        func.count().filter(counted, Game.wanted).label("wanted"),
        func.count().filter(counted, Game.wanted, Game.owned).label("owned"),
        func.count().filter(counted, Game.wanted, ~Game.owned).label("missing"),
        func.count().filter(present, ~Game.wanted).label("unwanted"),
        func.count().filter(Game.dat_status == DatStatus.REMOVED).label("removed"),
        func.count().filter(present, Game.is_bios).label("bios"),
        func.count().filter(Game.owned).label("owned_any"),
    ).group_by(Game.romset_id)
