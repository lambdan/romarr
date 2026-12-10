"""Folder conventions of export targets."""

# Analogue Pocket openFPGA: Assets/<platform id>/common/. Matched as substrings of the
# system name (No-Intro names), most specific first.
POCKET_PLATFORMS: list[tuple[str, str]] = [
    ("Game Boy Advance", "gba"),
    ("Game Boy Color", "gbc"),
    ("Game Boy", "gb"),
    ("Super Nintendo Entertainment System", "snes"),
    ("Nintendo Entertainment System", "nes"),
    ("Mega Drive - Genesis", "genesis"),
    ("Master System", "sms"),
    ("Game Gear", "gg"),
    ("SG-1000", "sg1000"),
    ("PC Engine", "pce"),
    ("Neo Geo Pocket Color", "ngpc"),
    ("Neo Geo Pocket", "ngp"),
    ("Lynx", "lynx"),
    ("Atari 2600", "2600"),
    ("Atari - 2600", "2600"),
    ("Atari 7800", "7800"),
    ("Atari - 7800", "7800"),
    ("ColecoVision", "coleco"),
    ("Supervision", "supervision"),
    ("WonderSwan", "wonderswan"),
    ("Pokemon Mini", "poke_mini"),
    ("Intellivision", "intv"),
    ("Odyssey", "odyssey2"),
    ("Vectrex", "vectrex"),
    ("Channel F", "channel_f"),
    ("Arduboy", "arduboy"),
]


def pocket_platform(system_name: str) -> str | None:
    lower = system_name.lower()
    return next((pid for key, pid in POCKET_PLATFORMS if key.lower() in lower), None)


# libretro's System.dat (libretro-database) lists each system's BIOS files with the names
# RetroArch expects in its system folder. Imported as a romset, its DAT name is "System".
LIBRETRO_SYSTEM_DAT = "System"
