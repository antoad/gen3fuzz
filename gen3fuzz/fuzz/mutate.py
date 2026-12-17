"""Seeded mutations of one-turn singles BattleStates.

Every state the mutator returns is representable in both engines: one move
per side with PP left, no preset weather, side status, status3 or status2
bits other than Focus Energy (engine.mjs refuses those), the player at level
100 (a win at a lower level gives EXP, whose level-up prompts the turn
driver does not answer), and stats derived from species, level, IVs, EVs and
nature unless a ``stats`` mutation overrides them (``speed`` swaps the two
speed stats, ``speed_tie`` sets one so both sides tie).

Moves whose effect draws through a site rngevents cannot match yet
(multi-hit, Protect, Metronome...) or that need more than one turn or a
switch are left out; see EXCLUDED_EFFECTS.
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass

from .. import ids
from ..state import BattleState, MajorStatus, MonState, MoveSlot, SideState, STAGE_NAMES
from .gamedata import GameData, Species

PLAYER, OPPONENT = 0, 1
PLAYER_LEVEL = 100

EXCLUDED_EFFECTS = {
    # rngevents sites with exact=False
    "PROTECT", "ENDURE", "OHKO", "METRONOME", "MIRROR_MOVE", "SLEEP_TALK", "ASSIST",
    "PSYWAVE", "PRESENT", "MAGNITUDE", "CONVERSION", "CONVERSION_2", "RAMPAGE", "UPROAR",
    "TRI_ATTACK", "ROAR",
    # calls another move chosen from the battle terrain
    "NATURE_POWER",
    # two-turn moves and switching: the turn driver runs one turn of singles with no bench
    "RAZOR_WIND", "SOLAR_BEAM", "SKY_ATTACK", "SKULL_BASH", "SEMI_INVULNERABLE", "BIDE",
    "BATON_PASS", "TELEPORT",
    # Future Sight and Doom Desire: the game marks the attack as a side status
    # (SIDE_STATUS_FUTUREATTACK), Showdown keeps it as a slot condition the
    # adapter does not read, and Showdown draws a damage roll the game does not
    # (it computes the damage when the move is used). Not comparable yet.
    "FUTURE_SIGHT",
}
EXCLUDED_MOVES = {"STRUGGLE"}
# In a regular (non-link) trainer battle the opponent cannot take or swap the
# player's item (Cmd_tryswapitems, MOVE_EFFECT_STEAL_ITEM); Showdown plays by
# link rules. Not a Showdown bug, so the opponent never gets these.
OPPONENT_EXCLUDED_EFFECTS = {"TRICK", "THIEF"}

# Start states no battle can reach: Showdown acts on them at once (an
# onUpdate berry or ability), the game only at its next check. finish()
# drops the item or the status.
CURE_BERRIES = {
    "CURE_PAR": {"PAR"}, "CURE_SLP": {"SLP"}, "CURE_PSN": {"PSN", "TOX"}, "CURE_BRN": {"BRN"},
    "CURE_FRZ": {"FRZ"}, "CURE_STATUS": {"SLP", "PSN", "BRN", "FRZ", "PAR", "TOX"},
}
STATUS_IMMUNE_ABILITIES = {
    "IMMUNITY": {"PSN", "TOX"}, "INSOMNIA": {"SLP"}, "VITAL_SPIRIT": {"SLP"}, "LIMBER": {"PAR"},
    "WATER_VEIL": {"BRN"}, "MAGMA_ARMOR": {"FRZ"},
}
HALF_HP_BERRIES = {"RESTORE_HP", "CONFUSE_SPICY", "CONFUSE_DRY", "CONFUSE_SWEET", "CONFUSE_BITTER", "CONFUSE_SOUR"}
QUARTER_HP_BERRIES = {"ATTACK_UP", "DEFENSE_UP", "SPEED_UP", "SP_ATTACK_UP", "SP_DEFENSE_UP",
                      "CRITICAL_UP", "RANDOM_STAT_UP"}
EXCLUDED_ITEMS = {"ENIGMA_BERRY"}  # its effect lives in gEnigmaBerries, not the item table

# gNatureStatTable: nature n raises stat n // 5 and lowers n % 5 (atk, def, spe, spa, spd).
NATURE_STATS = ("atk", "def", "spe", "spa", "spd")
BASE_ORDER = ("hp", "atk", "def", "spe", "spa", "spd")
STATUS_KINDS = ("SLP", "PSN", "BRN", "FRZ", "PAR", "TOX")
STAGE_RATIO = {s: (max(2, 2 + s), max(2, 2 - s)) for s in range(-6, 7)}  # speed stage ratio


def calc_stats(sp: Species, level: int, ivs, evs, nature: int) -> tuple[int, dict[str, int]]:
    """Gen 3 stat formula (CalculateMonStats)."""
    vals = {}
    for i, key in enumerate(BASE_ORDER):
        core = (2 * sp.base[i] + ivs[i] + evs[i] // 4) * level // 100
        if key == "hp":
            vals[key] = 1 if sp.name == "SHEDINJA" else core + level + 10
            continue
        v = core + 5
        up, down = NATURE_STATS[nature // 5], NATURE_STATS[nature % 5]
        if up != down:
            if key == up:
                v = v * 110 // 100
            elif key == down:
                v = v * 90 // 100
        vals[key] = v
    hp = vals.pop("hp")
    return hp, vals


def effective_speed(mon: MonState) -> int:
    """GetWhoStrikesFirst's speed, before Quick Claw (no weather, no badge boost)."""
    num, den = STAGE_RATIO[mon.stages["spe"]]
    s = mon.stats["spe"] * num // den
    if mon.item == "MACHO_BRACE":
        s //= 2
    if mon.status.kind == "PAR":
        s //= 4
    return s


@dataclass
class Mutator:
    data: GameData
    rng: random.Random
    illegal: bool = False  # allow any ability, not just the species' own

    def __post_init__(self):
        self.moves = sorted(m.name for m in self.data.moves.values()
                            if m.effect not in EXCLUDED_EFFECTS and m.name not in EXCLUDED_MOVES)
        self.opponent_moves = [m for m in self.moves
                               if self.data.moves[m].effect not in OPPONENT_EXCLUDED_EFFECTS]
        self.species = sorted(self.data.species)
        self.items = ["NONE"] + sorted(i.name for i in self.data.items.values()
                                       if i.hold_effect != "NONE" and i.name not in EXCLUDED_ITEMS)
        self.abilities = sorted(a for a in ids.abilities().by_name if a != "NONE")

    # -- building ----------------------------------------------------------
    def new_mon(self, species: str, move: str, level: int) -> MonState:
        r = self.rng
        sp = self.data.species[species]
        mon = MonState(
            species=species, level=level, moves=[MoveSlot(move, self.data.moves[move].pp)],
            hp=1, max_hp=1, stats={}, ability=sp.abilities[0], types=sp.types,
            personality=r.getrandbits(32), ivs=tuple(r.randint(0, 31) for _ in range(6)),
        )
        mon.ability_num = r.randrange(len(sp.abilities))
        mon.ability = sp.abilities[mon.ability_num]
        self.restat(mon)
        mon.hp = mon.max_hp
        return mon

    def random_state(self) -> BattleState:
        r = self.rng
        sides = []
        for side in (PLAYER, OPPONENT):
            level = PLAYER_LEVEL if side == PLAYER else r.randint(5, 100)
            moves = self.moves if side == PLAYER else self.opponent_moves
            sides.append(SideState(party=[self.new_mon(r.choice(self.species), r.choice(moves), level)]))
        state = BattleState(sides=tuple(sides))
        return self.finish(state)

    def restat(self, mon: MonState) -> None:
        sp = self.data.species[mon.species]
        old_max = mon.max_hp
        mon.max_hp, mon.stats = calc_stats(sp, mon.level, mon.ivs, mon.evs, mon.nature)
        mon.hp = max(1, min(mon.max_hp, round(mon.hp * mon.max_hp / old_max) if old_max else mon.max_hp))

    # -- mutations -----------------------------------------------------------
    def mutate(self, state: BattleState, n: int | None = None) -> tuple[BattleState, list[str]]:
        """Apply 1-3 random mutations; returns the new state and their names."""
        state = copy.deepcopy(state)
        ops = []
        for _ in range(n or self.rng.choice((1, 1, 2, 3))):
            name, op = self.rng.choice(self.OPS)
            side = self.rng.randrange(2)
            if name == "speed":
                self.swap_speed(state)
                ops.append("speed")
            elif name == "speed_tie":
                if self.tie_speed(state, side):
                    ops.append(f"speed_tie[{side}]")
            elif op(self, state.sides[side].party[0], side) is not False:
                ops.append(f"{name}[{side}]")
        return self.finish(state), ops

    def m_move(self, mon, side):
        move = self.rng.choice(self.moves if side == PLAYER else self.opponent_moves)
        mon.moves = [MoveSlot(move, self.rng.randint(1, self.data.moves[move].pp))]

    def m_species(self, mon, side):
        sp = self.data.species[self.rng.choice(self.species)]
        mon.species, mon.types = sp.name, sp.types
        mon.ability_num = self.rng.randrange(len(sp.abilities))
        mon.ability = sp.abilities[mon.ability_num]
        self.restat(mon)

    def m_ability(self, mon, side):
        sp = self.data.species[mon.species]
        if self.illegal:
            mon.ability = self.rng.choice(self.abilities)
        elif len(sp.abilities) > 1:
            mon.ability_num ^= 1
            mon.ability = sp.abilities[mon.ability_num]
        else:
            return False

    def m_item(self, mon, side):
        mon.item = self.rng.choice(self.items)

    def m_status(self, mon, side):
        kind = self.rng.choice((None,) + STATUS_KINDS)
        counter = self.rng.randint(1, 7) if kind == "SLP" else self.rng.randint(0, 15) if kind == "TOX" else 0
        mon.status = MajorStatus(kind, counter)

    def m_hp(self, mon, side):
        m = mon.max_hp
        marks = [1, m]
        for d in (2, 3, 4, 8):
            marks += [m // d - 1, m // d, m // d + 1]
        mon.hp = max(1, min(m, self.rng.choice(marks)))

    def m_stage(self, mon, side):
        stat = self.rng.choice(STAGE_NAMES)
        mon.stages[stat] = self.rng.randint(-6, 6)

    def m_level(self, mon, side):
        if side == PLAYER:
            return False
        mon.level = self.rng.randint(2, 100)
        self.restat(mon)

    def m_nature(self, mon, side):
        mon.personality = self.rng.getrandbits(32)
        self.restat(mon)

    def m_spread(self, mon, side):
        r = self.rng
        mon.ivs = tuple(r.randint(0, 31) for _ in range(6))
        evs = [0] * 6
        for _ in range(r.randint(0, 2)):
            evs[r.randrange(6)] = 252
        mon.evs = tuple(evs)
        self.restat(mon)

    def m_focus_energy(self, mon, side):
        mon.status2 ^= ids.game()["status2"]["FOCUS_ENERGY"]


    OPS = [
        ("move", m_move), ("move", m_move), ("species", m_species), ("ability", m_ability),
        ("item", m_item), ("item", m_item), ("status", m_status), ("status", m_status),
        ("hp", m_hp), ("hp", m_hp), ("stage", m_stage), ("level", m_level), ("nature", m_nature),
        ("spread", m_spread), ("focus_energy", m_focus_energy), ("speed", None),
        ("speed_tie", None),
    ]

    def swap_speed(self, state: BattleState) -> None:
        """Flip which side moves first: swap the two speed stats (an override)."""
        a, b = (s.party[0] for s in state.sides)
        a.stats["spe"], b.stats["spe"] = b.stats["spe"], a.stats["spe"]

    def tie_speed(self, state: BattleState, side: int) -> bool:
        """Give ``side``'s mon a speed stat (an override) that ties the other's."""
        mon, other = state.sides[side].party[0], state.sides[1 - side].party[0]
        want = effective_speed(other)
        num, den = STAGE_RATIO[mon.stages["spe"]]
        scale = (2 if mon.item == "MACHO_BRACE" else 1) * (4 if mon.status.kind == "PAR" else 1)
        guess = want * scale * den // num
        old = mon.stats["spe"]
        for v in sorted(range(max(1, guess - 16), guess + 17), key=lambda v: abs(v - guess)):
            mon.stats["spe"] = v
            if effective_speed(mon) == want:
                return True
        mon.stats["spe"] = old
        return False

    # -- consistency ---------------------------------------------------------
    def fix_unreachable(self, mon: MonState) -> None:
        hold = self.data.items[mon.item].hold_effect if mon.item in self.data.items else "NONE"
        kind = mon.status.kind
        if kind and kind in STATUS_IMMUNE_ABILITIES.get(mon.ability, ()):
            mon.status = MajorStatus()
            kind = None
        drop_item = (
            (kind and kind in CURE_BERRIES.get(hold, ()))
            or (hold in HALF_HP_BERRIES and mon.hp <= mon.max_hp // 2)
            or (hold in QUARTER_HP_BERRIES and mon.hp <= mon.max_hp // 4)
            or (hold == "RESTORE_STATS" and any(v < 0 for v in mon.stages.values()))
        )
        if drop_item:
            if self.rng.random() < 0.5 or hold not in CURE_BERRIES:
                mon.item = "NONE"
            else:
                mon.status = MajorStatus()

    def finish(self, state: BattleState) -> BattleState:
        """Fix what would make the state unrepresentable or inexact."""
        player = state.sides[PLAYER].party[0]
        if player.level != PLAYER_LEVEL:
            player.level = PLAYER_LEVEL
            self.restat(player)
        for index, side in enumerate(state.sides):
            mon = side.party[0]
            mon.hp = max(1, min(mon.hp, mon.max_hp))
            if index == OPPONENT and self.data.moves[mon.moves[0].move].effect in OPPONENT_EXCLUDED_EFFECTS:
                mon.moves = [MoveSlot(m := self.rng.choice(self.opponent_moves), self.data.moves[m].pp)]
            self.fix_unreachable(mon)
            for slot in mon.moves:
                slot.pp = max(1, slot.pp)
        return state

