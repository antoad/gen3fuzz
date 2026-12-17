"""What each battle Random() call decides, keyed by its call site.

Every ``Random()`` call in src/battle_main.c, src/battle_util.c and
src/battle_script_commands.c is listed in SITES in source order, per
function. The call sites in the ROM are found by scanning each function's
machine code for Thumb BL instructions to ``Random``; the k-th BL is the
k-th entry (an inline helper counts once per expansion). ``call_sites``
checks the counts match, so a mismatch fails loudly instead of mislabelling.

A traced draw (gen3fuzz.emu.rngtrace.RngCall) becomes an RngEvent with a
label, the battler it concerns, the decision the game derives from it and
the raw 16-bit value. Labels are shared with the Showdown adapter, which
feeds each Showdown draw of a label the game's raw value for it.

Callers outside the battle engine that draw every frame (VBlank) or for the
trainer AI are ignored. Any other caller, and sites listed with
``exact=False`` (disobedience, safari, doubles targeting...), make
``to_events`` report the run as not exactly comparable.

Known asymmetries between the game and Showdown, applied by ``normalize``:

| game draw                           | Showdown                        | handling                        |
|-------------------------------------|---------------------------------|---------------------------------|
| effect_chance for a move with no    | no draw (no ``secondary``)      | game draw dropped               |
|   secondary effect (Tackle), or one |                                 |                                 |
|   Showdown models without a         |                                 |                                 |
|   secondary (Pay Day, Covet, Wrap)  |                                 |                                 |
| none                                | selfDrops' random(100) for      | Showdown draw ignored (noop)    |
|   (Overheat's self drop is certain) |   ``self`` boosts               |                                 |
| turn_number (BattleTurnPassed): one | endTurn's gen 3 quickClawRoll,  | same label; Showdown is told    |
|   u16 per turn, read by Quick Claw  |   randomChance(1, 5)            |   raw < 0xFFFF * 20 / 100       |
|   next turn                         |                                 |                                 |
| Explosion / Self-Destruct: crit and | accuracy first, nothing after   | game reordered to accuracy,     |
|   damage_roll drawn before accuracy |   a miss                        |   crit, damage_roll; on a miss  |
|   (its battle script runs critcalc  |                                 |   the two left over are dropped |
|   first)                            |                                 |   by the comparison             |
| speed tie: GetWhoStrikesFirst's     | speedSort shuffles: the queue   | turn_order / endturn_order;     |
|   "Random() & 1" for the action     |   sort (turn_order), each tied  |   endturn_order answers every   |
|   order and again for ENDTURN_ORDER |   Residual group (endturn_order)|   Showdown Residual group and   |
|                                     |   and Update/handler ties       |   is left out of the label      |
|                                     |   (tie_other, noop)             |   comparison                    |
| AI draws (BattleAI_*, the AI script | none for a single legal move    | ignored                         |
|   commands, AI switching)           |                                 |                                 |
| animations (Anim*), VBlank (2 per   | none                            | ignored                         |
|   frame)                            |                                 |                                 |

Showdown is answered with the game's raw value read the way the game's code
reads it (``answer`` in adapters/showdown/engine.mjs), not with the game's
decision: an accuracy roll of 96 makes Showdown's ``randomChance(acc, 100)``
miss exactly when ``96 >= acc``. Where the two engines compare the same roll
differently (FireRed fires a secondary effect on ``roll <= chance``,
Showdown on ``roll < chance``; Emerald agrees with Showdown) the end states
differ, which is the point.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Callable

from .symbols import Symbols

CRIT_TABLE = (16, 8, 4, 3, 2)  # sCriticalHitChance
QUICK_CLAW = 0xFFFF * 20 // 100  # GetWhoStrikesFirst: gRandomTurnNumber < 0xFFFF * param / 100
BATTLE_MOVE_SIZE = 12  # include/pokemon.h struct BattleMove
SECONDARY_CHANCE_OFFSET = 5


@dataclass(frozen=True)
class Site:
    label: str
    battler: str  # which battle variable names the battler: attacker, target, active, effect
    decide: Callable[[int], str] = lambda raw: ""
    exact: bool = True  # False: the adapter cannot match this draw yet


def _pct(raw: int) -> str:
    return f"roll={raw % 100}"


def _crit(raw: int) -> str:
    stages = [str(i) for i, n in enumerate(CRIT_TABLE) if raw % n == 0]
    return "crit at stages " + ",".join(stages) if stages else "no crit"


def _chance(n: int, d: int, yes: str, no: str) -> Callable[[int], str]:
    return lambda raw: yes if raw % d < n else no


# function -> sites in source order (= BL order in the ROM).
SITES: dict[str, list[Site]] = {
    # battle_main.c
    "TryDoEventsBeforeFirstTurn": [Site("turn_number", "attacker", lambda r: f"quick claw {'yes' if r < QUICK_CLAW else 'no'}")],
    "BattleTurnPassed": [Site("turn_number", "attacker", lambda r: f"quick claw {'yes' if r < QUICK_CLAW else 'no'}")],
    # Relabelled by caller in to_events: turn_order or endturn_order.
    "GetWhoStrikesFirst": [Site("speed_tie", "active", lambda r: f"swap={r & 1}")] * 2,
    "HandleAction_UseMove": [Site("random_target", "attacker", lambda r: f"{r & 1}", exact=False)] * 4,
    "BattleStartClearSetData": [Site("turn_number_init", "active", exact=False)],  # battle start only
    # Three "speedVar > (Random() & 0xFF)" in the source; the compiler shares the
    # last two (the same expression in both arms of an if), so the ROM has two BLs.
    "TryRunFromBattle": [Site("run_chance", "active", lambda r: f"{r & 0xFF}", exact=False)] * 2,
    # battle_util.c
    "DoBattlerEndTurnEffects": [Site("sleep_turns", "active", lambda r: f"turns={(r & 3) + 2}")],
    "AtkCanceler_UnableToUseMove": [
        Site("thaw", "attacker", _chance(1, 5, "thaw", "stays frozen")),
        # "if (Random() & 1)" takes the branch that lets the move go ahead.
        Site("confusion_self_hit", "attacker", lambda r: "acts" if r & 1 else "hits itself"),
        Site("full_para", "attacker", _chance(1, 4, "fully paralyzed", "acts")),
        Site("attract_immobile", "attacker", lambda r: "acts" if r & 1 else "immobilized"),
    ],
    "AbilityBattleEffects": [
        Site("shed_skin", "active", _chance(1, 3, "cured", "not cured")),
        Site("effect_spore", "attacker", _chance(1, 10, "fires", "no")),
        Site("effect_spore_status", "attacker", lambda r: f"pick={r & 3}", exact=False),
        Site("poison_point", "attacker", _chance(1, 3, "poisons", "no")),
        Site("static", "attacker", _chance(1, 3, "paralyzes", "no")),
        Site("flame_body", "attacker", _chance(1, 3, "burns", "no")),
        Site("cute_charm", "attacker", _chance(1, 3, "infatuates", "no")),
        Site("trace_target", "active", exact=False),
    ],
    "ItemBattleEffects": [
        Site("random_stat_berry", "active", lambda r: f"stat={r % 5}", exact=False),
        Site("kings_rock", "attacker", _pct),
    ],
    "GetMoveTarget": [Site("random_target", "attacker", exact=False)] * 3,
    "IsMonDisobedient": [Site("disobedience", "attacker", exact=False)] * 5,
    # battle_script_commands.c
    "Cmd_accuracycheck": [Site("accuracy", "attacker", lambda r: f"roll={r % 100 + 1} (hit if <= accuracy)")],
    "Cmd_critcalc": [Site("crit", "attacker", _crit)],
    # ApplyRandomDmgMultiplier is inlined into both adjustnormaldamage commands.
    "Cmd_adjustnormaldamage": [
        Site("damage_roll", "attacker", lambda r: f"x{100 - r % 16}%"),
        Site("focus_band", "target", _pct),
    ],
    "Cmd_adjustnormaldamage2": [
        Site("damage_roll", "attacker", lambda r: f"x{100 - r % 16}%"),
        Site("focus_band", "target", _pct),
    ],
    "SetMoveEffect": [
        Site("sleep_turns", "effect", lambda r: f"turns={(r & 3) + 2}"),
        Site("confusion_turns", "effect", lambda r: f"turns={r % 4 + 2}"),
        Site("uproar_turns", "effect", lambda r: f"turns={(r & 3) + 2}", exact=False),
        Site("tri_attack_status", "effect", lambda r: f"pick={r % 3}", exact=False),
        Site("wrap_turns", "effect", lambda r: f"turns={(r & 3) + 3}"),
        Site("thrash_turns", "attacker", lambda r: f"turns={(r & 1) + 2}", exact=False),
    ],
    "Cmd_seteffectwithchance": [Site("effect_chance", "attacker", lambda r: f"roll={r % 100} (fires if < chance)")],
    "Cmd_adjustsetdamage": [Site("focus_band", "target", _pct)],
    "Cmd_setprotectlike": [Site("protect", "attacker", lambda r: f"{r}", exact=False)],
    "Cmd_trymirrormove": [Site("mirror_move_pick", "attacker", exact=False)],
    # Merged into one "multihit" event by to_events (see merge_multihit).
    "Cmd_setmultihitcounter": [
        Site("multihit", "attacker", lambda r: f"low={r & 3}"),
        Site("multihit_high", "attacker", lambda r: f"hits={(r & 3) + 2}"),
    ],
    "TryDoForceSwitchOut": [Site("roar_level_check", "attacker", exact=False)],
    "Cmd_forcerandomswitch": [Site("roar_pick", "target", exact=False)],
    "Cmd_tryconversiontypechange": [Site("conversion_pick", "attacker", exact=False)],
    "Cmd_tryKO": [
        Site("focus_band", "target", _pct),
        Site("ohko", "attacker", _pct, exact=False),
        Site("ohko", "attacker", _pct, exact=False),
    ],
    # One BL: the MOVES_COUNT >= 512 branch is #if'd out.
    "Cmd_metronome": [Site("metronome_pick", "attacker", exact=False)],
    "Cmd_psywavedamageeffect": [Site("psywave", "attacker", exact=False)],
    "Cmd_disablelastusedattack": [Site("disable_turns", "target", lambda r: f"turns={(r & 3) + 2}")],
    "Cmd_trysetencore": [Site("encore_turns", "target", lambda r: f"turns={(r & 3) + 3}")],
    "Cmd_settypetorandomresistance": [Site("conversion2_pick", "attacker", exact=False)],
    "Cmd_trychoosesleeptalkmove": [Site("sleep_talk_pick", "attacker", exact=False)],
    "Cmd_tryspiteppreduce": [Site("spite_pp", "target", lambda r: f"pp={(r & 3) + 2}")],
    "Cmd_presentdamagecalculation": [Site("present", "attacker", exact=False)],
    "Cmd_magnitudedamagecalculation": [Site("magnitude", "attacker", exact=False)],
    "Cmd_assistattackselect": [Site("assist_pick", "attacker", exact=False)],
    "Cmd_pickup": [Site("pickup", "active", exact=False)] * 3,
    "Cmd_handleballthrow": [Site("ball_shake", "target", exact=False)],
}

# Every other function in the ROM that calls Random() (found by
# scanning for BLs) is outside the battle engine: overworld, contests, union
# room... A draw from one of those during a turn is "unknown".
IGNORED_FUNCTIONS = {
    "VBlankCB_Battle", "VBlankIntr",
    # src/battle_ai_script_commands.c
    "Cmd_get_ability", "Cmd_if_random_less_than", "Cmd_if_random_greater_than",
    "Cmd_if_random_equal", "Cmd_if_random_not_equal", "Cmd_if_random_safari_flee",
    # Emerald: the AI's pick among equally scored moves (FireRed draws it in BattleAI_*).
    "ChooseMoveOrAction_Singles", "ChooseMoveOrAction_Doubles",
    # src/battle_ai_switch_items.c
    "ShouldSwitchIfNaturalCure", "ShouldSwitchIfWonderGuard", "FindMonThatAbsorbsOpponentsMove",
    "FindMonWithFlagsAndSuperEffective", "HasSuperEffectiveMoveAgainstOpponents",
    "GetMostSuitableMonToSwitchInto",
    # src/battle_controller_opponent.c: the opponent's choice, given to Showdown as a choice
    "OpponentHandleChooseMove", "GetDefaultMoveTarget",
}
IGNORED_PREFIXES = ("BattleAI_", "Anim")
DROPPED_LABELS: set[str] = set()

# GetWhoStrikesFirst draws "Random() & 1" on a speed (and priority) tie; its
# callers swap the pair when it returns non-zero. gBattleMainFunc tells which
# order is being decided. Any other caller (TryDoEventsBeforeFirstTurn, the
# switch-in order before turn 1) stays "speed_tie" and is not exact.
# The trainer AI's if_would_go_first / if_would_not_go_first also call it,
# while the opponent picks its move (HandleTurnActionSelectionState); those
# draws are ignored like the AI's other draws.
SPEED_TIE_ORDERS = {
    "SetActionsAndBattlersTurnOrder": "turn_order",
    "BattleTurnPassed": "endturn_order",  # DoFieldEndTurnEffects, ENDTURN_ORDER
    "HandleTurnActionSelectionState": "ai",
}
CRIT_FIRST_MOVES = {120, 153}  # MOVE_SELF_DESTRUCT, MOVE_EXPLOSION

BATTLER_VARS = {
    "attacker": "gBattlerAttacker",
    "target": "gBattlerTarget",
    "active": "gActiveBattler",
    "effect": "gEffectBattler",
}

THUMB_BL_HI, THUMB_BL_LO = 0b11110, 0b11111


def _bl_targets(code: bytes, base: int):
    """Yield (return address, target) for each Thumb BL in ``code``."""
    for i in range(0, len(code) - 3, 2):
        hi = int.from_bytes(code[i:i + 2], "little")
        lo = int.from_bytes(code[i + 2:i + 4], "little")
        if hi >> 11 == THUMB_BL_HI and lo >> 11 == THUMB_BL_LO:
            offset = ((hi & 0x7FF) << 12) | ((lo & 0x7FF) << 1)
            if offset & 0x400000:
                offset -= 0x800000
            yield base + i + 4, base + i + 4 + offset


def call_sites(sym: Symbols, read: Callable[[int, int], bytes]) -> dict[int, tuple[str, Site]]:
    """Map each return address after a BL to Random to (function, Site)."""
    random = sym["Random"].address & ~1
    out: dict[int, tuple[str, Site]] = {}
    for name, sites in SITES.items():
        func = sym[name]
        start = func.address & ~1
        rets = [ret for ret, target in _bl_targets(read(start, func.size), start) if target == random]
        if len(rets) != len(sites):
            raise ValueError(f"{name}: {len(rets)} calls to Random in the ROM, {len(sites)} in SITES")
        for ret, site in zip(rets, sites):
            out[ret] = (name, site)
    return out


@dataclass(frozen=True)
class RngEvent:
    label: str
    battler: int
    decision: str
    raw: int
    caller: str
    move: int = 0  # gCurrentMove at the draw
    exact: bool = True


@dataclass
class EventList:
    events: list[RngEvent] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)  # callers with no SITES entry

    @property
    def exact(self) -> bool:
        return not self.unknown and all(e.exact for e in self.events)


class EventMapper:
    """Turns traced Random() calls into RngEvents for one ROM."""

    def __init__(self, sym: Symbols, read: Callable[[int, int], bytes]):
        self.sym = sym
        self.read = read
        self.sites = call_sites(sym, read)
        moves = sym["gBattleMoves"]
        self._moves = read(moves.address, moves.size)

    def secondary_chance(self, move: int) -> int:
        return self._moves[move * BATTLE_MOVE_SIZE + SECONDARY_CHANCE_OFFSET]

    def context(self, read8: Callable[[int], int], read16: Callable[[int], int]) -> dict:
        """Battle variables to capture at each draw (call from the breakpoint)."""
        ctx = {k: read8(self.sym[v].address) for k, v in BATTLER_VARS.items()}
        ctx["move"] = read16(self.sym["gCurrentMove"].address)
        main = self.sym["gBattleMainFunc"].address
        ctx["main"] = read16(main) | read16(main + 2) << 16
        return ctx

    @staticmethod
    def merge_multihit(events: list[RngEvent]) -> list[RngEvent]:
        """Cmd_setmultihitcounter: one event whose raw is the hit count.

        ``n = Random() & 3``; 0 or 1 give 2 or 3 hits, otherwise a second
        draw gives ``(Random() & 3) + 2``: 2, 3, 4, 5 hits with chances
        3/8, 3/8, 1/8, 1/8. Showdown's gen 3 draws once,
        ``sample([2, 2, 2, 3, 3, 3, 4, 5])`` (same distribution), and is
        answered with the count itself.
        """
        out: list[RngEvent] = []
        for e in events:
            if e.label == "multihit_high" and out and out[-1].label == "multihit":
                hits = (e.raw & 3) + 2
                out[-1] = dataclasses.replace(out[-1], decision=f"hits={hits}", raw=hits)
                continue
            if e.label == "multihit":
                low = e.raw & 3
                hits = low + 2 if low <= 1 else 0  # 0: waits for multihit_high
                e = dataclasses.replace(e, decision=f"hits={hits}" if hits else "high", raw=hits)
            out.append(e)
        return out

    def speed_tie_label(self, main: int) -> str:
        hit = self.sym.lookup(main)
        return SPEED_TIE_ORDERS.get(hit[0].name, "") if hit else ""

    def to_events(self, calls, contexts) -> EventList:
        out = EventList()
        for call, ctx in zip(calls, contexts):
            if call.function in IGNORED_FUNCTIONS or call.function.startswith(IGNORED_PREFIXES):
                continue
            hit = self.sites.get(call.lr & ~1)
            if hit is None:
                out.unknown.append(call.caller)
                continue
            name, site = hit
            label, exact = site.label, site.exact
            if label == "speed_tie":
                label = self.speed_tie_label(ctx.get("main", 0)) or label
                if label == "ai":
                    continue
                exact = label != "speed_tie"
            out.events.append(RngEvent(
                label, ctx[site.battler], site.decide(call.value), call.value,
                call.caller, ctx["move"], exact,
            ))
        out.events = self.merge_multihit(out.events)
        return out

    def normalize(self, events: list[RngEvent], has_secondary=None) -> list[RngEvent]:
        """Drop game draws Showdown has no counterpart for (see module docstring).

        ``has_secondary(move_id)``: whether Showdown's move rolls a secondary
        chance (ShowdownEngine.move_info). Without it, only moves with a zero
        chance in the game's table lose their effect_chance draw.
        """
        kept: list[RngEvent] = []
        for e in events:
            if e.label in DROPPED_LABELS:
                continue
            if e.label == "effect_chance" and (
                    self.secondary_chance(e.move) == 0
                    or (has_secondary is not None and not has_secondary(e.move))):
                continue
            if (e.label == "accuracy" and e.move in CRIT_FIRST_MOVES and len(kept) >= 2
                    and [k.label for k in kept[-2:]] == ["crit", "damage_roll"]
                    and kept[-1].move == e.move and kept[-1].battler == e.battler):
                kept.insert(len(kept) - 2, e)
                continue
            kept.append(e)
        return kept
