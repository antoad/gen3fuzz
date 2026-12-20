"""M3 fuzzing: mutator, coverage, runner and diff helpers."""

import random
from pathlib import Path

import pytest

from gen3fuzz.fuzz.diff import end_diff, log_features, to_script
from gen3fuzz.rngevents import RngEvent
from gen3fuzz.state import BattleState, MonState, MoveSlot, SideState

LOCAL = Path(__file__).resolve().parent.parent / "local" / "emerald"


def mon(hp, ability="STATIC", item="NONE"):
    return MonState(species="PIKACHU", level=50, moves=[MoveSlot("TACKLE", 10)], hp=hp, max_hp=100,
                    stats={"atk": 1, "def": 1, "spe": 1, "spa": 1, "spd": 1}, ability=ability,
                    types=("ELECTRIC", "ELECTRIC"), item=item)


def state(a, b):
    return BattleState(sides=(SideState(party=[a]), SideState(party=[b])))


def test_end_diff_fainted_compares_hp_only():
    g = state(mon(0, ability="NONE"), mon(50))
    s = state(mon(0, ability="STATIC"), mon(50))
    assert end_diff(g, s) == []
    s2 = state(mon(1, ability="STATIC"), mon(50))
    assert [k for k, *_ in end_diff(g, s2)] == ["P.hp", "P.ability"]


def test_log_features():
    log = ["|move|p1a: X|Tackle|p2a: Y", "|-damage|p2a: Y|50/100", "|-status|p1a: X|par|[from] ability: Static",
           "|-enditem|p2a: Y|Sitrus Berry|[eat]", "|turn|2"]
    assert log_features(log) == {("log", "move", ""), ("log", "-damage", ""), ("log", "-status", "Static"),
                                 ("log", "-enditem", "Sitrus Berry")}


def test_to_script_names_attacker_and_move_for_move_draws():
    ev = [RngEvent("accuracy", 1, "", 7, "", 33), RngEvent("turn_number", 0, "", 9, "", 0)]
    assert to_script(ev) == [{"label": "accuracy", "raw": 7, "battler": 1, "move": "tackle"},
                             {"label": "turn_number", "raw": 9}]


@pytest.fixture(scope="module")
def rom():
    roms = sorted(LOCAL.glob("*.gba"))
    if not roms or not (LOCAL / "golden.ss0").exists():
        pytest.skip("needs an Emerald ROM and golden.ss0 in local/emerald/")
    return roms[0]


@pytest.fixture(scope="module")
def data(rom):
    from gen3fuzz.fuzz.gamedata import GameData
    return GameData.load(rom)


@pytest.mark.rom
def test_gamedata(data):
    assert len(data.species) == 386 and data.species["SHEDINJA"].abilities == ("WONDER_GUARD",)
    assert data.moves["EMBER"].chance == 10 and data.moves["QUICK_ATTACK"].priority == 1
    assert data.items["LEFTOVERS"].hold_effect == "LEFTOVERS"


@pytest.mark.rom
def test_calc_stats_matches_the_game(rom, data):
    battle = pytest.importorskip("gen3fuzz.emu.battle", reason="emu extension not built", exc_type=ImportError)
    from gen3fuzz.fuzz.mutate import calc_stats

    with battle.GameTurn(rom) as t:
        t.load(LOCAL / "golden.ss0")
        for side in (0, 1):
            p = t.read_party(side, 0)
            m = t.read_state().sides[side].party[0]
            sp = data.species[m.species]
            ivs = tuple(p.ivs) if hasattr(p, "ivs") else m.ivs
            hp, stats = calc_stats(sp, m.level, ivs, tuple(p.evs), p.personality % 25)
            assert (hp, stats) == (m.max_hp, m.stats)


@pytest.mark.rom
def test_mutator_keeps_states_representable(data):
    from gen3fuzz.fuzz.mutate import EXCLUDED_EFFECTS, PLAYER_LEVEL, Mutator, effective_speed

    m = Mutator(data, random.Random(3))
    s = m.random_state()
    ties = 0
    for _ in range(300):
        s, ops = m.mutate(s)
        a, b = (side.party[0] for side in s.sides)
        assert a.level == PLAYER_LEVEL
        ties += effective_speed(a) == effective_speed(b)
        for x in (a, b):
            assert 1 <= x.hp <= x.max_hp and x.moves[0].pp >= 1
            assert data.moves[x.moves[0].move].effect not in EXCLUDED_EFFECTS
        BattleState.from_json(s.to_json())
    assert ties > 0


@pytest.mark.rom
def test_runner_and_coverage_on_a_case(rom):
    battle = pytest.importorskip("gen3fuzz.emu.battle", reason="emu extension not built", exc_type=ImportError)
    from gen3fuzz.cases.m1 import BY_NAME
    from gen3fuzz.emu.coverage import ScriptCoverage
    from gen3fuzz.fuzz.diff import Runner
    from gen3fuzz.rngevents import EventMapper
    from gen3fuzz.showdown import ShowdownEngine

    try:
        sd = ShowdownEngine()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no node/showdown: {e}")
    with battle.GameTurn(rom) as t, sd:
        t.load(LOCAL / "golden.ss0")
        cov = ScriptCoverage(t.sym, t.emu.read)
        runner = Runner(t, t.emu.save_state(), EventMapper(t.sym, t.emu.read), cov, sd)
        r = runner.run(BY_NAME["tackle"].build(), 1)
        assert r.outcome == "ok", r.problems
        assert "Cmd_accuracycheck" in r.commands and ("label", "damage_roll") in r.features
        # A recharge turn ends at the turn counter, not after the forced next turn.
        s = BY_NAME["tackle"].build()
        s.sides[0].party[0].moves = [MoveSlot("HYPER_BEAM", 5)]
        r = runner.run(s, 2)
        assert [e[0] for e in r.game_events].count("turn_number") == 1


def test_showdown_speed_rounds_where_the_game_truncates():
    from gen3fuzz.fuzz.diff import showdown_speed
    from gen3fuzz.fuzz.mutate import effective_speed
    from gen3fuzz.state import MajorStatus, MonState, MoveSlot

    def m(spe, item="NONE", par=True):
        return MonState(species="SNORLAX", level=100, moves=[MoveSlot("TACKLE", 35)], hp=1, max_hp=1,
                        stats={"spe": spe}, ability="THICK_FAT", types=("NORMAL", "NORMAL"), item=item,
                        status=MajorStatus("PAR" if par else None))
    # Values measured from pokemon-showdown 0.11.11 (Pokemon.getActionSpeed).
    assert [showdown_speed(m(s)) for s in range(100, 108)] == [25, 25, 25, 26, 26, 26, 26, 27]
    assert [showdown_speed(m(s, "MACHO_BRACE", False)) for s in range(100, 108)] == [50, 50, 51, 51, 52, 52, 53, 53]
    assert [showdown_speed(m(s, "MACHO_BRACE")) for s in range(100, 108)] == [12, 13, 13, 13, 13, 13, 13, 13]
    assert effective_speed(m(103)) == 25 and effective_speed(m(101, "MACHO_BRACE")) == 12


def test_hidden_power_type_from_ivs():
    from gen3fuzz.fuzz.diff import hidden_power_type
    assert hidden_power_type((27, 14, 26, 22, 10, 5)) == "STEEL"
    assert hidden_power_type((5, 11, 9, 30, 28, 9)) == "WATER"
    assert hidden_power_type((31,) * 6) == "DARK"
    assert hidden_power_type((30,) * 6) == "FIGHTING"


def test_rage_immune_matches_only_the_rage_users_attack():
    from types import SimpleNamespace

    from gen3fuzz.fuzz.diff import Runner

    def rager(atk_stage):
        m = mon(100)
        m.moves = [MoveSlot("RAGE", 10)]
        m.stages = {**m.stages, "atk": atk_stage}
        return m

    start = state(mon(100), rager(0))
    log = ["|", "|move|p2a: Pikachu|Rage|p1a: Pikachu", "|-immune|p1a: Pikachu",
           "|move|p1a: Pikachu|Tackle|p2a: Pikachu", "|-damage|p2a: Pikachu|90/100"]
    runner = Runner(None, b"", None, None, None)
    res = SimpleNamespace(state=state(mon(100), rager(0)), log=log)
    assert runner.rage_immune(start, state(mon(100), rager(1)), res) == "rage_immune"
    # Rage that hit: Showdown sets rage too, so no gap is excused.
    hit = SimpleNamespace(state=state(mon(100), rager(0)), log=[l for l in log if "-immune" not in l])
    assert runner.rage_immune(start, state(mon(100), rager(1)), hit) == ""
    # The game lower than Showdown is not this cause.
    assert runner.rage_immune(start, state(mon(100), rager(0)),
                              SimpleNamespace(state=state(mon(100), rager(1)), log=log)) == ""
