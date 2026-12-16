"""Hand-picked one-turn M1 cases.

Each case is a singles BattleState where each side knows one move. Side 0 is
the player, side 1 the opponent (the game's AI picks its only move). Mons are
level 50 with 200 HP and 100 in every stat unless a case needs otherwise, so
nothing faints by accident and no EXP is awarded; the Explosion case, which
does end the battle, gives the player level 100 so a win awards no EXP.

Types and abilities are written out by hand and must match the species
(Showdown takes types from its dex; the game from the injected battler).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..state import BattleState, MajorStatus, MonState, MoveSlot, SideState

# species -> (types, default ability), Gen 3.
SPECIES = {
    "SQUIRTLE": (("WATER", "WATER"), "TORRENT"),
    "PIDGEY": (("NORMAL", "FLYING"), "KEEN_EYE"),
    "RATTATA": (("NORMAL", "NORMAL"), "RUN_AWAY"),
    "PIKACHU": (("ELECTRIC", "ELECTRIC"), "STATIC"),
    "CHARMANDER": (("FIRE", "FIRE"), "BLAZE"),
    "ODDISH": (("GRASS", "POISON"), "CHLOROPHYLL"),
    "MACHOP": (("FIGHTING", "FIGHTING"), "GUTS"),
    "SNORLAX": (("NORMAL", "NORMAL"), "THICK_FAT"),
    "VOLTORB": (("ELECTRIC", "ELECTRIC"), "SOUNDPROOF"),
    "MEOWTH": (("NORMAL", "NORMAL"), "PICKUP"),
}


def mon(species: str, move: str, *, level: int = 50, hp: int = 200, max_hp: int = 200,
        spe: int = 100, stats: dict[str, int] | None = None, item: str = "NONE",
        status: MajorStatus | None = None, status2: int = 0, ability: str | None = None,
        pp: int = 10) -> MonState:
    types, default_ability = SPECIES[species]
    all_stats = {"atk": 100, "def": 100, "spa": 100, "spd": 100, "spe": spe}
    all_stats.update(stats or {})
    return MonState(
        species=species, level=level, moves=[MoveSlot(move, pp)], hp=hp, max_hp=max_hp,
        stats=all_stats, ability=ability or default_ability, types=types, item=item,
        status=status or MajorStatus(), status2=status2,
    )


def battle(player: MonState, opponent: MonState) -> BattleState:
    return BattleState(sides=(SideState(party=[player]), SideState(party=[opponent])))


@dataclass(frozen=True)
class Case:
    name: str
    about: str
    build: Callable[[], BattleState]


def _focus_energy() -> int:
    from .. import ids

    return ids.game()["status2"]["FOCUS_ENERGY"]


CASES = [
    Case("tackle", "baseline damage, crits and misses",
         lambda: battle(mon("SQUIRTLE", "TACKLE", spe=90), mon("PIDGEY", "TACKLE", spe=110))),
    Case("quick_attack", "priority beats a faster foe",
         lambda: battle(mon("RATTATA", "QUICK_ATTACK", spe=50), mon("PIDGEY", "TACKLE", spe=150))),
    Case("thunder_wave", "paralysis, then 25% full para on the same turn",
         lambda: battle(mon("PIKACHU", "THUNDER_WAVE", spe=150), mon("PIDGEY", "TACKLE", spe=100))),
    Case("ember_burn", "10% burn and burn chip",
         lambda: battle(mon("CHARMANDER", "EMBER", spe=150), mon("RATTATA", "TACKLE", spe=100))),
    Case("poison_powder", "75% accuracy, poison chip",
         lambda: battle(mon("ODDISH", "POISON_POWDER", spe=150), mon("PIDGEY", "TACKLE", spe=100))),
    Case("sleep_powder", "sleep turn count, slept foe tries to move",
         lambda: battle(mon("ODDISH", "SLEEP_POWDER", spe=150), mon("PIDGEY", "TACKLE", spe=100))),
    Case("toxic_tick", "toxic counter 2 ticks to 3",
         lambda: battle(mon("SQUIRTLE", "TACKLE", status=MajorStatus("TOX", 2)),
                        mon("RATTATA", "TACKLE", spe=150))),
    Case("swords_dance", "+2 attack",
         lambda: battle(mon("MACHOP", "SWORDS_DANCE", spe=150), mon("PIDGEY", "TACKLE", spe=100))),
    Case("growl", "-1 attack lowers the foe's Tackle",
         lambda: battle(mon("PIDGEY", "GROWL", spe=150), mon("RATTATA", "TACKLE", spe=100))),
    Case("leftovers", "1/16 heal at end of turn",
         lambda: battle(mon("SNORLAX", "TACKLE", hp=100, item="LEFTOVERS"),
                        mon("RATTATA", "TACKLE", spe=150))),
    Case("sitrus_berry", "Sitrus below half HP",
         lambda: battle(mon("SQUIRTLE", "TACKLE", hp=110, item="SITRUS_BERRY"),
                        mon("RATTATA", "TACKLE", spe=150))),
    Case("oran_berry", "Oran below half HP",
         lambda: battle(mon("SQUIRTLE", "TACKLE", hp=110, item="ORAN_BERRY"),
                        mon("RATTATA", "TACKLE", spe=150))),
    Case("burned_attacker", "burn halves physical damage, burn chip",
         lambda: battle(mon("RATTATA", "TACKLE", spe=150, status=MajorStatus("BRN")),
                        mon("MEOWTH", "TACKLE", spe=100))),
    Case("paralysis", "speed quartered and 25% full para",
         lambda: battle(mon("RATTATA", "TACKLE", spe=150, status=MajorStatus("PAR")),
                        mon("MEOWTH", "TACKLE", spe=100))),
    Case("reflect", "Reflect halves the foe's Tackle",
         lambda: battle(mon("PIDGEY", "REFLECT", spe=150), mon("RATTATA", "TACKLE", spe=100))),
    Case("rain_dance", "rain boosts the foe's Water Gun",
         lambda: battle(mon("PIDGEY", "RAIN_DANCE", spe=150), mon("SQUIRTLE", "WATER_GUN", spe=100))),
    Case("sandstorm", "sandstorm chip on both",
         lambda: battle(mon("PIDGEY", "SANDSTORM", spe=150), mon("RATTATA", "TACKLE", spe=100))),
    Case("static", "contact with Static, 1/3 paralysis",
         lambda: battle(mon("RATTATA", "TACKLE", spe=150), mon("PIKACHU", "TACKLE", spe=100))),
    Case("seismic_toss", "fixed damage equal to level",
         lambda: battle(mon("MACHOP", "SEISMIC_TOSS", spe=150), mon("PIDGEY", "TACKLE", spe=100))),
    Case("focus_energy", "Focus Energy raises crit rate",
         lambda: battle(mon("RATTATA", "TACKLE", spe=150, status2=_focus_energy()),
                        mon("MEOWTH", "TACKLE", spe=100))),
    Case("explosion", "Explosion halves defense, user faints, battle ends",
         lambda: battle(mon("SNORLAX", "TACKLE", level=100, hp=400, max_hp=400,
                            stats={"def": 200}),
                        mon("VOLTORB", "EXPLOSION", spe=150))),
]

BY_NAME = {c.name: c for c in CASES}
