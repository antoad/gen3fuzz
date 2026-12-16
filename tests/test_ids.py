import json
import subprocess
import sys

import pytest

from gen3fuzz import decomp, ids


def test_internal_species_index_differs_from_national_dex():
    assert ids.species()["CELEBI"] == 251
    assert ids.species()["TREECKO"] == 277  # National Dex 252
    assert ids.to_showdown("species", 277) == "treecko"
    assert ids.from_showdown("species", "treecko") == 277


def test_firered_deoxys_is_attack_forme():
    assert ids.to_showdown("species", ids.species()["DEOXYS"]) == "deoxysattack"


def test_ability_numbering_shift_after_cacophony():
    assert ids.abilities()["CACOPHONY"] == 76
    assert ids.abilities()["AIR_LOCK"] == 77
    assert ids.to_showdown("abilities", 77) == "airlock"
    assert ids.to_showdown("abilities", 76) is None


def test_moves_fully_mapped():
    for name, value in ids.moves().by_name.items():
        if name != "NONE":
            assert ids.to_showdown("moves", value), name
    assert ids.from_showdown("moves", "smellingsalts") == ids.moves()["SMELLING_SALT"]


def test_battle_items_mapped():
    for name in ("LEFTOVERS", "KINGS_ROCK", "SITRUS_BERRY", "CHOICE_BAND", "LUM_BERRY"):
        assert ids.to_showdown("items", ids.items()[name]), name


@pytest.mark.decomp
def test_generated_constants_are_current(tmp_path, monkeypatch):
    """Regenerating game_constants.json from the pinned decomp changes nothing."""
    committed = (decomp.ROOT / "gen3fuzz/data/game_constants.json").read_text()
    subprocess.run([sys.executable, str(decomp.ROOT / "tools/gen_tables.py")], check=True)
    regenerated = (decomp.ROOT / "gen3fuzz/data/game_constants.json").read_text()
    assert json.loads(regenerated) == json.loads(committed)
