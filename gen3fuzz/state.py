"""Engine-neutral battle state shared by the generator, the adapters and the differ.

Names are the decomp's constant names without prefix (``"CHARIZARD"``,
``"FLAMETHROWER"``, ``"LEFTOVERS"``), so a case file reads like the game and
each adapter converts at its edge. ``BattleState.to_json`` / ``from_json`` is
the on-disk format for cases and findings.

Status2/status3 are kept as the game's raw bitfields for now; decoding them
into named volatiles is M1 work, alongside the Showdown adapter that needs it.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Literal

from . import ids
from .structs import BattlePokemon

STAT_NAMES = ("atk", "def", "spe", "spa", "spd")
STAGE_NAMES = ("atk", "def", "spe", "spa", "spd", "acc", "eva")  # gBattleMons order after HP

MajorStatusKind = Literal["SLP", "PSN", "BRN", "FRZ", "PAR", "TOX"]


@dataclass
class MajorStatus:
    kind: MajorStatusKind | None = None
    # Sleep: turns left (1..7). Toxic: counter (0..15).
    counter: int = 0

    def encode(self) -> int:
        s1 = ids.game()["status1"]
        match self.kind:
            case None:
                return 0
            case "SLP":
                if not 1 <= self.counter <= 7:
                    raise ValueError("sleep turns must be 1..7")
                return self.counter & s1["SLEEP"]
            case "PSN":
                return s1["POISON"]
            case "BRN":
                return s1["BURN"]
            case "FRZ":
                return s1["FREEZE"]
            case "PAR":
                return s1["PARALYSIS"]
            case "TOX":
                return s1["TOXIC_POISON"] | ((self.counter << 8) & s1["TOXIC_COUNTER"])
        raise ValueError(self.kind)

    @classmethod
    def decode(cls, value: int) -> "MajorStatus":
        s1 = ids.game()["status1"]
        if value & s1["SLEEP"]:
            return cls("SLP", value & s1["SLEEP"])
        if value & s1["TOXIC_POISON"]:
            return cls("TOX", (value & s1["TOXIC_COUNTER"]) >> 8)
        for kind, flag in (("PSN", "POISON"), ("BRN", "BURN"), ("FRZ", "FREEZE"), ("PAR", "PARALYSIS")):
            if value & s1[flag]:
                return cls(kind)
        return cls()


@dataclass
class MoveSlot:
    move: str
    pp: int
    pp_ups: int = 0


@dataclass
class MonState:
    species: str
    level: int
    moves: list[MoveSlot]
    hp: int
    max_hp: int
    stats: dict[str, int]  # atk, def, spe, spa, spd as the game computed them
    ability: str
    types: tuple[str, str]
    item: str = "NONE"
    personality: int = 0
    ot_id: int = 0
    ivs: tuple[int, int, int, int, int, int] = (31,) * 6
    evs: tuple[int, int, int, int, int, int] = (0,) * 6
    ability_num: int = 0
    friendship: int = 255
    status: MajorStatus = field(default_factory=MajorStatus)
    stages: dict[str, int] = field(default_factory=lambda: {k: 0 for k in STAGE_NAMES})
    status2: int = 0  # raw game bitfield, see module docstring
    status3: int = 0  # raw game bitfield, see module docstring

    @property
    def nature(self) -> int:
        return self.personality % 25

    def to_battle_pokemon(self) -> BattlePokemon:
        t = ids.game()
        pp_bonuses = 0
        for i, slot in enumerate(self.moves):
            pp_bonuses |= (slot.pp_ups & 3) << (2 * i)
        moves = [t["moves"][m.move] for m in self.moves] + [0] * (4 - len(self.moves))
        pp = [m.pp for m in self.moves] + [0] * (4 - len(self.moves))
        return BattlePokemon(
            species=t["species"][self.species],
            attack=self.stats["atk"], defense=self.stats["def"], speed=self.stats["spe"],
            sp_attack=self.stats["spa"], sp_defense=self.stats["spd"],
            moves=moves, pp=pp, pp_bonuses=pp_bonuses,
            ivs=tuple(self.ivs), ability_num=self.ability_num,
            stat_stages=[6] + [self.stages[k] + 6 for k in STAGE_NAMES],
            ability=t["abilities"][self.ability],
            type1=t["types"][self.types[0]], type2=t["types"][self.types[1]],
            hp=self.hp, level=self.level, friendship=self.friendship, max_hp=self.max_hp,
            item=t["items"][self.item],
            personality=self.personality, ot_id=self.ot_id,
            status1=self.status.encode(), status2=self.status2,
        )

    @classmethod
    def from_battle_pokemon(cls, bm: BattlePokemon, status3: int = 0,
                            evs: tuple[int, ...] = (0,) * 6) -> "MonState":
        """Build from gBattleMons. EVs are not in that struct; pass them from the party slot."""
        t = ids.game()
        moves = [
            MoveSlot(t["moves"].name(m), bm.pp[i], (bm.pp_bonuses >> (2 * i)) & 3)
            for i, m in enumerate(bm.moves) if m != 0
        ]
        return cls(
            species=t["species"].name(bm.species), level=bm.level, moves=moves,
            hp=bm.hp, max_hp=bm.max_hp,
            stats={"atk": bm.attack, "def": bm.defense, "spe": bm.speed,
                   "spa": bm.sp_attack, "spd": bm.sp_defense},
            ability=t["abilities"].name(bm.ability),
            types=(t["types"].name(bm.type1), t["types"].name(bm.type2)),
            item=t["items"].name(bm.item),
            personality=bm.personality, ot_id=bm.ot_id,
            ivs=tuple(bm.ivs), evs=tuple(evs), ability_num=bm.ability_num,
            friendship=bm.friendship,
            status=MajorStatus.decode(bm.status1),
            stages={k: bm.stat_stages[i + 1] - 6 for i, k in enumerate(STAGE_NAMES)},
            status2=bm.status2, status3=status3,
        )


@dataclass
class SideState:
    party: list[MonState]
    active: list[int] = field(default_factory=lambda: [0])  # party indices on the field
    side_status: int = 0  # raw gSideStatuses bitfield


@dataclass
class BattleState:
    sides: tuple[SideState, SideState]
    weather: int = 0  # raw gBattleWeather bitfield
    format: Literal["singles", "doubles"] = "singles"

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=1)

    @classmethod
    def from_json(cls, text: str) -> "BattleState":
        d = json.loads(text)

        def mon(m: dict) -> MonState:
            m = dict(m)
            m["moves"] = [MoveSlot(**s) for s in m["moves"]]
            m["status"] = MajorStatus(**m["status"])
            for k in ("types", "ivs", "evs"):
                m[k] = tuple(m[k])
            return MonState(**m)

        sides = tuple(
            SideState(party=[mon(m) for m in s["party"]], active=s["active"],
                      side_status=s["side_status"])
            for s in d["sides"]
        )
        return cls(sides=sides, weather=d["weather"], format=d["format"])


@dataclass
class Action:
    kind: Literal["move", "switch"]
    index: int  # move slot 0..3, or party index to switch to
    target: int | None = None  # doubles only
