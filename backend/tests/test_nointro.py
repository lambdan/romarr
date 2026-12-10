from romarr.nointro import goodset_name, parse_name, title_key, without_disc


def test_parse_regions_languages_revision():
    p = parse_name("Legend of Zelda, The - A Link to the Past (USA, Europe) (En,Fr,De) (Rev 1)")
    assert p.title == "Legend of Zelda, The - A Link to the Past"
    assert p.regions == ["USA", "Europe"]
    assert p.languages == ["En", "Fr", "De"]
    assert p.revision == (1,)
    assert not p.unreleased


def test_parse_flags_and_discs():
    p = parse_name("Some Game (Japan) (Beta 2) (Unl)")
    assert p.unreleased and p.has_flag("unl") and p.regions == ["Japan"]
    assert parse_name("Final Fantasy VII (USA) (Disc 2)").disc == 2
    assert parse_name("Game (USA) (v1.1)").revision == (1, 1)
    assert parse_name("Game (USA) (Rev A)").revision == (1,)
    assert parse_name("[BIOS] Game Boy Advance (World)").bios


def test_keys():
    assert without_disc("Final Fantasy VII (USA) (Disc 2)") == "Final Fantasy VII (USA)"
    assert title_key("Pokemon - Red Version (USA, Europe)") == title_key(
        "Pokemon - Red Version (Japan)"
    )


def test_goodset_names():
    assert goodset_name("Super Mario Bros. (World).nes") == "Super Mario Bros. (W) [!].nes"
    assert goodset_name("Game (USA, Europe) (Rev 1).gba") == "Game (UE) (V1.1) [!].gba"
    assert goodset_name("Game (Europe) (En,Fr,De).gba") == "Game (E) (M3) [!].gba"
    assert goodset_name("Game (USA) (Proto).gba") == "Game (U) (Prototype).gba"
    assert goodset_name("Final Fantasy VII (USA) (Disc 1)") == "Final Fantasy VII (U) (Disc 1) [!]"
