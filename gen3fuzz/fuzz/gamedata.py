"""Species, move and item data read from the ROM (layouts from the decomp)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .. import ids
from ..symbols import Symbols

ROM_BASE = 0x08000000
SPECIES_INFO_SIZE = 28  # include/pokemon.h struct SpeciesInfo
BATTLE_MOVE_SIZE = 12  # struct BattleMove
ITEM_SIZE = 44  # include/item.h struct Item
ITEM_HOLD_EFFECT = 18


@dataclass(frozen=True)
class Species:
    name: str
    base: tuple[int, int, int, int, int, int]  # hp, atk, def, spe, spa, spd
    types: tuple[str, str]
    abilities: tuple[str, ...]  # one or two
    gender_ratio: int


@dataclass(frozen=True)
class Move:
    name: str
    effect: str
    power: int
    type: str
    accuracy: int
    pp: int
    chance: int
    target: int
    priority: int
    flags: int


@dataclass(frozen=True)
class Item:
    name: str
    hold_effect: str
    param: int


class GameData:
    def __init__(self, rom: bytes, sym: Symbols):
        def read(addr: int, n: int) -> bytes:
            return rom[addr - ROM_BASE:addr - ROM_BASE + n]

        g = ids.game()
        type_name = g["types"].by_value
        ability_name = g["abilities"].by_value
        effect_name = g["move_effect"].by_value
        hold_name = g["hold_effect"].by_value

        raw = read(sym["gSpeciesInfo"].address, sym["gSpeciesInfo"].size)
        self.species: dict[str, Species] = {}
        for name, num in g["species"].by_name.items():
            if (name == "NONE" or name.startswith("OLD_UNOWN") or (num + 1) * SPECIES_INFO_SIZE > len(raw)
                    or ids.to_showdown("species", num) is None):
                continue
            b = raw[num * SPECIES_INFO_SIZE:(num + 1) * SPECIES_INFO_SIZE]
            abil = tuple(ability_name[a] for a in b[22:24] if a)
            self.species[name] = Species(
                name, tuple(b[0:6]), (type_name[b[6]], type_name[b[7]]),
                abil or ("NONE",), b[16])

        raw = read(sym["gBattleMoves"].address, sym["gBattleMoves"].size)
        self.moves: dict[str, Move] = {}
        for name, num in g["moves"].by_name.items():
            if name == "NONE" or ids.to_showdown("moves", num) is None:
                continue
            b = raw[num * BATTLE_MOVE_SIZE:(num + 1) * BATTLE_MOVE_SIZE]
            self.moves[name] = Move(name, effect_name.get(b[0], str(b[0])), b[1], type_name[b[2]],
                                    b[3], b[4], b[5], b[6], int.from_bytes(b[7:8], "little", signed=True), b[8])

        raw = read(sym["gItems"].address, sym["gItems"].size)
        self.items: dict[str, Item] = {}
        for name, num in g["items"].by_name.items():
            if num * ITEM_SIZE >= len(raw) or ids.to_showdown("items", num) is None:
                continue
            b = raw[num * ITEM_SIZE:(num + 1) * ITEM_SIZE]
            self.items[name] = Item(name, hold_name.get(b[ITEM_HOLD_EFFECT], "NONE"), b[ITEM_HOLD_EFFECT + 1])

        # gTypeEffectiveness: (attacking, defending, x10) triples in the order
        # ModulateDmgByType applies them; 0xFE separates the Foresight-ignorable
        # entries, 0xFF ends the table.
        raw = read(sym["gTypeEffectiveness"].address, sym["gTypeEffectiveness"].size)
        self.type_chart: list[tuple[str, str, int]] = []
        for i in range(0, len(raw) - 2, 3):
            if raw[i] == 0xFF:
                break
            if raw[i] == 0xFE:
                continue
            self.type_chart.append((type_name[raw[i]], type_name[raw[i + 1]], raw[i + 2]))

    def type_entries(self, move_type: str, types: tuple[str, str]) -> list[int]:
        """The type-table multipliers (x10) the game applies, in its order."""
        return [m for a, d, m in self.type_chart
                if a == move_type and (d == types[0] or (d == types[1] and types[1] != types[0]))]

    @classmethod
    def load(cls, rom_path: str | Path, sym: Symbols | None = None) -> "GameData":
        return cls(Path(rom_path).read_bytes(), sym or Symbols.load())
