"""Make a standalone mGBA savestate that plays out a known-difference case.

    python tools/make_demo_state.py docs/known_differences/focus_band_persists.json
    python tools/make_demo_state.py docs/known_differences/*.json --seeds 300

For each case the golden savestate gets the case's state injected, the mons
are named after their species and redrawn (GameTurn.refresh_display), the RNG
is seeded and the move is chosen. The savestate is taken once both actions
are locked in, so loading it in the mGBA frontend plays the turn with no
input at all, apart from A where a message waits for it (a faint message).

The battle's VBlank callback draws Random() every frame, so the frame on
which a person presses A changes the draws that follow. A seed is accepted
only if pressing A on several unrelated cadences gives the same end state,
and if the runner (gen3fuzz.fuzz.diff.Runner, game traced and compared with
Showdown) gives the case's own verdict for it. The case's seed is tried
first, then 1, 2, ...

Writes local/emerald/demos/<case>.ss0 (the frontend's PNG format, with the golden
state's extdata) and <case>.png (the first screen) plus a JSON summary,
and appends nothing to the repo: local/ is gitignored.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gen3fuzz import decomp  # noqa: E402
from gen3fuzz.emu import savestate  # noqa: E402
from gen3fuzz.emu.battle import PRESS, RELEASE, GameTurn, TurnError  # noqa: E402
from gen3fuzz.emu.coverage import ScriptCoverage  # noqa: E402
from gen3fuzz.fuzz.diff import Runner  # noqa: E402
from gen3fuzz.rngevents import EventMapper  # noqa: E402
from gen3fuzz.showdown import ShowdownEngine  # noqa: E402
from gen3fuzz.state import BattleState  # noqa: E402
from gen3fuzz.structs import BATTLE_POKEMON_SIZE  # noqa: E402

# A pressed for PRESS frames every N frames: unrelated periods, so a seed
# that passes does not depend on when a person presses A.
HUMAN_PERIODS = (9, 23, 41, 67, 113)
HP_OFFSET = 0x28  # struct BattlePokemon.hp


def result_key(r) -> tuple:
    return r.state.to_json(), r.outcome


class DemoMaker:
    def __init__(self, turn: GameTurn, runner: Runner, golden: bytes):
        self.turn, self.runner, self.golden = turn, runner, golden

    def prepare(self, state: BattleState, seed: int) -> None:
        """Golden state, case injected and shown, RNG seeded (as Runner.game)."""
        t = self.turn
        t.emu.load_state(self.golden)
        t.inject(state)  # patched in main(): plain inject, then refresh_display
        t.seed(seed)
        t.emu.write16(t.sym["gRandomTurnNumber"].address, Runner.turn_number(seed))

    def commit(self, state: BattleState, seed: int) -> tuple[bytes, int]:
        self.prepare(state, seed)
        frames = self.turn.run_to_commit()
        return self.turn.emu.save_state(), frames

    def robust(self, snap: bytes, frames: int):
        """End result with run_turn's cadence, or None if a human cadence differs."""
        t = self.turn
        t.emu.load_state(snap)
        reference = t.finish_turn(PRESS + RELEASE, phase=frames)
        for period in HUMAN_PERIODS:
            t.emu.load_state(snap)
            try:
                if result_key(t.finish_turn(period)) != result_key(reference):
                    return None
            except TurnError:
                return None
        return reference


def describe_end(problems: list[str]) -> str:
    return next((p[4:] for p in problems if p.startswith("end ")), "")


def readme(items: list[dict]) -> str:
    """local/emerald/demos/README.md: what each demo shows."""
    out = ["# Demo savestates", "",
           "Load the ROM (Emerald USA) in mGBA, then File > Load State File and pick a",
           "`.ss0`. The turn plays by itself; press A if a message waits. See",
           "`docs/demo_states.md` in the repo for how they are made.", "",
           "The player's HP is on screen. For the opponent's, open Tools > View memory",
           "and watch the 16-bit value at the address given (gBattleMons[1].hp).", "",
           "\"Showdown\" below is what Pokémon Showdown's gen 3 simulator gives for the same",
           "turn and the same random numbers: the value a reader working from the usual",
           "formulas would expect.", ""]
    for s in items:
        out.append(f"## {s['case']}")
        out.append("")
        if not s["ok"]:
            out += [f"No demo: {s.get('why', 'failed')} (verdict {s['verdict']}).", ""]
            continue
        out += [f"File: `{Path(s['file']).name}` (seed {s['seed']}, runner verdict `{s['verdict']}`).", "",
                s["note"] + ("" if s.get("case_seed") in (None, s["seed"]) else
                             " (From the case file: its numbers are for the case's seed, not this one.)"), "",
                f"At the end of the turn: player {s['player']}, opponent {s['opponent']}"
                + (" (the battle ends)." if s["battle_over"] else "."),
                f"Game vs Showdown: {s['end_game_vs_showdown'] or 'same end state; only the random draws differ'}.",
                f"Opponent HP: `{s['hp_addresses']['opponent']}`; player HP: `{s['hp_addresses']['player']}`.", ""]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="+")
    ap.add_argument("--out", type=Path, help="output .ss0 (one case only)")
    ap.add_argument("--seeds", type=int, default=500, help="seeds 1..N tried after the case's own")
    args = ap.parse_args()
    if args.out and len(args.cases) > 1:
        ap.error("--out takes one case")
    rom = decomp.rom_path()
    golden_path = decomp.golden_path()
    outdir = decomp.LOCAL_DIR / "demos"
    outdir.mkdir(parents=True, exist_ok=True)
    summary_path = decomp.LOCAL_DIR / "demos" / "summary.json"
    summary = {s["case"]: s for s in json.loads(summary_path.read_text())} if summary_path.exists() else {}
    with GameTurn(rom) as turn, ShowdownEngine() as sd:
        extdata = turn.emu.load_state_file(golden_path).extdata
        turn._check_turn_start()
        golden = turn.emu.save_state()
        plain = Runner(turn, golden, EventMapper(turn.sym, turn.emu.read),
                       ScriptCoverage(turn.sym, turn.emu.read), sd)
        hp = {side: turn.sym["gBattleMons"].address + side * BATTLE_POKEMON_SIZE + HP_OFFSET
              for side in (0, 1)}
        for case_path in map(Path, args.cases):
            doc = json.loads(case_path.read_text())
            state = BattleState.from_json(json.dumps(doc["state"]))
            want = plain.run(state, doc["seed"])
            name = case_path.stem
            # The demo path: inject, then show the mons (names change text timing).
            original_inject = GameTurn.inject
            turn.inject = lambda st, **kw: (original_inject(turn, st, **kw), turn.refresh_display())
            try:
                maker = DemoMaker(turn, plain, golden)
                found = None
                for seed in [doc["seed"], *range(1, args.seeds + 1)]:
                    r = plain.run(state, seed)
                    if (r.outcome, r.reason) != (want.outcome, want.reason):
                        continue
                    snap, frames = maker.commit(state, seed)
                    end = maker.robust(snap, frames)
                    if end is not None:
                        found = (seed, r, snap, end)
                        break
            finally:
                del turn.inject
            if found is None:
                print(f"{name}: no seed gives {want.outcome} {want.reason} and replays the same "
                      f"whenever A is pressed (tried {args.seeds + 1})")
                summary[name] = {"case": name, "ok": False, "verdict": f"{want.outcome} {want.reason}",
                                 "why": "no robust seed"}
                continue
            seed, r, snap, end = found
            turn.emu.load_state(snap)
            turn.emu.run_frame()  # one idle frame so the screenshot is current
            screen = turn.emu.screen()
            out = args.out or outdir / f"{name}.ss0"
            out.write_bytes(savestate.write_png_state(screen, snap, extdata))
            (out.with_suffix(".png")).write_bytes(savestate.png(*screen))
            # Reload the written file in a fresh emulator and replay it twice.
            with GameTurn(rom) as check:
                keys = set()
                for _ in range(2):
                    check.emu.load_state_file(out)
                    keys.add(result_key(check.finish_turn(HUMAN_PERIODS[1])))
            if keys != {result_key(end)}:
                print(f"{name}: written file does not replay to the same end state")
                summary[name] = {"case": name, "ok": False, "verdict": f"{r.outcome} {r.reason}",
                                 "why": "written file replays differently"}
                continue
            p, o = end.state.sides[0].party[0], end.state.sides[1].party[0]
            item = {
                "case": name, "ok": True, "file": str(out.relative_to(ROOT)), "seed": seed, "case_seed": doc["seed"],
                "verdict": f"{r.outcome} {r.reason}", "note": doc.get("note", ""),
                "player": f"{p.species} {p.hp}/{p.max_hp}", "opponent": f"{o.species} {o.hp}/{o.max_hp}",
                "end_game_vs_showdown": describe_end(r.problems), "battle_over": bool(end.outcome),
                "hp_addresses": {"player": f"{hp[0]:#010x}", "opponent": f"{hp[1]:#010x}"},
            }
            summary[name] = item
            print(f"{name}: seed {seed}, {r.outcome} {r.reason} -> {out.relative_to(ROOT)}")
    items = sorted(summary.values(), key=lambda s: s["case"])
    summary_path.write_text(json.dumps(items, indent=1) + "\n")
    (outdir / "README.md").write_text(readme(items), encoding="utf-8")
    return 0 if all(summary[Path(c).stem]["ok"] for c in args.cases) else 1


if __name__ == "__main__":
    sys.exit(main())
