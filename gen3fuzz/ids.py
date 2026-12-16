"""Game constant tables and their Pokemon Showdown ids.

Both JSON files under data/ are generated: game_constants.json by
tools/gen_tables.py from the decomp headers, showdown_ids.json by
adapters/showdown/gen_ids.mjs. Never edit them by hand.

Gen 3's internal species index differs from the National Dex from Treecko
onward (Treecko is 277 in game, 252 nationally), so always convert through
these tables rather than by number.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources


class Table:
    """Bidirectional name <-> value map for one constant family."""

    def __init__(self, kind: str, names: dict[str, int]):
        self.kind = kind
        self.by_name = dict(names)
        self.by_value: dict[int, str] = {}
        for name, value in names.items():
            self.by_value.setdefault(value, name)

    def __getitem__(self, name: str) -> int:
        return self.by_name[name]

    def name(self, value: int) -> str:
        return self.by_value[value]

    def __contains__(self, name: str) -> bool:
        return name in self.by_name

    def __len__(self) -> int:
        return len(self.by_name)


def _load(name: str) -> dict:
    return json.loads(resources.files("gen3fuzz.data").joinpath(name).read_text())


@cache
def game() -> dict[str, Table]:
    data = _load("game_constants.json")
    return {k: Table(k, v) for k, v in data.items() if not k.startswith("_")}


@cache
def _showdown() -> dict:
    return _load("showdown_ids.json")


def species() -> Table:
    return game()["species"]


def moves() -> Table:
    return game()["moves"]


def items() -> Table:
    return game()["items"]


def abilities() -> Table:
    return game()["abilities"]


def types() -> Table:
    return game()["types"]


def to_showdown(kind: str, value: int) -> str | None:
    """Showdown id for a game value, or None when Showdown has no such thing."""
    name = game()[kind].name(value)
    return _showdown()[kind].get(name)


@cache
def _from_showdown(kind: str) -> dict[str, int]:
    table = game()[kind]
    return {sd: table[name] for name, sd in _showdown()[kind].items()}


def from_showdown(kind: str, showdown_id: str) -> int:
    return _from_showdown(kind)[showdown_id]


def showdown_version() -> str:
    return _showdown()["_showdown_version"]
