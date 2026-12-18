"""Showdown engine round trips. Skip unless Node and adapters/showdown/node_modules exist."""

import pytest

from gen3fuzz.showdown import ENGINE, ShowdownEngine, find_node
from gen3fuzz.state import BattleState, MonState, MoveSlot, SideState

pytestmark = pytest.mark.skipif(
    find_node() is None or not (ENGINE.parent / "node_modules" / "pokemon-showdown").exists(),
    reason="needs node and `npm ci` in adapters/showdown",
)


def mon(species, level, hp, stats, types, ability, personality, ivs, evs=(0,) * 6):
    return MonState(
        species=species, level=level, moves=[MoveSlot("TACKLE", 35)], hp=hp, max_hp=hp,
        stats=stats, ability=ability, types=types, personality=personality, ivs=ivs, evs=evs,
    )


# The golden savestate's battlers, with only Tackle.
STATE = BattleState(sides=(
    SideState(party=[mon("SQUIRTLE", 6, 21, {"atk": 12, "def": 14, "spe": 10, "spa": 13, "spd": 11},
                         ("WATER", "WATER"), "TORRENT", 19, (6, 26, 27, 13, 18, 7), (0, 0, 0, 0, 1, 0))]),
    SideState(party=[mon("PIDGEY", 9, 26, {"atk": 13, "def": 12, "spe": 15, "spa": 11, "spd": 11},
                         ("NORMAL", "FLYING"), "KEEN_EYE", 24, (6,) * 6)]),
))


@pytest.fixture(scope="module")
def sd():
    with ShowdownEngine() as engine:
        yield engine


def test_version(sd):
    assert sd.version == "0.11.11"


def test_same_seed_replays(sd):
    a, b = sd.run_turn(STATE, 7), sd.run_turn(STATE, 7)
    assert a.log == b.log
    assert a.state == b.state


def test_tackle_damage_in_gen3_range(sd):
    seen = set()
    for seed in range(200):
        r = sd.run_turn(STATE, seed)
        squirtle, pidgey = (r.state.sides[i].party[0] for i in (0, 1))
        lost = (21 - squirtle.hp, 26 - pidgey.hp)
        assert lost[0] in {0, 5, 6, 7, 12, 13, 14, 15}
        assert lost[1] in {0, 3, 4, 6, 7, 8}
        assert squirtle.stats == STATE.sides[0].party[0].stats
        seen.add(lost)
    assert len(seen) > 3


def test_overrides_apply(sd):
    import copy

    state = copy.deepcopy(STATE)
    state.sides[1].party[0].hp = 1
    r = sd.run_turn(state, 0)
    assert r.state.sides[1].party[0].hp in (0, 1)
    if r.state.sides[1].party[0].hp == 0:
        assert r.ended and r.winner == "p1"


@pytest.mark.parametrize("name", [c.name for c in __import__("gen3fuzz.cases.m1", fromlist=["CASES"]).CASES])
def test_m1_case_runs_in_showdown(sd, name):
    from gen3fuzz.cases.m1 import BY_NAME

    state = BY_NAME[name].build()
    result = sd.run_turn(state, 3)
    assert result.state.sides[0].party[0].hp <= state.sides[0].party[0].max_hp


@pytest.mark.parametrize("bit", [0, 1])
def test_speed_tie_follows_the_game_bit(sd, bit):
    """GetWhoStrikesFirst swaps a tied pair when Random() & 1 is set."""
    from gen3fuzz.cases.m1 import battle
    from gen3fuzz.cases.m1 import mon as case_mon

    state = battle(case_mon("SNORLAX", "TACKLE", item="LEFTOVERS", hp=150),
                   case_mon("MEOWTH", "TACKLE", item="LEFTOVERS", hp=150))
    script = [{"label": "turn_order", "raw": 0x1234 | bit}, {"label": "endturn_order", "raw": 0x5678 | bit}]
    res = sd.run_turn(state, 1, script=script)
    draws = [(d["label"], d["scripted"]) for d in res.raw["draws"] if not d["noop"]]
    assert ("turn_order", True) in draws and ("endturn_order", True) in draws
    assert not any(label.startswith(("speed_tie", "unknown")) for label, _ in draws)
    assert res.raw["unused"] == []
    movers = [line.split("|")[2][:3] for line in res.log if line.startswith("|move|")]
    healed = [line.split("|")[2][:3] for line in res.log if line.startswith("|-heal|")]
    first = ["p1a", "p2a"][bit]
    assert movers[0] == first and healed[0] == first


@pytest.mark.parametrize("hits", [2, 3, 4, 5])
def test_multihit_takes_the_game_hit_count(sd, hits):
    from gen3fuzz.cases.m1 import battle
    from gen3fuzz.cases.m1 import mon as case_mon

    state = battle(case_mon("RATTATA", "FURY_ATTACK", spe=150, stats={"atk": 30}),
                   case_mon("SNORLAX", "SPLASH", hp=400, max_hp=400))
    res = sd.run_turn(state, 1, script=[{"label": "accuracy", "raw": 0}, {"label": "multihit", "raw": hits}])
    assert any(d["label"] == "multihit" and d["scripted"] for d in res.raw["draws"])
    assert f"|-hitcount|p2a: Snorlax|{hits}" in res.log


def test_max_pp_follows_pp_ups(sd):
    """Showdown's sets carry 3 PP Ups; a Leppa Berry must refill to the game's max PP."""
    import copy

    state = copy.deepcopy(STATE)
    squirtle = state.sides[0].party[0]
    squirtle.moves = [MoveSlot("HYDRO_PUMP", 1)]
    squirtle.item = "LEPPA_BERRY"
    for seed in range(5):
        r = sd.run_turn(state, seed)
        assert r.state.sides[0].party[0].moves[0].pp == 5  # Hydro Pump: 5 PP, no PP Ups


def test_setup_abilities_leave_items(sd):
    """Intimidate at battle setup must not use up the foe's White Herb."""
    import copy

    for user, holder in ((0, 1), (1, 0)):  # the faster battler's switch-in is the one that fires
        state = copy.deepcopy(STATE)
        state.sides[user].party[0].ability = "INTIMIDATE"
        state.sides[holder].party[0].item = "WHITE_HERB"
        r = sd.run_turn(state, 0)
        assert r.state.sides[holder].party[0].item == "WHITE_HERB"
        assert r.state.sides[holder].party[0].stages["atk"] == 0
