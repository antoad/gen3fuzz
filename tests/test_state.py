import pytest

from gen3fuzz.state import (
    BattleState,
    MajorStatus,
    MonState,
    MoveSlot,
    SideState,
)


def charizard(**kw) -> MonState:
    base = dict(
        species="CHARIZARD", level=50,
        moves=[MoveSlot("FLAMETHROWER", 15, 3), MoveSlot("SWORDS_DANCE", 30)],
        hp=120, max_hp=153,
        stats={"atk": 104, "def": 98, "spe": 120, "spa": 129, "spd": 105},
        ability="BLAZE", types=("FIRE", "FLYING"), item="LEFTOVERS",
        personality=0x12345678, ot_id=0x9ABCDEF0,
        ivs=(31, 30, 29, 28, 27, 26), ability_num=0,
    )
    base.update(kw)
    return MonState(**base)


@pytest.mark.parametrize("status", [
    MajorStatus(), MajorStatus("SLP", 3), MajorStatus("PSN"), MajorStatus("BRN"),
    MajorStatus("FRZ"), MajorStatus("PAR"), MajorStatus("TOX", 4),
])
def test_major_status_round_trip(status):
    assert MajorStatus.decode(status.encode()) == status


def test_major_status_encoding_matches_game_bits():
    assert MajorStatus("SLP", 2).encode() == 2
    assert MajorStatus("PAR").encode() == 1 << 6
    assert MajorStatus("TOX", 1).encode() == (1 << 7) | (1 << 8)


def test_mon_round_trips_through_battle_pokemon():
    mon = charizard(
        status=MajorStatus("BRN"),
        stages={"atk": 2, "def": -1, "spe": 0, "spa": 0, "spd": 0, "acc": -6, "eva": 6},
        status2=1 << 24,
    )
    bm = mon.to_battle_pokemon()
    assert bm.species == 6
    assert bm.stat_stages == [6, 8, 5, 6, 6, 6, 0, 12]
    assert bm.pp_bonuses == 3
    back = MonState.from_battle_pokemon(bm, evs=mon.evs)
    assert back == mon


def test_state_json_round_trip():
    state = BattleState(
        sides=(
            SideState(party=[charizard()]),
            SideState(party=[charizard(species="BLASTOISE", types=("WATER", "WATER"),
                                       ability="TORRENT")], side_status=1),
        ),
        weather=1,
    )
    assert BattleState.from_json(state.to_json()) == state
