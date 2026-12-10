from romarr.oneg1r import GameRow, Prefs, select_1g1r


def rows(*names, clone_of=None, owned=(), romset=1):
    clone_of = clone_of or {}
    return [
        GameRow(i, n, romset, clone_of.get(n), n in owned) for i, n in enumerate(names, start=1)
    ]


def names_of(games, ids):
    by_id = {g.id: g.name for g in games}
    return sorted(by_id[i] for i in ids)


def test_region_priority_and_revisions_by_title():
    games = rows(
        "Alpha (Japan)",
        "Alpha (Europe)",
        "Alpha (USA)",
        "Alpha (USA) (Rev 1)",
        "Alpha (USA) (Beta)",
        "Beta Quest (Europe) (En,Fr)",
        "Beta Quest (Japan)",
    )
    picked = names_of(games, select_1g1r(games, Prefs(prefer_owned=False)))
    assert picked == ["Alpha (USA) (Rev 1)", "Beta Quest (Europe) (En,Fr)"]


def test_parent_clone_groups_and_owned_preference():
    games = rows(
        "Gamma (Japan)",
        "Gamma Plus (USA)",  # a clone with a different title
        clone_of={"Gamma Plus (USA)": "Gamma (Japan)"},
        owned={"Gamma (Japan)"},
    )
    assert names_of(games, select_1g1r(games, Prefs(prefer_owned=False))) == ["Gamma Plus (USA)"]
    assert names_of(games, select_1g1r(games, Prefs(prefer_owned=True))) == ["Gamma (Japan)"]


def test_multi_disc_variants_are_kept_whole():
    games = rows(
        "Epic (USA) (Disc 1)",
        "Epic (USA) (Disc 2)",
        "Epic (Europe) (Disc 1)",
        "Epic (Europe) (Disc 2)",
    )
    picked = names_of(games, select_1g1r(games, Prefs(prefer_owned=False)))
    assert picked == ["Epic (USA) (Disc 1)", "Epic (USA) (Disc 2)"]


def test_unreleased_only_games_and_bios():
    games = rows("Lost (USA) (Proto)", "[BIOS] Thing (World)")
    assert select_1g1r(games) == []
    assert names_of(games, select_1g1r(games, Prefs(include_unreleased=True))) == [
        "Lost (USA) (Proto)"
    ]


def test_romsets_are_grouped_separately():
    games = rows("Alpha (USA)") + rows("Alpha (Europe)", romset=2)
    games[1] = GameRow(2, "Alpha (Europe)", 2)
    assert len(select_1g1r(games)) == 2
