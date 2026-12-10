"""Made-up DATs for tests. Names and checksums are invented."""


def h(n: int, length: int) -> str:
    """A fake checksum of the given hex length."""
    return f"{n:0{length}x}"[-length:]


def rom(name: str, n: int, size: int = 1024, status: str | None = None) -> str:
    extra = f' status="{status}"' if status else ""
    return (
        f'<rom name="{name}" size="{size}" crc="{h(n, 8)}" md5="{h(n, 32)}" '
        f'sha1="{h(n, 40)}"{extra}/>'
    )


def logiqx(name: str, games: list[str], version: str = "20260101-000000") -> bytes:
    return f"""<?xml version="1.0"?>
<datafile>
  <header>
    <name>{name}</name>
    <description>{name}</description>
    <version>{version}</version>
    <author>tester</author>
    <homepage>No-Intro</homepage>
    <url>https://www.no-intro.org</url>
  </header>
  {"".join(games)}
</datafile>""".encode()


def game(name: str, *roms: str, cloneof: str | None = None, extra: str = "") -> str:
    attrs = f' cloneof="{cloneof}"' if cloneof else ""
    return (
        f'<game name="{name}"{attrs}{extra}><description>{name}</description>{"".join(roms)}</game>'
    )


GBA = "Nintendo - Game Boy Advance"

GBA_V1 = logiqx(
    GBA,
    [
        game("Alpha Quest (USA)", rom("Alpha Quest (USA).gba", 1)),
        game(
            "Alpha Quest (Europe)", rom("Alpha Quest (Europe).gba", 2), cloneof="Alpha Quest (USA)"
        ),
        game("Beta Racer (Japan)", rom("Beta Racer (Japan).gba", 3)),
        game("Gamma Soccer 2026 (World)", rom("Gamma Soccer 2026 (World).gba", 4)),
        game("Gamma Soccer 2027 (World)", rom("Gamma Soccer 2027 (World).gba", 5)),
        game(
            "Lost Prototype (USA) (Proto)",
            '<rom name="Lost Prototype (USA) (Proto).gba" status="nodump"/>',
        ),
        game(
            "[BIOS] Game Boy Advance (World)", rom("gba_bios.bin", 6, 16384), extra=' isbios="yes"'
        ),
    ],
)

# v2: Beta Racer renamed (same checksum), Gamma Soccer 2026 removed, Delta added,
# Alpha Quest (Europe) got a new revision checksum.
GBA_V2 = logiqx(
    GBA,
    [
        game("Alpha Quest (USA)", rom("Alpha Quest (USA).gba", 1)),
        game(
            "Alpha Quest (Europe)", rom("Alpha Quest (Europe).gba", 22), cloneof="Alpha Quest (USA)"
        ),
        game("Beta Racer (Japan) (En)", rom("Beta Racer (Japan) (En).gba", 3)),
        game("Gamma Soccer 2027 (World)", rom("Gamma Soccer 2027 (World).gba", 5)),
        game("Delta Puzzle (USA)", rom("Delta Puzzle (USA).gba", 7)),
        game(
            "Lost Prototype (USA) (Proto)",
            '<rom name="Lost Prototype (USA) (Proto).gba" status="nodump"/>',
        ),
        game(
            "[BIOS] Game Boy Advance (World)", rom("gba_bios.bin", 6, 16384), extra=' isbios="yes"'
        ),
    ],
    version="20260201-000000",
)

PSX_CMP = f"""clrmamepro (
	name "Sony - PlayStation"
	description "Sony - PlayStation"
	version "2026-01-01"
	homepage "redump.org"
)

game (
	name "Epsilon Racing (USA)"
	description "Epsilon Racing (USA)"
	rom ( name "Epsilon Racing (USA).cue" size 100 crc {h(11, 8)} md5 {h(11, 32)} sha1 {h(11, 40)} )
	rom ( name "Epsilon Racing (USA) (Track 1).bin" size 700000000 crc {h(12, 8)} md5 {h(12, 32)} sha1 {h(12, 40)} )
	rom ( name "Epsilon Racing (USA) (Track 2).bin" size 1000000 crc {h(13, 8)} md5 {h(13, 32)} sha1 {h(13, 40)} )
)

game (
	name "Zeta Story (Japan) (Disc 1)"
	description "Zeta Story (Japan) (Disc 1)"
	rom ( name "Zeta Story (Japan) (Disc 1).cue" size 90 crc {h(14, 8)} sha1 {h(14, 40)} )
	rom ( name "Zeta Story (Japan) (Disc 1).bin" size 600000000 crc {h(15, 8)} sha1 {h(15, 40)} )
)
""".encode()
