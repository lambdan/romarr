from romarr.naming import MAX_NAME_BYTES, sanitize_filename, unique_name


def test_no_intro_names_are_unchanged():
    for name in [
        "Super Mario World (USA).sfc",
        "Pokemon - Emerald Version (USA, Europe).gba",
        "Tom & Jerry (USA) (Rev 1).gb",
        "WarioWare, Inc. - Mega Microgame$! (USA).gba",
    ]:
        assert sanitize_filename(name) == name


def test_forbidden_characters():
    assert sanitize_filename("Title: Subtitle") == "Title - Subtitle"
    assert sanitize_filename('a/b\\c?d*e"f<g>h|i') == "a_b_c_d_e_f_g_h_i"
    assert sanitize_filename("trailing dots...") == "trailing dots"
    assert sanitize_filename("  ") == "_"
    assert sanitize_filename("..") == "_"


def test_reserved_windows_names():
    assert sanitize_filename("CON") == "_CON"
    assert sanitize_filename("nul.txt") == "_nul.txt"
    assert sanitize_filename("Console") == "Console"


def test_long_names_keep_extension():
    name = "あ" * 200 + ".gba"
    out = sanitize_filename(name)
    assert len(out.encode()) <= MAX_NAME_BYTES
    assert out.endswith(".gba")


def test_unique_name_is_case_insensitive():
    assert unique_name("Retro", set()) == "Retro"
    assert unique_name("Retro", {"retro"}) == "Retro (2)"
    assert unique_name("Retro", {"Retro", "Retro (2)"}) == "Retro (3)"
