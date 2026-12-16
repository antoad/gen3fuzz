import pytest

from gen3fuzz.rom import parse_header, require_revision


def fake_rom(code: bytes = b"BPRE", version: int = 1) -> bytes:
    data = bytearray(0x200)
    data[0xA0:0xAC] = b"POKEMON FIRE"
    data[0xAC:0xB0] = code
    data[0xBC] = version
    return bytes(data)


def test_parse_header():
    info = parse_header(fake_rom())
    assert info.title == "POKEMON FIRE"
    assert info.game_code == "BPRE"
    assert info.version == 1
    assert info.revision is None  # not a clean dump hash


def test_require_revision_rejects_unknown(tmp_path):
    rom = tmp_path / "x.gba"
    rom.write_bytes(fake_rom())
    with pytest.raises(ValueError, match="expected firered_rev1"):
        require_revision(rom)
