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

import dataclasses
import hashlib
from dataclasses import dataclass, field

from .. import ids
from ..rngevents import CRIT_FIRST_MOVES, QUICK_CLAW
from ..state import BattleState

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
MOVE_LABELS = {"accuracy", "crit", "damage_roll", "effect_chance"}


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
        unlabelled = [lbl for lbl in unscripted if lbl.startswith("unknown:") or lbl == "speed_tie"]
        if unlabelled:
            return dataclasses.replace(r, outcome="skip", reason="showdown_unlabelled:" + unlabelled[0])
        if not layer.startswith("end"):
            # Different draws, same end state: an RNG-consumption difference.
            return dataclasses.replace(r, outcome="draw_diff", reason=layer + ":" + self.draw_sig(game, res))
        known = (self.battle_end_residual(result, res)
                 or self.known_cause(state, seed, game, layer, result.state))
        if known:
            return dataclasses.replace(r, outcome="known", reason=known)
        return dataclasses.replace(r, outcome="mismatch", reason=layer)

    def compare(self, game, res, game_end: BattleState, script_override=None):
        draws = [d for d in res.raw["draws"] if not d.get("noop")]
        g_labels = [e.label for e in game]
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

    def known_cause(self, state, seed, game, layer, game_end) -> str:
        """Check KNOWN causes by re-running Showdown with that cause removed."""
        # Secondary effects: the game fires on roll <= chance (Cmd_seteffectwithchance),
        # Showdown on roll < chance. Move a boundary roll one down so Showdown reads
        # it the game's way; if everything then matches, that was the only cause.
        if not layer.startswith("end"):
            return ""
        raws, changed = [], False
        for e in game:
            raw = e.raw
            if e.label == "effect_chance":
                chance = self.mapper.secondary_chance(e.move)
                if self._serene(state, e.battler):
                    chance *= 2
                if raw % 100 == chance and raw % 100 > 0:
                    raw -= 1
                    changed = True
            raws.append(raw)
        if not changed:
            return ""
        res = self.showdown(state, seed, to_script(game, raws))
        layer2, _ = self.compare(game, res, game_end)
        return "effect_chance_le" if not layer2 else ""

    def _serene(self, state, battler) -> bool:
        return state.sides[battler].party[0].ability == "SERENE_GRACE"
