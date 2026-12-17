import pytest

from gen3fuzz.structs import BATTLE_POKEMON_SIZE, POKEMON_SIZE
from gen3fuzz.symbols import Symbols

SAMPLE = """\
02023be4 g 00000160 gBattleMons
03005000 g 00000004 gRngValue
08044edc g 00000020 Random
08044edc l 00000000 $t
08044efc g 00000010 Random2
"""


def test_parse_and_attribute_access():
    sym = Symbols.parse(SAMPLE)
    assert sym.gBattleMons.address == 0x02023BE4
    assert sym["gRngValue"].size == 4
    assert "Random" in sym
    with pytest.raises(AttributeError):
        sym.gNotAThing


def test_lookup_resolves_thumb_return_address():
    sym = Symbols.parse(SAMPLE)
    s, off = sym.lookup(0x08044EDC + 0x0A + 1)  # LR has the Thumb bit set
    assert (s.name, off) == ("Random", 0x0A)
    s, off = sym.lookup(0x02023BE4 + BATTLE_POKEMON_SIZE)
    assert (s.name, off) == ("gBattleMons", BATTLE_POKEMON_SIZE)
    assert sym.lookup(0x01000000) is None


@pytest.mark.decomp
def test_emerald_known_addresses():
    sym = Symbols.load()
    assert sym.gBattleMons.address == 0x02024084
    assert sym.gBattleMons.size == 4 * BATTLE_POKEMON_SIZE
    assert sym.gPlayerParty.size == 6 * POKEMON_SIZE
    assert sym.gEnemyParty.size == 6 * POKEMON_SIZE
    assert sym.gRngValue.address == 0x03005D80
    assert sym.Random.address == 0x0806F5CC
    for name in (
        "gBattleMainFunc", "gBattleOutcome", "gBattlescriptCurrInstr",
        "gChosenActionByBattler", "gSideStatuses", "gStatuses3",
        "gDisableStructs", "gBattleWeather",
    ):
        assert name in sym, name
