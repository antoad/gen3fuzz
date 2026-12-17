"""Per-seed comparison of the M1 cases with the game's RNG forced into Showdown.

Each seed runs through gen3fuzz.fuzz.diff.Runner: the game turn is traced,
its battle draws are normalised and become Showdown's scripted PRNG, and the
label sequences and end states are compared. Outcomes: ok, mismatch (end
states differ), draw_diff (same end state, different draws), known
(allowlisted cause), skip.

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

from gen3fuzz import decomp  # noqa: E402
from gen3fuzz.cases.m1 import CASES  # noqa: E402
from gen3fuzz.emu.battle import GameTurn  # noqa: E402
from gen3fuzz.emu.coverage import ScriptCoverage  # noqa: E402
from gen3fuzz.fuzz.diff import Runner  # noqa: E402
from gen3fuzz.rngevents import EventMapper  # noqa: E402
from gen3fuzz.showdown import ShowdownEngine  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=50)
    ap.add_argument("--cases")
    ap.add_argument("--json")
    ap.add_argument("--show", type=int, default=2, help="differing seeds printed per case")
    args = ap.parse_args()
    roms = sorted(decomp.LOCAL_DIR.glob("*.gba"))
    cases = CASES if not args.cases else [c for c in CASES if c.name in args.cases.split(",")]
    rng = random.Random(1)
    out = {}
    with GameTurn(roms[0]) as turn, ShowdownEngine() as sd:
        turn.load(decomp.golden_path())
        runner = Runner(turn, turn.emu.save_state(), EventMapper(turn.sym, turn.emu.read),
                        ScriptCoverage(turn.sym, turn.emu.read), sd)
        for case in cases:
            state = case.build()
            runs = [runner.run(state, rng.getrandbits(32)) for _ in range(args.seeds)]
            kinds = Counter(f"{r.outcome}:{r.reason}" if r.reason else r.outcome for r in runs)
            ok = kinds.pop("ok", 0)
            print(f"{case.name:16s} {ok:3d}/{len(runs)} agree  {dict(kinds) if kinds else ''}")
            for r in [r for r in runs if r.outcome != "ok"][:args.show]:
                print(f"    seed {r.seed:#010x} {r.outcome} {r.reason}")
                for p in r.problems:
                    print(f"      {p}")
            out[case.name] = [r.to_json() for r in runs]
    if args.json:
        Path(args.json).write_text(json.dumps(out, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
