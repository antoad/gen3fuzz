"""Breakpoints and the Random() tracer (marked ``rom``)."""

from pathlib import Path

import pytest

from gen3fuzz.state import MoveSlot

pytestmark = pytest.mark.rom

LOCAL = Path(__file__).resolve().parent.parent / "local" / "emerald"
GOLDEN = LOCAL / "golden.ss0"


@pytest.fixture(scope="module")
def turn():
    roms = sorted(LOCAL.glob("*.gba"))
    if not roms or not GOLDEN.exists():
        pytest.skip("needs an Emerald ROM and golden.ss0 in local/emerald/")
    battle = pytest.importorskip(
        "gen3fuzz.emu.battle", reason="emu extension not built", exc_type=ImportError
    )
    with battle.GameTurn(roms[0]) as t:
        t.load(GOLDEN)
        t.golden = t.emu.save_state()
        state = t.read_state()
        for side in state.sides:
            side.party[0].moves = [MoveSlot("TACKLE", 35)]
            side.party[0].hp = side.party[0].max_hp
        t.tackle_state = state
        yield t


def start(turn, seed):
    turn.emu.load_state(turn.golden)
    turn.inject(turn.tackle_state)
    turn.seed(seed)


def test_breakpoint_hits_before_instruction(turn):
    start(turn, 1)
    random = turn.sym["Random"].address
    hits = []
    turn.emu.set_breakpoint(random, lambda emu, pc: hits.append((pc, emu.reg(14), emu.reg(16))))
    try:
        turn.emu.run_frame()
    finally:
        turn.emu.clear_breakpoints()
    assert hits
    pc, lr, cpsr = hits[0]
    assert pc == random
    assert cpsr & 0x20  # Thumb state
    assert turn.sym.lookup(lr & ~1) is not None


def test_tracing_does_not_change_the_turn(turn):
    from gen3fuzz.emu.rngtrace import RngTracer

    start(turn, 5)
    plain = turn.run_turn()
    plain_ram = turn.emu.ram_hash()
    start(turn, 5)
    with RngTracer(turn) as trace:
        traced = turn.run_turn()
    assert traced == plain
    assert turn.emu.ram_hash() == plain_ram
    assert trace.verified is True
    # Each call's state is the previous call's successor, except across
    # writes we made (none during the turn).
    for a, b in zip(trace.calls, trace.calls[1:]):
        assert b.state_before == a.state_after


def test_battle_rng_callers(turn):
    from gen3fuzz.emu.rngtrace import RngTracer

    start(turn, 0)
    with RngTracer(turn) as trace:
        turn.run_turn()
    battle = [c.function for c in trace.calls if not c.function.startswith("VBlank")]
    for name in ("Cmd_accuracycheck", "Cmd_critcalc", "Cmd_adjustnormaldamage"):
        assert battle.count(name) == 2, name  # both mons hit with Tackle on seed 0
