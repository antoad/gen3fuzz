from collections import Counter

import pytest

from gen3fuzz import ids
from gen3fuzz.cases.m1 import CASES
from gen3fuzz.state import BattleState
from gen3fuzz.stats import chi2_sf, homogeneity


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_case_builds_and_maps_to_showdown(case):
    state = case.build()
    assert BattleState.from_json(state.to_json()) == state
    sd = ids._showdown()
    for side in state.sides:
        (mon,) = side.party
        assert len(mon.moves) == 1
        assert mon.species in sd["species"]
        assert mon.ability in sd["abilities"]
        assert mon.moves[0].move in sd["moves"]
        assert mon.item == "NONE" or mon.item in sd["items"]


def test_chi2_sf_known_values():
    assert chi2_sf(3.841, 1) == pytest.approx(0.05, abs=1e-4)
    assert chi2_sf(10.828, 1) == pytest.approx(0.001, abs=1e-5)
    assert chi2_sf(5.991, 2) == pytest.approx(0.05, abs=1e-4)
    assert chi2_sf(30.0, 10) == pytest.approx(0.000857, abs=1e-5)


def test_homogeneity():
    same = Counter({"a": 500, "b": 300, "c": 200})
    assert homogeneity(same, same)[2] == pytest.approx(1.0)
    other = Counter({"a": 200, "b": 300, "c": 500})
    assert homogeneity(same, other)[2] < 1e-10
