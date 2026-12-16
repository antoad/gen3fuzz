"""Per-seed comparison of the M1 cases with the game's RNG forced into Showdown.

For each case and seed: run the turn in the game under the Random() tracer,
turn the battle draws into labelled events (gen3fuzz/rngevents.py), drop the
draws Showdown has no counterpart for (EventMapper.normalize), and run the
same turn in Showdown with those events as its scripted PRNG. A seed agrees
when both draw sequences have the same labels in the same order, every
Showdown draw was scripted, and the end states fall in the same bucket
(tools/compare_m1.bucket).

    python tools/exact_m1.py --seeds 50 [--cases tackle,static] [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from compare_m1 import bucket, fmt_bucket  # noqa: E402
from gen3fuzz.cases.m1 import CASES  # noqa: E402
from gen3fuzz.emu.battle import GameTurn  # noqa: E402
from gen3fuzz.emu.rngtrace import trace_events  # noqa: E402
from gen3fuzz.rngevents import CRIT_FIRST_MOVES, EventMapper  # noqa: E402
from gen3fuzz.showdown import ShowdownEngine  # noqa: E402


def run_seed(turn, golden, mapper, sd, state, seed):
    turn.emu.load_state(golden)
    turn.inject(state)
    turn.seed(seed)
    result, events, _ = trace_events(turn, mapper)
    game = mapper.normalize(events.events)
    script = [{"label": e.label, "raw": e.raw} for e in game]
    res = sd.run_turn(state, seed, script=script)
    draws = res.raw["draws"]
    g_labels = [e.label for e in game]
    s_labels = [d["label"] for d in draws]
    gb, sb = bucket(state, result.state), bucket(state, res.state)
    problems = []
    if not events.exact:
        problems.append("inexact game draws: " + ",".join(
            events.unknown + [e.label for e in events.events if not e.exact]))
    # Explosion/Self-Destruct: the game drew crit and damage_roll before its
    # accuracy check (see rngevents); Showdown skips both on a miss.
    unused = list(res.raw["unused"])
    acc_miss = any(d["label"] == "accuracy" and d["result"] is False for d in draws)
    if acc_miss and any(e.move in CRIT_FIRST_MOVES for e in game):
        for label in ("crit", "damage_roll"):
            if label in unused and g_labels.count(label) > s_labels.count(label):
                unused.remove(label)
                i = len(g_labels) - 1 - g_labels[::-1].index(label)
                del g_labels[i]
    if g_labels != s_labels:
        problems.append(f"labels game={g_labels} showdown={s_labels}")
    if unused:
        problems.append(f"unused game draws {unused}")
    unscripted = [d["label"] for d in draws if not d["scripted"]]
    if unscripted:
        problems.append(f"unscripted showdown draws {unscripted}")
    if gb != sb:
        problems.append(f"end game {fmt_bucket(gb)} | showdown {fmt_bucket(sb)}")
    return {
        "seed": seed, "ok": not problems, "problems": problems,
        "game": [(e.label, e.battler, e.decision, e.raw) for e in game],
        "showdown": [(d["label"], d["call"], d["args"], d["result"]) for d in draws],
        "game_end": fmt_bucket(gb), "showdown_end": fmt_bucket(sb),
        "log": res.log,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=50)
    ap.add_argument("--cases")
    ap.add_argument("--json")
    ap.add_argument("--show", type=int, default=2, help="mismatching seeds printed per case")
    args = ap.parse_args()
    roms = sorted((ROOT / "local").glob("*.gba"))
    cases = CASES if not args.cases else [c for c in CASES if c.name in args.cases.split(",")]
    rng = random.Random(1)
    out = {}
    with GameTurn(roms[0]) as turn, ShowdownEngine() as sd:
        turn.load(ROOT / "local" / "golden.ss0")
        golden = turn.emu.save_state()
        mapper = EventMapper(turn.sym, turn.emu.read)
        for case in cases:
            state = case.build()
            runs = [run_seed(turn, golden, mapper, sd, state, rng.getrandbits(32)) for _ in range(args.seeds)]
            bad = [r for r in runs if not r["ok"]]
            kinds = Counter(p.split(" ")[0] + " " + p.split(" ")[1] for r in bad for p in r["problems"])
            print(f"{case.name:16s} {len(runs) - len(bad):3d}/{len(runs)} agree  {dict(kinds) if kinds else ''}")
            for r in bad[:args.show]:
                print(f"    seed {r['seed']:#010x}")
                for p in r["problems"]:
                    print(f"      {p}")
            out[case.name] = runs
    if args.json:
        Path(args.json).write_text(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
