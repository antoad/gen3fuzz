"""Random() call-site table and the Showdown scripted PRNG."""

from pathlib import Path

import pytest

from gen3fuzz.rngevents import CRIT_FIRST_MOVES, SITES, EventMapper, RngEvent, _bl_targets

LOCAL = Path(__file__).resolve().parent.parent / "local" / "emerald"


def test_bl_decoder():
    # BL from 0x08000000 to 0x08000100: offset 0xFC -> hi 0xF000, lo 0xF87E.
    code = (0xF000).to_bytes(2, "little") + (0xF87E).to_bytes(2, "little")
    assert list(_bl_targets(code, 0x08000000)) == [(0x08000004, 0x08000100)]
    # Backwards: -8 -> offset field 0x7FFFFC.
    code = (0xF7FF).to_bytes(2, "little") + (0xFFFC).to_bytes(2, "little")
    assert list(_bl_targets(code, 0x08000010)) == [(0x08000014, 0x0800000C)]


class FakeMapper(EventMapper):
    def __init__(self):  # no ROM: only normalize's data
        self._moves = bytes(12 * 400)


def ev(label, move=33, battler=0):
    return RngEvent(label, battler, "", 0, "", move)


def test_normalize_drops_no_effect_chance_and_reorders_explosion():
    m = FakeMapper()
    tackle = [ev("accuracy"), ev("crit"), ev("damage_roll"), ev("effect_chance")]
    assert [e.label for e in m.normalize(tackle)] == ["accuracy", "crit", "damage_roll"]
    boom = next(iter(CRIT_FIRST_MOVES))
    seq = [ev("crit", boom), ev("damage_roll", boom), ev("accuracy", boom), ev("effect_chance", boom)]
    assert [e.label for e in m.normalize(seq)] == ["accuracy", "crit", "damage_roll"]


@pytest.mark.rom
def test_every_site_matches_the_rom():
    roms = sorted(LOCAL.glob("*.gba"))
    if not roms:
        pytest.skip("needs an Emerald ROM in local/emerald/")
    from gen3fuzz.rngevents import call_sites
    from gen3fuzz.symbols import Symbols

    rom = roms[0].read_bytes()
    sites = call_sites(Symbols.load(), lambda a, n: rom[a - 0x08000000:a - 0x08000000 + n])
    assert len(sites) == sum(len(v) for v in SITES.values())


def test_showdown_scripted_prng():
    sd_mod = pytest.importorskip("gen3fuzz.showdown")
    try:
        engine = sd_mod.ShowdownEngine()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no node/showdown: {e}")
    from gen3fuzz.cases.m1 import BY_NAME

    state = BY_NAME["ember_burn"].build()
    # Ember: hits, no crit, roll 15 -> x85%, effect roll 10 (game: fires, 10 <= 10).
    script = [
        {"label": "accuracy", "raw": 0}, {"label": "crit", "raw": 1},
        {"label": "damage_roll", "raw": 15}, {"label": "effect_chance", "raw": 10},
        {"label": "accuracy", "raw": 0}, {"label": "crit", "raw": 1},
        {"label": "damage_roll", "raw": 0}, {"label": "turn_number", "raw": 0xFFFF},
    ]
    with engine:
        res = engine.run_turn(state, 1, script=script)
    draws = res.raw["draws"]
    assert [d["label"] for d in draws] == [e["label"] for e in script]
    assert all(d["scripted"] for d in draws)
    assert res.raw["unused"] == []
    assert draws[2]["result"] == 15
    assert draws[3]["result"] == 10  # Showdown fires on roll < 10: no burn
    assert draws[7]["result"] is False


def test_speed_tie_is_labelled_by_the_order_it_decides():
    from types import SimpleNamespace

    from gen3fuzz.symbols import Symbol, Symbols

    m = FakeMapper()
    m.sym = Symbols([Symbol("SetActionsAndBattlersTurnOrder", 0x08010000, 0x100, False),
                     Symbol("BattleTurnPassed", 0x08011000, 0x100, True),
                     Symbol("TryDoEventsBeforeFirstTurn", 0x08012000, 0x100, False),
                     Symbol("HandleTurnActionSelectionState", 0x08013000, 0x100, False)])
    site = SITES["GetWhoStrikesFirst"][0]
    m.sites = {0x08020000: ("GetWhoStrikesFirst", site)}
    calls = [SimpleNamespace(function="GetWhoStrikesFirst", caller="GetWhoStrikesFirst+0x1",
                             lr=0x08020001, value=v) for v in (1, 2, 3, 4)]
    ctx = [{"attacker": 0, "target": 1, "active": 0, "effect": 0, "move": 33, "main": main}
           for main in (0x08013001, 0x08010001, 0x08011001, 0x08012001)]
    events = m.to_events(calls, ctx).events
    assert [(e.label, e.exact) for e in events] == [
        ("turn_order", True), ("endturn_order", True), ("speed_tie", False)]


def test_multihit_draws_merge_into_the_hit_count():
    def mh(label, raw):
        return RngEvent(label, 0, "", raw, "", 31)
    seq = [mh("multihit", 0x1231), ev("crit"), mh("multihit", 0x0002), mh("multihit_high", 0x0003), ev("crit")]
    merged = EventMapper.merge_multihit(seq)
    assert [(e.label, e.raw, e.decision) for e in merged if e.label == "multihit"] == [
        ("multihit", 3, "hits=3"), ("multihit", 5, "hits=5")]
    assert [e.label for e in merged] == ["multihit", "crit", "multihit", "crit"]
