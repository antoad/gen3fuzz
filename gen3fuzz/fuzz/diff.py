"""Run one case and seed in the game (traced) and in Showdown (scripted), and diff.

The comparison is M2's exact diff: the game's battle draws, normalised
(rngevents.EventMapper.normalize), are Showdown's PRNG; the two label
sequences must be equal, every Showdown draw scripted, no game draw left
unused, and the end states equal field by field (FIELDS).

Outcomes:
  ok          everything matches
  mismatch    the end states differ; ``layer`` names the first differing field
  draw_diff   same end state, but the engines drew differently (an extra or
              missing draw, e.g. Showdown rolls accuracy before an immunity)
  known       a difference fully explained by an allowlisted cause (KNOWN)
  skip        the run cannot be compared exactly (``reason``)
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
from dataclasses import dataclass, field

from .. import ids
from ..rngevents import CRIT_FIRST_MOVES, QUICK_CLAW
from ..state import BattleState
from .mutate import STAGE_RATIO, effective_speed

def _modify(value: int, modifier: int) -> int:
    """Showdown's Battle.modify with a 4096-based modifier (rounds half down)."""
    return (value * modifier + 2047) // 4096


def showdown_speed(mon) -> int:
    """Showdown's gen 3 action speed: boosts, then Macho Brace and paralysis
    chained as 4096-based modifiers (chainModify) and rounded once."""
    num, den = STAGE_RATIO[mon.stages["spe"]]
    s = mon.stats["spe"] * num // den
    mod = 4096
    for applies, factor in ((mon.item == "MACHO_BRACE", 2048), (mon.status.kind == "PAR", 1024)):
        if applies:
            mod = (mod * factor + 2048) >> 12
    return _modify(s, mod) if mod != 4096 else s


# Draws compared by their effect on the end state, not by position: the game
# draws the end-of-turn speed tie once, Showdown once per tied Residual group
# (or, when the moves' priorities differ, where the game draws nothing).
ORDER_ONLY = {"endturn_order"}
FIELDS = ("hp", "status", "counter", "stages", "pp", "item", "species", "ability")


def mon_fields(mon) -> dict:
    return {
        "hp": mon.hp,
        "status": mon.status.kind or "-",
        "counter": mon.status.counter,
        "stages": tuple(sorted((k, v) for k, v in mon.stages.items() if v)),
        "pp": mon.moves[0].pp if mon.moves else None,
        "item": mon.item,
        "species": mon.species,
        "ability": mon.ability,
    }


def end_diff(game: BattleState, showdown: BattleState) -> list[tuple[str, object, object]]:
    out = []
    for side, (g, s) in enumerate(zip(game.sides, showdown.sides)):
        tag = "PO"[side]
        gf, sf = mon_fields(g.party[0]), mon_fields(s.party[0])
        # A fainted battler's other fields are cleared or left stale differently
        # by each engine (the game zeroes its ability); only HP counts.
        fields = ("hp",) if gf["hp"] == 0 and sf["hp"] == 0 else FIELDS
        out += [(f"{tag}.{k}", gf[k], sf[k]) for k in fields if gf[k] != sf[k]]
        if g.side_status != s.side_status:
            out.append((f"{tag}.side_status", g.side_status, s.side_status))
    if game.weather != showdown.weather:
        out.append(("weather", game.weather, showdown.weather))
    return out


def changed_fields(start: BattleState, end: BattleState) -> int:
    n = 0
    for a, b in zip(start.sides, end.sides):
        fa, fb = mon_fields(a.party[0]), mon_fields(b.party[0])
        n += sum(fa[k] != fb[k] for k in FIELDS)
        n += a.side_status != b.side_status
    return n + (start.weather != end.weather)


def log_features(log: list[str]) -> set:
    """Showdown protocol messages as coverage: (kind, effect) pairs."""
    out = set()
    for line in log:
        parts = line.split("|")
        if len(parts) < 2 or not parts[1] or parts[1] in ("split", "t:", "turn", "upkeep", ""):
            continue
        kind = parts[1]
        effect = next((p[7:] for p in parts if p.startswith("[from] ")), "")
        if not effect and kind in ("-activate", "-start", "-end", "-item", "-enditem", "-ability",
                                   "-status", "-fieldstart", "-sidestart", "-weather", "cant"):
            effect = parts[3] if len(parts) > 3 else ""
        out.add(("log", kind, effect.split(": ")[-1]))
    return out


@dataclass
class SeedResult:
    seed: int
    outcome: str  # ok, mismatch, known, skip
    reason: str = ""  # skip reason, mismatch layer, or known cause
    problems: list[str] = field(default_factory=list)
    features: set = field(default_factory=set)
    interest: int = 0
    game_events: list = field(default_factory=list)
    showdown_draws: list = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    game_end: dict | None = None
    showdown_end: dict | None = None
    log: list[str] = field(default_factory=list)

    def signature(self, state: BattleState) -> str:
        """Dedupe key: layer, game label set, coverage path (set of commands)."""
        labels = sorted({e[0] for e in self.game_events})
        path = hashlib.sha1(",".join(sorted(set(self.commands))).encode()).hexdigest()[:8]
        return f"{self.reason}|{'+'.join(labels)}|{path}"

    def to_json(self) -> dict:
        d = dataclasses.asdict(self)
        d["features"] = sorted(map(str, self.features))
        return d


# Labels drawn while a move runs, for the attacker: the script names battler
# and move so Showdown matches them only to that side's use of that move.
# Cmd_accuracycheck's sAccuracyStageRatios, net stage -6..+6.
ACC_STAGE_RATIOS = [(33, 100), (36, 100), (43, 100), (50, 100), (60, 100), (75, 100), (1, 1),
                    (133, 100), (166, 100), (2, 1), (233, 100), (133, 50), (3, 1)]
PHYSICAL_TYPES = {"NORMAL", "FIGHTING", "FLYING", "POISON", "GROUND", "ROCK", "BUG", "GHOST", "STEEL"}
# Effects whose scripts set sDMG_MULTIPLIER or call doubledamagedealtifdamaged.
DMG_MULTIPLIER_EFFECTS = {"REVENGE", "FACADE", "SMELLINGSALT"}
HP_SLACK = 4
MOVE_TARGET_USER = 1 << 4  # pokeemerald include/battle.h
MULTI_HIT_EFFECTS = {"MULTI_HIT", "DOUBLE_HIT", "TRIPLE_KICK", "TWINEEDLE"}

MOVE_LABELS = {"accuracy", "crit", "damage_roll", "effect_chance", "multihit"}
# Effects whose damage is derived from the HPs (Endeavor, Pain Split): an HP
# gap on the other side carries over to their target.
HP_DERIVED_EFFECTS = {"ENDEAVOR", "PAIN_SPLIT"}
# Hold effects CalculateBaseDamage (pokemon.c) applies to the raw stat, before
# APPLY_STAT_MOD: hold effect -> (species or None, stat, num, den). Showdown
# applies them (onModifyAtk / onModifySpA) after the boosts.
STAT_ITEMS = {
    "CHOICE_BAND": (None, "atk", 150, 100),
    "THICK_CLUB": (("CUBONE", "MAROWAK"), "atk", 2, 1),
    "LIGHT_BALL": (("PIKACHU",), "spa", 2, 1),
    "DEEP_SEA_TOOTH": (("CLAMPERL",), "spa", 2, 1),
}
# Cmd_hiddenpowercalc: (15 * typeBits) / 63 + 1, skipping TYPE_MYSTERY.
HIDDEN_POWER_TYPES = ("FIGHTING", "FLYING", "POISON", "GROUND", "ROCK", "BUG", "GHOST", "STEEL",
                      "FIRE", "WATER", "GRASS", "ELECTRIC", "PSYCHIC", "ICE", "DRAGON", "DARK")


def hidden_power_type(ivs) -> str:
    """Hidden Power's type from IVs in (hp, atk, def, spe, spa, spd) order."""
    bits = sum((iv & 1) << i for i, iv in enumerate(ivs))
    return HIDDEN_POWER_TYPES[15 * bits // 63]


def move_type(mon, move) -> str:
    """The type a move is used with: Hidden Power's comes from the user's IVs."""
    return hidden_power_type(mon.ivs) if move.effect == "HIDDEN_POWER" else move.type


def to_script(game, raws=None) -> list[dict]:
    out = []
    for i, e in enumerate(game):
        entry = {"label": e.label, "raw": e.raw if raws is None else raws[i]}
        if e.label in MOVE_LABELS:
            entry["battler"] = e.battler  # singles: battler index == side index
            entry["move"] = ids.to_showdown("moves", e.move)
        out.append(entry)
    return out


class Runner:
    """One emulator and one Showdown process."""

    def __init__(self, turn, golden: bytes, mapper, coverage, showdown):
        self.turn, self.golden, self.mapper, self.coverage, self.sd = turn, golden, mapper, coverage, showdown
        self._secondary: dict[int, bool] = {}
        self._data = None

    def has_secondary(self, move: int) -> bool:
        if move not in self._secondary:
            name = ids.moves().name(move)
            try:
                self._secondary[move] = self.sd.move_info([name])[name]["secondary"]
            except Exception:  # noqa: BLE001 - unknown to Showdown: keep the draw
                self._secondary[move] = True
        return self._secondary[move]

    @staticmethod
    def turn_number(seed: int) -> int:
        """gRandomTurnNumber for this turn (drawn at the end of the previous one)."""
        return (seed * 2654435761 >> 13) & 0xFFFF

    def game(self, state: BattleState, seed: int):
        self.turn.emu.load_state(self.golden)
        self.turn.inject(state)
        self.turn.seed(seed)
        self.turn.emu.write16(self.turn.sym["gRandomTurnNumber"].address, self.turn_number(seed))
        # Imported here so the pure diff helpers work without the compiled emulator (CI).
        from ..emu.rngtrace import trace_events

        return trace_events(self.turn, self.mapper, self.coverage)

    def showdown(self, state: BattleState, seed: int, script):
        return self.sd.run_turn(state, seed, script=script,
                                quick_claw_roll=self.turn_number(seed) < QUICK_CLAW)

    def run(self, state: BattleState, seed: int) -> SeedResult:
        from ..emu.battle import TurnError

        r = SeedResult(seed, "ok")
        try:
            result, events, _ = self.game(state, seed)
        except TurnError as e:
            return SeedResult(seed, "skip", "game_turn_error", [str(e)[:200]])
        r.commands = self.coverage.command_names()
        r.features = self.coverage.features()
        if events.unknown:
            return dataclasses.replace(r, outcome="skip", reason="unknown_caller:" + events.unknown[0])
        inexact = [e.label for e in events.events if not e.exact]
        if inexact:
            return dataclasses.replace(r, outcome="skip", reason="inexact:" + inexact[0])
        game = self.mapper.normalize(events.events, self.has_secondary)
        r.game_events = [(e.label, e.battler, e.decision, e.raw, e.move) for e in game]
        r.features |= {("label", e.label) for e in game}
        script = to_script(game)
        try:
            res = self.showdown(state, seed, script)
        except Exception as e:  # noqa: BLE001 - engine refusals come back as errors
            return dataclasses.replace(r, outcome="skip", reason="showdown_error", problems=[str(e)[-300:]])
        r.log = res.log
        r.features |= log_features(res.log)
        r.showdown_draws = [(d["label"], d["call"], d["args"], d.get("result")) for d in res.raw["draws"]]
        r.game_end = {f"{'PO'[i]}.{k}": v for i, s in enumerate(result.state.sides)
                      for k, v in mon_fields(s.party[0]).items()}
        r.showdown_end = {f"{'PO'[i]}.{k}": v for i, s in enumerate(res.state.sides)
                          for k, v in mon_fields(s.party[0]).items()}
        r.interest = (len({c for c in self.coverage.commands}) + len({e.label for e in game})
                      + changed_fields(state, result.state))
        layer, problems = self.compare(game, res, result.state)
        r.problems = problems
        if not layer:
            return r
        unscripted = [d["label"] for d in res.raw["draws"] if not d["scripted"] and not d.get("noop")]
        unlabelled = [lbl for lbl in unscripted if lbl.startswith("unknown:")]
        if unlabelled:
            return dataclasses.replace(r, outcome="skip", reason="showdown_unlabelled:" + unlabelled[0])
        rounded = (self.speed_rounding(state, seed, game, result.state)
                   or self.multihit_kings_rock(state, seed, game, result.state, res)
                   or (layer.startswith("end") and self.type_item_rounding(state, seed, game, result.state))
                   or (layer.startswith("end") and self.stat_item_before_stages(state, seed, game, result.state)))
        if rounded:
            return dataclasses.replace(r, outcome="known", reason=rounded)
        if not layer.startswith("end"):
            # Different draws, same end state: an RNG-consumption difference.
            return dataclasses.replace(r, outcome="draw_diff", reason=layer + ":" + self.draw_sig(game, res))
        known = (self.battle_end_residual(result, res)
                 or self.focus_punch_flinch(state, game, result.state, res)
                 or self.shell_bell_substitute(state, result.state, res)
                 or self.stat_berry_max_stage(state, result.state, res)
                 or self.lansat_focus_energy(result.state, res)
                 or self.pressure_failed_counter(state, result.state, res)
                 or self.pressure_status_move(state, result.state, res)
                 or self.destiny_bond_multihit(state, result.state, res)
                 or self.spit_up_miss_pp(state, game, result.state, res)
                 or self.sketch_unavailable(state, result.state, res)
                 or self.shell_bell_multihit(state, game, result.state, res)
                 or self.focus_punch_zero_damage(state, res)
                 or self.drain_substitute(state, result.state, res)
                 or self.rage_immune(state, result.state, res)
                 or self.known_cause(state, seed, game, layer, result.state, res)
                 or self.residual_decides_battle(state, result, res)
                 or self.formula_decides_faint(state, result.state, res))
        if known:
            return dataclasses.replace(r, outcome="known", reason=known)
        return dataclasses.replace(r, outcome="mismatch", reason=layer)

    def compare(self, game, res, game_end: BattleState, script_override=None):
        draws = [d for d in res.raw["draws"] if not d.get("noop") and d["label"] not in ORDER_ONLY]
        g_labels = [e.label for e in game if e.label not in ORDER_ONLY]
        s_labels = [d["label"] for d in draws]
        unused = list(res.raw["unused"])
        acc_miss = any(d["label"] == "accuracy" and d["result"] is False for d in draws)
        if acc_miss and any(e.move in CRIT_FIRST_MOVES for e in game):
            for label in ("crit", "damage_roll"):
                if label in unused and g_labels.count(label) > s_labels.count(label):
                    unused.remove(label)
                    i = len(g_labels) - 1 - g_labels[::-1].index(label)
                    del g_labels[i]
        problems = []
        layer = ""
        if g_labels != s_labels:
            problems.append(f"labels game={g_labels} showdown={s_labels}")
            layer = layer or "labels"
        unscripted = [d["label"] for d in draws if not d["scripted"]]
        if unscripted:
            problems.append(f"unscripted showdown draws {unscripted}")
            layer = layer or "unscripted"
        if unused:
            problems.append(f"unused game draws {unused}")
            layer = layer or "unused"
        diff = end_diff(game_end, res.state)
        if diff:
            problems.append("end " + "; ".join(f"{k}: game {g} showdown {s}" for k, g, s in diff))
            # End states decide the outcome; a draw difference is kept as a tag.
            layer = f"end:{diff[0][0]}" + (f"+{layer}" if layer else "")
        return layer, problems

    @staticmethod
    def draw_sig(game, res) -> str:
        g = [e.label for e in game]
        s = [d["label"] for d in res.raw["draws"] if not d.get("noop")]
        i = next((k for k, (a, b) in enumerate(zip(g, s)) if a != b), min(len(g), len(s)))
        return f"game {g[i] if i < len(g) else '-'} vs showdown {s[i] if i < len(s) else '-'}"

    # -- allowlist -------------------------------------------------------------
    @staticmethod
    def battle_end_residual(result, res) -> str:
        """The game stops end-of-turn effects once the battle is decided.

        BattleTurnPassed runs DoFieldEndTurnEffects/DoBattlerEndTurnEffects only
        while gBattleOutcome == 0, so after the last foe faints to weather,
        poison... the other mon takes no more residual damage. Showdown runs
        every residual handler and only then checks for a winner. Matches when
        the game's battle ended this turn and the only differences are HP the
        Showdown log shows taken from an end-of-turn residual.
        """
        if not result.outcome:
            return ""
        diff = end_diff(result.state, res.state)
        if not diff or any(not k.endswith(".hp") for k, *_ in diff):
            return ""
        # The game's weather and residual loops (e.g. BattleScript_SandStormHailLoop)
        # stop at checkteamslost; Showdown's run in speed order to the end.
        log = res.log
        if not any("|0 fnt" in line for line in log):
            return ""
        last_move = max((i for i, line in enumerate(log) if line.startswith("|move|")), default=-1)
        late = [line for line in log[last_move + 1:]
                if line.startswith("|-damage|") and "[from]" in line and "|0 fnt" not in line]
        sides = {k[0] for k, *_ in diff}
        hit = {("P" if "|p1a:" in line else "O") for line in late}
        return "battle_end_residual" if sides <= hit else ""

    def known_cause(self, state, seed, game, layer, game_end, res) -> str:
        cause = self._known_cause(state, seed, game, layer, game_end, res, state)
        # Accuracy and evasion stages are read at the draw; a stage the first
        # mover changed this turn (Minimize, Double Team) shows in the end state.
        if not cause and any(e.label == "accuracy" for e in game) and any(
                (s.party[0].stages.get(k, 0), e.party[0].stages.get(k, 0)) != (0, 0)
                and s.party[0].stages.get(k, 0) != e.party[0].stages.get(k, 0)
                for s, e in zip(state.sides, game_end.sides) for k in ("acc", "eva")):
            cause = self._known_cause(state, seed, game, layer, game_end, res, game_end)
        return cause

    def _known_cause(self, state, seed, game, layer, game_end, res, stages) -> str:
        """Explain an end-state difference by KNOWN game/Showdown differences.

        Draw-level causes are proven: Showdown is re-run with the game's rule
        applied to the same draws, and the cause is named only if everything
        then matches. Damage-formula causes cannot be re-run that way, so they
        are attributed (reason prefixed "~") only when the rest is an HP gap of
        at most HP_SLACK on a side hit by a move the cause applies to.
        """
        if not layer.startswith("end"):
            return ""
        raws, forces, fixes = [], [], []
        banded: set[int] = set()
        for e in game:
            raw, force = e.raw, None
            if e.label == "focus_band":
                # Cmd_adjustnormaldamage sets focusBanded, which lasts until
                # SpecialStatusesClear (the next action): every later hit of a
                # multi-hit move is survived too. Showdown re-rolls each hit.
                if e.battler in banded and raw % 100 >= 10:
                    raw = 0
                    fixes.append("focus_band_persists")
                if raw % 100 < self._param(state.sides[e.battler].party[0].item, 10):
                    banded.add(e.battler)
            elif e.label == "accuracy":
                threshold = self.game_accuracy(state, e, stages)
                if threshold is not None:
                    force = raw % 100 + 1 <= threshold
                    fixes.append("accuracy_stages")
            raws.append(raw)
            forces.append(force)
        script = to_script(game, raws)
        for entry, force in zip(script, forces):
            if force is not None:
                entry["force"] = force
        # Jump Kick / High Jump Kick crash damage: BattleScript_MoveMissedDoDamage
        # has no critcalc, Showdown's onMoveFail getDamage rolls a crit.
        for side, mon in enumerate(s.party[0] for s in state.sides):
            move = self.data.moves.get(mon.moves[0].move)
            if move is None or move.effect != "RECOIL_IF_MISS":
                continue
            sd_move = ids.to_showdown("moves", ids.moves()[move.name])
            if any(d["label"] == "crit" and not d["scripted"] and d.get("battler") == side
                   and d.get("move") == sd_move for d in res.raw["draws"]):
                script.append({"label": "crit", "raw": 1, "battler": side, "move": sd_move, "force": False})
                fixes.append("crash_no_crit")
        # Magic Coat: the game reflects in attackcanceler, before accuracycheck,
        # so a bounced move rolls accuracy once (for the reflector). Showdown
        # rolls the user's accuracy first and then the bounced move's again
        # (magiccoat.onTryHit runs after hitStepAccuracy). Force the user's
        # roll, which the game never makes, to hit.
        if any(line.startswith("|-singleturn|") and line.endswith("|move: Magic Coat") for line in res.log):
            for d in res.raw["draws"]:
                if d["label"] == "accuracy" and not d["scripted"]:
                    script.insert(0, {"label": "accuracy", "raw": 0, "battler": d.get("battler"),
                                      "move": d.get("move"), "force": True})
                    fixes.append("magic_coat_accuracy")
                    break
        # Twineedle: the game rolls poison once, after both hits
        # (BattleScript_MultiHitLoop, then seteffectwithchance); Showdown on
        # each hit. Answer Showdown's extra per-hit rolls with "does not fire".
        for i in range(len(script) - 1, -1, -1):
            entry = script[i]
            if entry["label"] == "effect_chance" and entry.get("move") == "twineedle":
                rolls = sum(d["label"] == "effect_chance" and d.get("move") == "twineedle"
                            for d in res.raw["draws"])
                for _ in range(rolls - 1):
                    script.insert(i, {**entry, "raw": 99, "force": None})
                    script[i].pop("force")
                if rolls > 1:
                    fixes.append("twineedle_single_roll")
        if fixes:
            res = self.showdown(state, seed, script)
            layer, _ = self.compare(game, res, game_end)
            if not layer:
                return "+".join(sorted(set(fixes)))
            if not layer.startswith("end"):
                # End states now agree; the draws still differ elsewhere (e.g.
                # Showdown rolling a crit Battle Armor makes the game skip).
                return "+".join(sorted(set(fixes)) + ["draws"])
        damage = self.damage_causes(state, game_end, res)
        return "+".join(sorted(set(fixes)) + damage) if damage else ""

    def rerun_fixed(self, state, seed, game, game_end, fix, cause: str) -> str:
        """Re-run Showdown on a copy of ``state`` changed by ``fix(copy)``.

        ``fix`` returns False when it changes nothing (the cause does not
        apply). The cause is named only if everything then matches; a held
        item the fix removed is put back on Showdown's end state first.
        """
        fixed = copy.deepcopy(state)
        if not fix(fixed):
            return ""
        res = self.showdown(fixed, seed, to_script(game))
        for before, after, end in zip(state.sides, fixed.sides, res.state.sides):
            if before.party[0].item != after.party[0].item and end.party[0].item == after.party[0].item:
                end.party[0].item = before.party[0].item
        layer, _ = self.compare(game, res, game_end)
        return "" if layer else cause

    @staticmethod
    def _retarget(mon, stat: str, want: int, value) -> bool:
        """Set ``mon.stats[stat]`` to the nearest value whose ``value(mon)`` is ``want``."""
        base = mon.stats[stat]
        for v in sorted(range(max(1, base - 16), base + 17), key=lambda v: abs(v - base)):
            mon.stats[stat] = v
            if value(mon) == want:
                return True
        mon.stats[stat] = base
        return False

    def _param(self, item_name: str, default: int = 0) -> int:
        item = self.data.items.get(item_name)
        return item.param if item else default

    def multihit_kings_rock(self, state, seed, game, game_end, res) -> str:
        """King's Rock rolls once more after a multi-hit move.

        Each hit's ``moveendto MOVEEND_NEXT_TARGET`` runs the King's Rock
        check; BattleScript_MultiHitEnd's ``moveendfrom
        MOVEEND_IMMUNITY_ABILITIES`` runs it again with gBattleMoveDamage
        still set. Showdown rolls once per hit. Re-run without the game's last
        King's Rock draw: a match proves it; if that extra roll flinched the
        target, the end difference is attributed.
        """
        for side in (0, 1):
            g = [i for i, e in enumerate(game) if e.label == "kings_rock" and e.battler == side]
            sd = [d for d in res.raw["draws"] if d["label"] == "kings_rock" and d.get("battler") == side]
            if not g or len(g) != len(sd) + 1:
                continue
            extra = game[g[-1]]
            trimmed = game[:g[-1]] + game[g[-1] + 1:]
            script = to_script(trimmed)
            rerun = self.showdown(state, seed, script)
            layer, _ = self.compare(trimmed, rerun, game_end)
            if not layer:
                return "kings_rock_multihit_extra"
            fired = extra.raw % 100 < self._param(state.sides[side].party[0].item)
            if fired and layer.startswith("end"):
                return "~kings_rock_multihit_extra"
        return ""

    def speed_rounding(self, state, seed, game, game_end) -> str:
        """Paralysis and Macho Brace speed: the game truncates, Showdown rounds.

        GetWhoStrikesFirst divides by 2 (Macho Brace) and 4 (paralysis) with
        truncation; Showdown chains 0.5 and 0.25 modifiers and rounds. Showdown
        is re-run with a speed stat that gives the game's speed.
        """
        def fix(fixed):
            changed = False
            for mon in (side.party[0] for side in fixed.sides):
                want = effective_speed(mon)
                if showdown_speed(mon) == want:
                    continue
                if not self._retarget(mon, "spe", want, showdown_speed):
                    return False
                changed = True
            return changed
        return self.rerun_fixed(state, seed, game, game_end, fix, "speed_rounding")

    def type_item_rounding(self, state, seed, game, game_end) -> str:
        """Type-boosting items (Black Belt, Charcoal...): truncated vs rounded.

        CalculateBaseDamage (pokemon.c) raises Attack or Sp. Atk by
        ``stat * (100 + param) / 100``, truncating; Showdown's gen 3 items
        ``chainModify(1.1)`` (Sea Incense 1.05) the stat and round half down.
        Showdown is re-run without the item and with the game's boosted stat
        (rounding can skip the game's value, so no unboosted stat may give it).
        """
        def fix(fixed):
            changed = False
            for mon in (side.party[0] for side in fixed.sides):
                item = self.data.items.get(mon.item)
                move = self.data.moves.get(mon.moves[0].move)
                if not item or not move or not move.power or item.hold_effect != f"{move_type(mon, move)}_POWER":
                    continue
                stat = "atk" if move_type(mon, move) in PHYSICAL_TYPES else "spa"
                mod = int((100 + item.param) / 100 * 4096)
                want = mon.stats[stat] * (100 + item.param) // 100
                if _modify(mon.stats[stat], mod) == want:
                    continue
                mon.stats[stat] = want
                mon.item = "NONE"
                changed = True
            return changed
        return self.rerun_fixed(state, seed, game, game_end, fix, "type_item_rounding")

    def stat_item_before_stages(self, state, seed, game, game_end) -> str:
        """Choice Band, Thick Club, Light Ball, Deep Sea Tooth: before vs after stages.

        CalculateBaseDamage (pokemon.c) multiplies the raw Attack or Sp. Atk
        (``attack = (150 * attack) / 100`` for Choice Band) and only then
        applies the stat stage (APPLY_STAT_MOD); Showdown's getDamage applies
        the boost first and the item's onModifyAtk/onModifySpA after it. With
        a stage on the stat the two can differ (Attack 202 at -1 with Choice
        Band: 303 then 202 in the game, 134 then 201 in Showdown). Showdown is
        re-run without the item and with the game's multiplied stat, keeping
        the stages, which it then applies as the game does.
        """
        def fix(fixed):
            changed = False
            for mon, end in zip((side.party[0] for side in fixed.sides),
                                (side.party[0] for side in game_end.sides)):
                item = self.data.items.get(mon.item)
                move = self.data.moves.get(mon.moves[0].move)
                rule = STAT_ITEMS.get(item.hold_effect) if item else None
                if not rule or not move or not move.power:
                    continue
                species, stat, num, den = rule
                if species and mon.species not in species:
                    continue
                if stat != ("atk" if move_type(mon, move) in PHYSICAL_TYPES else "spa"):
                    continue
                # A stage set before the move (at the start, or by the foe
                # moving first, as Tickle does) is what makes them differ:
                # without one, 150/100 truncated equals Showdown's rounding.
                if not mon.stages.get(stat, 0) and not end.stages.get(stat, 0):
                    continue
                mon.stats[stat] = mon.stats[stat] * num // den
                mon.item = "NONE"
                changed = True
            return changed
        return self.rerun_fixed(state, seed, game, game_end, fix, "stat_item_before_stages")

    def shell_bell_substitute(self, state, game_end, res) -> str:
        """Shell Bell after hitting a Substitute.

        The game heals 1/8 of gSpecialStatuses[target].dmg, which
        Cmd_datahpupdate's substitute branch sets to the damage the substitute
        took; Showdown heals move.totalDamage / 8, which leaves it out.
        Attributed when only the holder's HP differs, the game's being higher.
        """
        diff = end_diff(game_end, res.state)
        if len(diff) != 1 or not diff[0][0].endswith(".hp") or not diff[0][1] > diff[0][2]:
            return ""
        side = "PO".index(diff[0][0][0])
        if state.sides[side].party[0].item != "SHELL_BELL":
            return ""
        # A hit the substitute survives logs -activate; one that breaks it, -end.
        hit_sub = any((line.startswith("|-activate|") and "Substitute|[damage]" in line)
                      or (line.startswith("|-end|") and line.endswith("|Substitute")) for line in res.log)
        return "~shell_bell_substitute" if hit_sub else ""

    STAT_BERRY_STATS = {"ATTACK_UP": "atk", "DEFENSE_UP": "def", "SPEED_UP": "spe",
                        "SP_ATTACK_UP": "spa", "SP_DEFENSE_UP": "spd"}

    def stat_berry_max_stage(self, state, game_end, res) -> str:
        """Pinch stat berry (Liechi, Ganlon, Salac, Petaya, Apicot) at +6.

        TRY_EAT_STAT_UP_BERRY (battle_util.c) eats the berry only while the
        stat is below MAX_STAT_STAGE, so at +6 the game keeps it. Showdown's
        gen 3 berries (onResidual in mods/gen3/items.js) eat it at the HP
        threshold whatever the stage, and the boost does nothing. Matched when
        the only difference is that berry, still held in the game, eaten in the
        Showdown log, with the game's stat at +6.
        """
        diff = end_diff(game_end, res.state)
        if len(diff) != 1 or not diff[0][0].endswith(".item") or diff[0][2] != "NONE":
            return ""
        side = "PO".index(diff[0][0][0])
        mon = game_end.sides[side].party[0]
        item = self.data.items.get(mon.item)
        stat = self.STAT_BERRY_STATS.get(item.hold_effect) if item else None
        if stat is None or mon.stages[stat] != 6:
            return ""
        eaten = any(line.startswith(f"|-enditem|p{side + 1}a: ") and line.endswith("|[eat]") for line in res.log)
        return "stat_berry_max_stage" if eaten else ""

    def lansat_focus_energy(self, game_end, res) -> str:
        """Lansat Berry with Focus Energy already set.

        ItemBattleEffects' HOLD_EFFECT_CRITICAL_UP (battle_util.c) eats the
        berry only if the holder's status2 lacks STATUS2_FOCUS_ENERGY, so a
        pumped holder keeps it. Showdown's lansatberry onUpdate eats it at a
        quarter HP whatever, and its focusenergy volatile fails. Matched when
        the only difference is that berry, still held in the game (with Focus
        Energy) and eaten in the Showdown log.
        """
        diff = end_diff(game_end, res.state)
        if len(diff) != 1 or not diff[0][0].endswith(".item") or diff[0][2] != "NONE":
            return ""
        side = "PO".index(diff[0][0][0])
        mon = game_end.sides[side].party[0]
        item = self.data.items.get(mon.item)
        if not item or item.hold_effect != "CRITICAL_UP":
            return ""
        if not mon.status2 & ids.game()["status2"]["FOCUS_ENERGY"]:
            return ""
        eaten = any(line.startswith(f"|-enditem|p{side + 1}a: ") and line.endswith("|[eat]") for line in res.log)
        return "lansat_focus_energy" if eaten else ""

    def pressure_failed_counter(self, state, game_end, res) -> str:
        """A failed Counter or Mirror Coat ignores the target's Pressure.

        Cmd_counterdamagecalculator and Cmd_mirrorcoatdamagecalculator set
        ppNotAffectedByPressure when there is nothing to return, so
        BattleScript_FailedFromAtkString's ppreduce takes 1 PP. Showdown's
        Pressure (onDeductPP) takes one more whether the move fails or not.
        Matched when the only difference is that user's PP, one more in the
        game, its move is Counter or Mirror Coat, the foe has Pressure, and the
        move dealt no damage in Showdown.
        """
        diff = end_diff(game_end, res.state)
        if len(diff) != 1 or not diff[0][0].endswith(".pp") or diff[0][1] != diff[0][2] + 1:
            return ""
        side = "PO".index(diff[0][0][0])
        mon, foe = state.sides[side].party[0], state.sides[1 - side].party[0]
        move = self.data.moves.get(mon.moves[0].move)
        if move is None or move.effect not in ("COUNTER", "MIRROR_COAT") or foe.ability != "PRESSURE":
            return ""
        me, them = f"p{side + 1}a: ", f"p{2 - side}a: "
        used = [i for i, line in enumerate(res.log) if line.startswith(f"|move|{me}")]
        if not used:
            return ""
        after = res.log[used[0] + 1:]
        end = next((i for i, line in enumerate(after) if line.startswith("|move|") or line == "|"), len(after))
        hit = any(line.startswith(f"|-damage|{them}") and "[from]" not in line for line in after[:end])
        return "" if hit else "pressure_failed_counter"

    # -- found by the overnight run (KNOWN_DIFFERENCES 22-28) ------------------
    def _move(self, mon):
        return self.data.moves.get(mon.moves[0].move)

    @staticmethod
    def _sides(diff) -> set[int]:
        return {"PO".index(k[0]) for k, *_ in diff}

    def pressure_status_move(self, state, game_end, res) -> str:
        """Pressure and non-damaging moves.

        Game: Cmd_ppreduce adds Pressure's PP only when gBattlerTarget is a foe
        with Pressure, so MOVE_TARGET_USER moves (weather, Water Sport...) lose
        none; Cmd_tryimprison (PressurePPLoseOnUsingImprison), Perish Song and
        a Magic Coat or Snatch that takes a Pressure user's move
        (PressurePPLose) take one more on their own; a non-Ghost Curse
        (MOVE_TARGET_SELECTED) targets the foe. Showdown deducts for the
        Pokemon in getMoveTargets' pressureTargets: a field move hits the foe,
        Imprison, Curse and Magic Coat target the user. Attributed when only
        PP differs, by one, on a status move whose foe has Pressure, in the
        direction these rules give.
        """
        diff = end_diff(game_end, res.state)
        if not diff or any(not k.endswith(".pp") or abs(g - sd) != 1 for k, g, sd in diff):
            return ""
        for key, g, sd in diff:
            side = "PO".index(key[0])
            mon, foe = state.sides[side].party[0], state.sides[1 - side].party[0]
            move = self._move(mon)
            if move is None or move.power or foe.ability != "PRESSURE":
                return ""
            game_more = g < sd  # the game spent the extra PP
            if move.effect in ("IMPRISON", "PERISH_SONG", "MAGIC_COAT", "SNATCH"):
                ok = game_more
            elif move.effect == "CURSE":
                ok = game_more and "GHOST" not in mon.types
            elif move.target == MOVE_TARGET_USER:
                ok = not game_more
            else:
                ok = False
            if not ok:
                return ""
        return "~pressure_status_move"

    def destiny_bond_multihit(self, state, game_end, res) -> str:
        """Destiny Bond never takes down a multi-hit attacker in the game.

        HITMARKER_DESTINYBOND is set by JumpIfMoveFailed, which accuracycheck
        calls once before BattleScript_MultiHitLoop; the loop's
        movevaluescleanup clears it before every hit, so Cmd_tryfaintmon finds
        none. Showdown's Destiny Bond takes the attacker down. Matched when
        Showdown logs Destiny Bond and only the attacker (alive in the game)
        differs.
        """
        if not any(line.startswith("|-activate|") and line.endswith("|move: Destiny Bond") for line in res.log):
            return ""
        diff = end_diff(game_end, res.state)
        sides = self._sides(diff)
        if len(sides) != 1:
            return ""
        side = sides.pop()
        move = self._move(state.sides[side].party[0])
        if move is None or move.effect not in MULTI_HIT_EFFECTS:
            return ""
        alive = game_end.sides[side].party[0].hp > 0 and res.state.sides[side].party[0].hp == 0
        return "destiny_bond_multihit" if alive else ""

    def spit_up_miss_pp(self, state, game, game_end, res) -> str:
        """A missed Spit Up uses 2 PP in the game.

        BattleScript_EffectSpitUp runs ppreduce, then accuracycheck, whose miss
        path BattleScript_PrintMoveMissed runs attackstring and ppreduce again.
        Showdown spends 1 (and fails Spit Up with nothing stockpiled before any
        accuracy roll). Matched when only the user's PP differs, one less in
        the game, after a game accuracy draw for it.
        """
        diff = end_diff(game_end, res.state)
        if len(diff) != 1 or not diff[0][0].endswith(".pp") or diff[0][1] != diff[0][2] - 1:
            return ""
        side = "PO".index(diff[0][0][0])
        move = self._move(state.sides[side].party[0])
        if move is None or move.effect != "SPIT_UP":
            return ""
        rolled = any(e.label == "accuracy" and e.battler == side for e in game)
        return "spit_up_miss_pp" if rolled else ""

    def sketch_unavailable(self, state, game_end, res) -> str:
        """Sketch fails after the target used Mimic, Transform or Sketch.

        Cmd_mimicattackcopy, Cmd_transformdataexecution and
        Cmd_copymovepermanently set gChosenMove to MOVE_UNAVAILABLE, which
        MOVEEND_UPDATE_LAST_MOVES records in gLastPrintedMoves, and Sketch
        fails on it. Showdown's Sketch copies target.lastMove. Matched when
        only the Sketch user's moves/PP differ and Showdown logs the copy.
        """
        diff = end_diff(game_end, res.state)
        sides = self._sides(diff)
        if len(sides) != 1 or any(not k.endswith((".pp", ".moves")) for k, *_ in diff):
            return ""
        side = sides.pop()
        mon, foe = state.sides[side].party[0], state.sides[1 - side].party[0]
        if mon.moves[0].move != "SKETCH" or foe.moves[0].move not in ("MIMIC", "TRANSFORM", "SKETCH"):
            return ""
        copied = any(line.startswith(f"|-activate|p{side + 1}a: ") and "|move: " in line for line in res.log)
        return "sketch_unavailable" if copied else ""

    def shell_bell_multihit(self, state, game, game_end, res) -> str:
        """Shell Bell heals after each hit of a multi-hit move in the game.

        Cmd_datahpupdate records shellBellDmg only while it is 0, and
        HOLD_EFFECT_SHELL_BELL heals shellBellDmg / 8 (at least 1) and resets
        it; moveendto MOVEEND_NEXT_TARGET runs it after every hit. Showdown
        heals totalDamage / 8 once. Attributed when only the holder's HP
        differs, by at most one per hit.
        """
        diff = end_diff(game_end, res.state)
        if len(diff) != 1 or not diff[0][0].endswith(".hp"):
            return ""
        side = "PO".index(diff[0][0][0])
        mon = state.sides[side].party[0]
        move = self._move(mon)
        if mon.item != "SHELL_BELL" or move is None or move.effect not in MULTI_HIT_EFFECTS:
            return ""
        hits = next((e.raw for e in game if e.label == "multihit" and e.battler == side), 0)
        if move.effect in ("DOUBLE_HIT", "TWINEEDLE"):
            hits = 2
        elif move.effect == "TRIPLE_KICK":
            hits = 3
        return "~shell_bell_multihit" if 0 < abs(diff[0][1] - diff[0][2]) <= hits else ""

    def focus_punch_zero_damage(self, state, res) -> str:
        """A Focus Punch user hit for 0 HP keeps its focus in the game.

        BattleScript_EffectFocusPunch's jumpifnodamage reads
        gProtectStructs[attacker].physicalDmg/specialDmg, set from gHpDealt:
        0 when Focus Band holds a user already at 1 HP. Showdown loses focus on
        any damaging hit. Matched when the user starts at 1 HP and Showdown
        logs its Focus Band, then "cant ... Focus Punch".
        """
        for side, mon in enumerate(s.party[0] for s in state.sides):
            if mon.moves[0].move != "FOCUS_PUNCH" or mon.hp != 1:
                continue
            me = f"p{side + 1}a: "
            band = any(line.startswith(f"|-activate|{me}") and line.endswith("|item: Focus Band") for line in res.log)
            lost = any(line.startswith(f"|cant|{me}") and line.endswith("|Focus Punch") for line in res.log)
            if band and lost:
                return "focus_punch_zero_damage"
        return ""

    def drain_substitute(self, state, game_end, res) -> str:
        """Draining a Substitute: the game rounds down, Showdown up.

        Cmd_negativedamage heals gHpDealt / 2 (at least 1); Showdown's
        substitute onTryPrimaryHit heals Math.ceil(damage * drain). Attributed
        when only the drainer's HP differs, one less in the game, and Showdown
        logs the hit on a Substitute and a drain heal.
        """
        diff = end_diff(game_end, res.state)
        if len(diff) != 1 or not diff[0][0].endswith(".hp") or diff[0][1] != diff[0][2] - 1:
            return ""
        side = "PO".index(diff[0][0][0])
        move = self._move(state.sides[side].party[0])
        if move is None or move.effect not in ("ABSORB", "DREAM_EATER"):
            return ""
        hit_sub = any((line.startswith("|-activate|") and "Substitute|[damage]" in line)
                      or (line.startswith("|-end|") and line.endswith("|Substitute")) for line in res.log)
        drained = any(line.startswith(f"|-heal|p{side + 1}a: ") and "[from] drain" in line for line in res.log)
        return "~drain_substitute" if hit_sub and drained else ""

    def focus_punch_flinch(self, state, game, game_end, res) -> str:
        """Focus Punch user flinched: the game uses no PP, Showdown does.

        The game's flinch check (AtkCanceler_UnableToUseMove) runs before
        Focus Punch's ppreduce. Showdown's focuspunch volatile refuses flinch
        (onTryAddVolatile), so the user loses focus after its PP is spent.
        Attributed when the only difference is that one PP.
        """
        diff = end_diff(game_end, res.state)
        if len(diff) != 1 or not diff[0][0].endswith(".pp"):
            return ""
        side = "PO".index(diff[0][0][0])
        foe = state.sides[1 - side].party[0]
        # Showdown spends one more PP when the foe has Pressure.
        spent = 2 if foe.ability == "PRESSURE" else 1
        if state.sides[side].party[0].moves[0].move != "FOCUS_PUNCH" or diff[0][1] != diff[0][2] + spent:
            return ""
        effect = getattr(self.data.moves.get(foe.moves[0].move), "effect", "")
        flinches = "FLINCH" in effect or effect in {"TWISTER", "SNORE", "FAKE_OUT"}
        kings_rock = any(e.label == "kings_rock" and e.battler == 1 - side for e in game)
        if not (flinches or kings_rock):
            return ""
        lost = any(line.startswith("|cant|") and "Focus Punch" in line for line in res.log)
        return "~focus_punch_flinch" if lost else ""

    def game_accuracy(self, state, e, stages=None) -> int | None:
        """Cmd_accuracycheck's threshold when a stage is in play, else None.

        ``stages``: the state whose accuracy/evasion stages apply (default ``state``).
        """
        attacker = state.sides[e.battler].party[0]
        target = state.sides[1 - e.battler].party[0]
        src = stages or state
        acc = src.sides[e.battler].party[0].stages.get("acc", 0)
        eva = src.sides[1 - e.battler].party[0].stages.get("eva", 0)
        if not (acc or eva):
            return None
        move = self.data.moves.get(ids.moves().name(e.move))
        if move is None or move.accuracy == 0:
            return None
        buff = max(0, min(12, acc + 6 - eva))
        num, den = ACC_STAGE_RATIOS[buff]
        calc = num * move.accuracy // den
        if attacker.ability == "COMPOUND_EYES":
            calc = calc * 130 // 100
        if attacker.ability == "HUSTLE" and move.type in PHYSICAL_TYPES:
            calc = calc * 80 // 100
        item = self.data.items.get(target.item)
        if item and item.hold_effect == "EVASION_UP":
            calc = calc * (100 - item.param) // 100
        return calc

    def damage_causes(self, state, game_end, res) -> list[str]:
        diff = end_diff(game_end, res.state)
        if not diff or any(not k.endswith(".hp") for k, *_ in diff):
            return []
        causes = []
        order = self.residual_order(state, res)
        for key, g, sd in diff:
            side = "PO".index(key[0])
            found = [] if abs(g - sd) > HP_SLACK else self.formula_causes(state, attacker=1 - side)
            if not found and order:
                found = [order]
            if not found:
                # Endeavor and Pain Split set HP from both HPs: the gap the other
                # side's cause made carries over.
                move = self._move(state.sides[1 - side].party[0])
                if move is not None and move.effect in HP_DERIVED_EFFECTS:
                    continue
                return []
            causes += found
        return sorted(set(causes))

    def formula_causes(self, state, attacker: int) -> list[str]:
        atk = state.sides[attacker].party[0]
        dfn = state.sides[1 - attacker].party[0]
        move = self.data.moves.get(atk.moves[0].move)
        if move is None or move.power == 0:
            return []
        out = []
        if move.effect in DMG_MULTIPLIER_EFFECTS:
            # Cmd_damagecalc doubles the finished base damage; Showdown base power.
            out.append("~dmg_multiplier")
        if dfn.ability == "THICK_FAT" and move_type(atk, move) in ("FIRE", "ICE"):
            # CalculateBaseDamage halves Sp. Atk; Showdown (gen4 mod) base power.
            out.append("~thick_fat")
        species = self.data.species.get(dfn.species)
        if species and len(self.data.type_entries(move_type(atk, move), species.types)) >= 2:
            # ModulateDmgByType truncates after each entry; Showdown once.
            out.append("~type_truncation")
        return out

    def residual_order(self, state, res) -> str:
        """DoBattlerEndTurnEffects follows this turn's action order; Showdown speed."""
        if not any(line.startswith("|-damage|") and "[from]" in line for line in res.log):
            return ""
        mons = [s.party[0] for s in state.sides]
        if effective_speed(mons[0]) == effective_speed(mons[1]):
            # A tie: Showdown orders each residual by its sub-order across both
            # mons (all poison before any trapping), the game runs all of one
            # battler's effects, then the other's.
            return "~residual_order"
        prio = [getattr(self.data.moves.get(m.moves[0].move), "priority", 0) for m in mons]
        if prio[0] == prio[1]:
            return ""
        faster = 0 if mons[0].stats["spe"] > mons[1].stats["spe"] else 1
        return "~residual_order" if prio[faster] < prio[1 - faster] else ""

    def residual_decides_battle(self, state, result, res) -> str:
        """#7 / #11 decide who faints first at the end of the turn, then #8 stops the rest.

        Both engines end the battle at the end of the turn, but in a different
        order: the game's first fainting battler ends it before the other's
        residuals (poison, berries, trapping damage) run. Attributed when the
        game's battle ended, residual order applies (priority or a speed tie),
        only residual-touched fields differ (HP, status counter, stages, item),
        and Showdown's log shows end-of-turn effects on a side that differs.
        """
        if not result.outcome:
            return ""
        diff = end_diff(result.state, res.state)
        if not diff or any(k.split(".", 1)[1] not in ("hp", "counter", "stages", "item") for k, *_ in diff):
            return ""
        order = self.residual_order(state, res)
        if not order:
            return ""
        log = res.log
        last_move = max((i for i, line in enumerate(log) if line.startswith("|move|")), default=-1)
        late = [line for line in log[last_move + 1:] if "[from]" in line or line.startswith("|-enditem|")]
        hit = {0 if "|p1a:" in line else 1 for line in late if "|p1a:" in line or "|p2a:" in line}
        return order + "+battle_end_residual" if hit & self._sides(diff) else ""

    def formula_decides_faint(self, state, game_end, res) -> str:
        """A damage-formula cause's small HP gap decided whether a battler fainted.

        #1, #5 and #6 are attributed on HP alone; when the gap is the
        difference between 0 and a few HP, everything after the faint (the
        survivor's move, residuals, PP) differs too. Attributed when one engine
        has a battler at 0 and the other at 1..HP_SLACK, and the foe's move
        has a formula cause.
        """
        for side in (0, 1):
            g, sd = game_end.sides[side].party[0].hp, res.state.sides[side].party[0].hp
            if min(g, sd) == 0 and 0 < max(g, sd) <= HP_SLACK:
                causes = self.formula_causes(state, attacker=1 - side)
                if causes:
                    return "+".join(causes)
        return ""

    def rage_immune(self, state, game_end, res) -> str:
        """Rage into a target it cannot affect still sets rage in the game.

        BattleScript_EffectRage runs ``setmoveeffect MOVE_EFFECT_RAGE`` and
        ``seteffectprimary`` right after ``accuracycheck``, before
        BattleScript_HitFromAtkString's ``typecalc``, so a Ghost (or any
        immunity) still leaves STATUS2_RAGE on the user, and a later hit that
        turn raises its Attack. Showdown's ``self: {volatileStatus: 'rage'}``
        applies only when the move hits. Matched when only the Rage user's
        Attack stage differs, higher in the game, and Showdown logs its Rage
        as having no effect (-immune).
        """
        diff = end_diff(game_end, res.state)
        if not diff or any(not k.endswith(".stages") for k, *_ in diff):
            return ""
        for key, g, sd in diff:
            side = "PO".index(key[0])
            if state.sides[side].party[0].moves[0].move != "RAGE":
                return ""
            gs, ss = dict(g), dict(sd)
            if gs.get("atk", 0) <= ss.get("atk", 0):
                return ""
            if {k: v for k, v in gs.items() if k != "atk"} != {k: v for k, v in ss.items() if k != "atk"}:
                return ""
            me, them = ("p1a", "p2a") if side == 0 else ("p2a", "p1a")
            log = res.log
            i = next((i for i, line in enumerate(log)
                      if line.startswith(f"|move|{me}:") and "|Rage|" in line), None)
            if i is None or not any(line.startswith(f"|-immune|{them}:") for line in log[i + 1:i + 3]):
                return ""
        return "rage_immune"

    @property
    def data(self):
        if self._data is None:
            from .gamedata import GameData
            self._data = GameData.load(self.turn.rom_path, self.turn.sym)
        return self._data

    def _serene(self, state, battler) -> bool:
        return state.sides[battler].party[0].ability == "SERENE_GRACE"
