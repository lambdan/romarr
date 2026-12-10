"""1G1R (one game, one ROM): keep the best version of each game.

Groups come from the DAT's parent/clone info when the romset has any (No-Intro P/C DATs),
otherwise from the title with tags stripped (Redump). Within a group each version is
ranked by: owned (optional), region priority, preferred language, no "(Alt)", latest
revision. Betas/protos/demos are skipped unless asked for; BIOS files are never part of
1G1R. All discs of the chosen version are kept.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from romarr.nointro import parse_name, title_key, without_disc

DEFAULT_REGIONS = ["USA", "World", "Europe", "Japan"]
DEFAULT_LANGUAGES = ["En"]

REGION_LANGUAGE = {
    "USA": "En", "World": "En", "Europe": "En", "UK": "En", "Australia": "En", "Canada": "En",
    "Japan": "Ja", "France": "Fr", "Germany": "De", "Spain": "Es", "Italy": "It",
    "Netherlands": "Nl", "Sweden": "Sv", "Korea": "Ko", "China": "Zh", "Brazil": "Pt",
    "Portugal": "Pt", "Russia": "Ru", "Taiwan": "Zh", "Hong Kong": "Zh",
}  # fmt: skip


@dataclass
class Prefs:
    regions: list[str] = field(default_factory=lambda: list(DEFAULT_REGIONS))
    languages: list[str] = field(default_factory=lambda: list(DEFAULT_LANGUAGES))
    include_unreleased: bool = False
    include_unlicensed: bool = True
    prefer_owned: bool = True


@dataclass(frozen=True)
class GameRow:
    id: int
    name: str
    romset_id: int
    clone_of: str | None = None
    owned: bool = False
    is_bios: bool = False


def _group_keys(games: list[GameRow]) -> dict[int, tuple]:
    by_romset: dict[int, list[GameRow]] = defaultdict(list)
    for g in games:
        by_romset[g.romset_id].append(g)
    keys: dict[int, tuple] = {}
    for romset_id, rows in by_romset.items():
        if any(g.clone_of for g in rows):
            names = {g.name: g for g in rows}
            for g in rows:
                root, seen = g, set()
                while root.clone_of and root.clone_of in names and root.name not in seen:
                    seen.add(root.name)
                    root = names[root.clone_of]
                # A clone whose parent isn't in the list still groups with its siblings.
                parent = (
                    root.clone_of if root.clone_of and root.clone_of not in names else root.name
                )
                keys[g.id] = (romset_id, "p", parent)
        else:
            for g in rows:
                keys[g.id] = (romset_id, "t", title_key(without_disc(g.name)))
    return keys


def _rank(variant: list[GameRow], prefs: Prefs) -> tuple:
    p = parse_name(variant[0].name)
    region_rank = min(
        (prefs.regions.index(r) for r in p.regions if r in prefs.regions),
        default=len(prefs.regions),
    )
    languages = p.languages or [REGION_LANGUAGE[r] for r in p.regions if r in REGION_LANGUAGE]
    lang_rank = min(
        (prefs.languages.index(lang) for lang in languages if lang in prefs.languages),
        default=len(prefs.languages),
    )
    owned = all(g.owned for g in variant)
    return (
        0 if (owned or not prefs.prefer_owned) else 1,
        region_rank,
        lang_rank,
        1 if p.has_flag("alt") else 0,
        tuple(-n for n in p.revision) or (0,),
        variant[0].name,
    )


def select_1g1r(games: Iterable[GameRow], prefs: Prefs | None = None) -> list[int]:
    """The ids of the games to keep."""
    prefs = prefs or Prefs()
    eligible = []
    for g in games:
        if g.is_bios:
            continue
        p = parse_name(g.name)
        if p.bios or (p.unreleased and not prefs.include_unreleased):
            continue
        if p.has_flag("unl") and not prefs.include_unlicensed:
            continue
        eligible.append(g)
    keys = _group_keys(eligible)
    groups: dict[tuple, dict[str, list[GameRow]]] = defaultdict(lambda: defaultdict(list))
    for g in eligible:
        groups[keys[g.id]][without_disc(g.name)].append(g)
    chosen: list[int] = []
    for variants in groups.values():
        best = min(variants.values(), key=lambda v: _rank(v, prefs))
        chosen += [g.id for g in best]
    return sorted(chosen)
