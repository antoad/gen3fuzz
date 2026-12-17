"""One-turn runs in the emulator from local/golden.ss0 (marked ``rom``).

The golden state is a turn start against a single opponent. Each test gives
both sides only Tackle, so the opponent's AI has one choice.
"""

import copy
from pathlib import Path

import pytest

from gen3fuzz import ids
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
            mon = side.party[0]
            mon.moves = [MoveSlot("TACKLE", 35)]
            mon.hp = mon.max_hp
        t.tackle_state = state
        yield t


def run(turn, seed, state=None):
    turn.emu.load_state(turn.golden)
    turn.inject(state or turn.tackle_state)
    turn.seed(seed)
    return turn.run_turn(player_move_slot=0)


def test_inject_round_trips(turn):
    turn.emu.load_state(turn.golden)
    turn.inject(turn.tackle_state)
    assert turn.read_state() == turn.tackle_state
    for side in (0, 1):
        party = turn.read_party(side, 0)  # checksum verified on unpack
        assert party.moves[0] == ids.moves()["TACKLE"]


def test_turn_ends_at_next_action_selection(turn):
    result = run(turn, 0)
    assert result.outcome == 0
    assert result.main_funcs[0] == "HandleTurnActionSelectionState"
    assert "RunTurnActionsFunctions" in result.main_funcs
    assert turn.main_func() == "HandleTurnActionSelectionState"
    assert turn.controller_func(0) == "HandleInputChooseAction"
    for side in (0, 1):
        before = turn.tackle_state.sides[side].party[0]
        after = result.state.sides[side].party[0]
        assert after.hp <= before.hp
        assert after.moves[0].pp in (34, 35)  # 35 if it never got to move


def test_same_seed_replays_identically(turn):
    results, hashes = [], []
    for _ in range(3):
        results.append(run(turn, 7))
        hashes.append(turn.emu.ram_hash())
    assert len(set(hashes)) == 1
    assert all(r == results[0] for r in results)


def test_seed_changes_outcomes(turn):
    hp_lost = {
        tuple(turn.tackle_state.sides[s].party[0].hp - run(turn, seed).state.sides[s].party[0].hp
              for s in (0, 1))
        for seed in range(16)
    }
    assert len(hp_lost) > 1


def test_faint_ends_battle(turn):
    state = copy.deepcopy(turn.tackle_state)
    state.sides[1].party[0].hp = 1
    result = run(turn, 0, state)
    assert result.outcome == ids.game()["battle_outcome"]["WON"]
    assert result.state.sides[1].party[0].hp == 0


def test_injected_player_mon_obeys(turn):
    """A level 50 mon from another trainer would disobey; inject keeps the save's OT."""
    from gen3fuzz.cases.m1 import BY_NAME

    state = BY_NAME["tackle"].build()
    state.sides[0].party[0].ot_id = 0xDEADBEEF
    for seed in range(5):
        result = run(turn, seed, state)
        assert result.state.sides[0].party[0].moves[0].pp == 9  # used Tackle
        assert result.state.sides[0].party[0].status.kind is None


@pytest.mark.parametrize("name", [
    "tackle", "thunder_wave", "sleep_powder", "toxic_tick", "focus_energy", "explosion",
])
def test_m1_case_runs(turn, name):
    from gen3fuzz.cases.m1 import BY_NAME

    state = BY_NAME[name].build()
    result = run(turn, 1, state)
    if name == "explosion":
        assert result.outcome == ids.game()["battle_outcome"]["WON"]
        assert result.state.sides[1].party[0].hp == 0
    else:
        assert result.outcome == 0
