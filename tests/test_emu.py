"""Emulator round trips against the ROM and golden savestate in local/.

Marked ``rom``: needs local/*.gba, local/golden.ss0 and the compiled
gen3fuzz.emu._mgba extension, so it never runs in CI. Symbols are chosen by
the ROM's own hash, so either supported revision works.
"""

from pathlib import Path

import pytest

from gen3fuzz import ids
from gen3fuzz.rom import identify
from gen3fuzz.structs import BATTLE_POKEMON_SIZE, BattlePokemon
from gen3fuzz.symbols import Symbols

pytestmark = pytest.mark.rom

LOCAL = Path(__file__).resolve().parent.parent / "local" / "emerald"
GOLDEN = LOCAL / "golden.ss0"


@pytest.fixture(scope="module")
def rom() -> Path:
    roms = sorted(LOCAL.glob("*.gba"))
    if not roms or not GOLDEN.exists():
        pytest.skip("needs an Emerald ROM and golden.ss0 in local/emerald/")
    return roms[0]


@pytest.fixture(scope="module")
def sym(rom) -> Symbols:
    revision = identify(rom).revision
    if revision is None:
        pytest.skip(f"{rom.name} is not a known clean dump")
    return Symbols.load(revision)


@pytest.fixture
def emu(rom):
    core = pytest.importorskip(
        "gen3fuzz.emu.core", reason="emu extension not built", exc_type=ImportError
    )
    with core.Emulator(rom) as e:
        yield e


def battlers(emu, sym) -> list[BattlePokemon]:
    raw = emu.read(sym.gBattleMons.address, sym.gBattleMons.size)
    count = emu.read8(sym.gBattlersCount.address)
    return [BattlePokemon.unpack(raw[i * BATTLE_POKEMON_SIZE:]) for i in range(count)]


def test_golden_state_is_a_battle_at_action_selection(emu, sym):
    sf = emu.load_state_file(GOLDEN)
    assert sf.format in ("png", "raw")
    assert emu.log() == ""
    mons = battlers(emu, sym)
    assert len(mons) == 2
    for mon in mons:
        assert 1 <= mon.level <= 100
        assert 0 < mon.hp <= mon.max_hp
        ids.species().name(mon.species)
        for move in mon.moves:
            ids.moves().name(move)
    main = emu.read32(sym.gBattleMainFunc.address) & ~1
    assert sym.lookup(main)[0].name == "HandleTurnActionSelectionState"
    assert emu.read8(sym.gBattleOutcome.address) == 0


def test_state_round_trip(emu):
    sf = emu.load_state_file(GOLDEN)
    assert emu.save_state() == emu.save_state()
    emu.load_state(sf.state)
    before = emu.ram_hash()
    emu.load_state(emu.save_state())
    assert emu.ram_hash() == before


def test_memory_write_read(emu, sym):
    emu.load_state_file(GOLDEN)
    addr = sym.gRngValue.address
    emu.write32(addr, 0x12345678)
    assert emu.read32(addr) == 0x12345678
    emu.write(addr, b"\x01\x02\x03\x04")
    assert emu.read(addr, 4) == b"\x01\x02\x03\x04"
    assert emu.read16(addr) == 0x0201


def test_frames_advance_rng(emu, sym):
    emu.load_state_file(GOLDEN)
    before = emu.read32(sym.gRngValue.address)
    emu.run_frames(60)
    assert emu.read32(sym.gRngValue.address) != before


def test_replay_is_deterministic(emu, rom):
    from gen3fuzz.emu.core import Emulator

    sf = emu.load_state_file(GOLDEN)
    hashes = []
    for _ in range(3):
        emu.load_state(sf.state)
        emu.run_frames(300)
        hashes.append(emu.ram_hash())
    with Emulator(rom) as other:
        other.load_state(sf.state)
        other.run_frames(300)
        hashes.append(other.ram_hash())
    assert len(set(hashes)) == 1
