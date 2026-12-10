import pytest
from samples import GBA, GBA_V1, PSX_CMP, h

from romarr.dats.parser import DatParseError, detect_source, parse_dat, system_name


def test_logiqx():
    dat = parse_dat(GBA_V1)
    assert dat.header.name == GBA
    assert dat.header.version == "20260101-000000"
    assert detect_source(dat.header) == "No-Intro"
    names = [g.name for g in dat.games]
    assert names[0] == "Alpha Quest (USA)" and len(names) == 7

    europe = dat.games[1]
    assert europe.clone_of == "Alpha Quest (USA)"
    rom = europe.roms[0]
    assert (rom.size, rom.crc32, rom.sha1) == (1024, h(2, 8), h(2, 40))

    proto = next(g for g in dat.games if "Proto" in g.name)
    assert proto.roms[0].status == "nodump"
    bios = next(g for g in dat.games if g.name.startswith("[BIOS]"))
    assert bios.is_bios


def test_logiqx_clone_ids():
    data = b"""<?xml version="1.0"?><datafile><header><name>X - Y</name></header>
    <game name="Parent (USA)" id="0001"><rom name="a" size="1" crc="00000001"/></game>
    <game name="Clone (Europe)" id="0002" cloneofid="0001"><rom name="b" size="1" crc="00000002"/></game>
    </datafile>"""
    dat = parse_dat(data)
    assert dat.games[1].clone_of == "Parent (USA)"


def test_clrmamepro():
    dat = parse_dat(PSX_CMP)
    assert dat.header.name == "Sony - PlayStation"
    assert detect_source(dat.header) == "Redump"
    first = dat.games[0]
    assert first.name == "Epsilon Racing (USA)"
    assert [r.name for r in first.roms] == [
        "Epsilon Racing (USA).cue",
        "Epsilon Racing (USA) (Track 1).bin",
        "Epsilon Racing (USA) (Track 2).bin",
    ]
    assert first.roms[1].size == 700000000
    assert dat.games[1].roms[0].md5 is None


def test_rejects_garbage():
    with pytest.raises(DatParseError):
        parse_dat(b"hello world")
    with pytest.raises(DatParseError):
        parse_dat(b"<datafile><game name='x'></game></datafile>")  # no header name
    with pytest.raises(DatParseError):
        parse_dat(b"<datafile><header><name>x</name></header><game")  # truncated


def test_rejects_entity_expansion():
    bomb = b"""<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]>
    <datafile><header><name>&b;</name></header></datafile>"""
    with pytest.raises(DatParseError):
        parse_dat(bomb)


def test_system_name():
    assert system_name("Nintendo - Game Boy Advance (e-Reader)") == "Nintendo - Game Boy Advance"
    assert system_name("Nintendo - Nintendo Entertainment System (Headered)") == (
        "Nintendo - Nintendo Entertainment System"
    )
    assert system_name("Sony - PlayStation") == "Sony - PlayStation"
