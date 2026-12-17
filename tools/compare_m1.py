"""Run the M1 cases in Emerald and in Showdown and compare outcome distributions.

    python tools/compare_m1.py                       # all cases, 200 game / 2000 Showdown seeds
    python tools/compare_m1.py --cases tackle static --game-seeds 500
    python tools/compare_m1.py --json out.json       # also dump raw bucket counts

Needs the ROM and golden.ss0 in local/, the built emulator extension and
Node with adapters/showdown/node_modules. Game seeds are random 32-bit values
written to gRngValue; Showdown seeds are 0..M-1. Seeds are unrelated across
engines, so only the distributions are compared (forced RNG is M2).

An end state is bucketed by, for each side: HP lost, major status and its
counter, non-zero stat stages and PP left; plus weather and side statuses.
The joint bucket and each field on its own (HP lost, status, stages, PP per
side; weather; side statuses) get a chi-square homogeneity test. A case is
flagged when any of those p-values is under 0.001, or a value appears only in
one engine often enough that the exact chance of that, if both engines
agreed, is under 0.001.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gen3fuzz import decomp  # noqa: E402
from gen3fuzz.cases.m1 import CASES, BY_NAME  # noqa: E402
from gen3fuzz.emu.battle import GameTurn  # noqa: E402
from gen3fuzz.showdown import ShowdownEngine  # noqa: E402
from gen3fuzz.state import BattleState  # noqa: E402
from gen3fuzz.stats import homogeneity  # noqa: E402

P_FLAG = 1e-3


def bucket(start: BattleState, end: BattleState) -> tuple:
    sides = []
    for s0, s1 in zip(start.sides, end.sides):
        a, b = s0.party[0], s1.party[0]
        stages = tuple(sorted((k, v) for k, v in b.stages.items() if v))
        sides.append((a.hp - b.hp, b.status.kind or "-", b.status.counter, stages, b.moves[0].pp))
    return (*sides, end.weather, tuple(s.side_status for s in end.sides))


def fmt_bucket(key: tuple) -> str:
    def side(s):
        lost, kind, counter, stages, pp = s
        out = f"-{lost}hp"
        if kind != "-":
            out += f" {kind}" + (f"{counter}" if counter else "")
        if stages:
            out += " " + ",".join(f"{k}{v:+d}" for k, v in stages)
        return out + f" pp{pp}"
    p, o, weather, side_status = key
    extra = ""
    if weather:
        extra += f" weather={weather:#x}"
    if any(side_status):
        extra += f" side={side_status[0]:#x}/{side_status[1]:#x}"
    return f"P[{side(p)}] O[{side(o)}]{extra}"


def run_game(turn: GameTurn, golden: bytes, state: BattleState, n: int, rng: random.Random) -> Counter:
    counts: Counter = Counter()
    for _ in range(n):
        turn.emu.load_state(golden)
        turn.inject(state)
        turn.seed(rng.getrandbits(32))
        counts[bucket(state, turn.run_turn().state)] += 1
    return counts


def run_showdown(sd: ShowdownEngine, state: BattleState, n: int) -> Counter:
    counts: Counter = Counter()
    for seed in range(n):
        counts[bucket(state, sd.run_turn(state, seed).state)] += 1
    return counts


# Marginals tested on their own: a difference in one field is easier to see
# than in the joint bucket, which spreads 200 game runs over many cells.
MARGINALS = {
    "player hp lost": lambda k: k[0][0], "opponent hp lost": lambda k: k[1][0],
    "player status": lambda k: k[0][1:3], "opponent status": lambda k: k[1][1:3],
    "player stages": lambda k: k[0][3], "opponent stages": lambda k: k[1][3],
    "player pp": lambda k: k[0][4], "opponent pp": lambda k: k[1][4],
    "weather": lambda k: k[2], "side status": lambda k: k[3],
}


def one_sided_p(count: int, n_here: int, n_other: int) -> float:
    """P(all ``count`` hits land in this sample | same distribution), exact."""
    return (n_here / (n_here + n_other)) ** count


def compare(name: str, game: Counter, sd: Counter) -> dict:
    ng, ns = sum(game.values()), sum(sd.values())
    stat, dof, p = homogeneity(game, sd)
    tests = {"joint": p}
    one_sided = []
    for label, part in [("joint", lambda k: k), *MARGINALS.items()]:
        g, d = Counter(), Counter()
        for k, v in game.items():
            g[part(k)] += v
        for k, v in sd.items():
            d[part(k)] += v
        if label != "joint":
            tests[label] = homogeneity(g, d)[2]
        for key in set(g) | set(d):
            if g[key] and not d[key] and one_sided_p(g[key], ng, ns) < P_FLAG:
                one_sided.append((label, "game only", key, g[key]))
            if d[key] and not g[key] and one_sided_p(d[key], ns, ng) < P_FLAG:
                one_sided.append((label, "showdown only", key, d[key]))
    worst = min(tests, key=tests.get)
    return {"name": name, "chi2": stat, "dof": dof, "p": p, "tests": tests,
            "worst": worst, "p_min": tests[worst], "one_sided": one_sided,
            "flagged": tests[worst] < P_FLAG or bool(one_sided)}


def print_case(case, game: Counter, sd: Counter, result: dict) -> None:
    ng, ns = sum(game.values()), sum(sd.values())
    flag = "FLAG" if result["flagged"] else "ok"
    print(f"\n== {case.name}: {case.about}  [{flag}] joint p={result['p']:.3g}, "
          f"lowest p={result['p_min']:.3g} ({result['worst']})")
    for label, kind, key, count in result["one_sided"]:
        print(f"  ! {label}: {key} seen {count}x, {kind}")
    keys = sorted(set(game) | set(sd), key=lambda k: -(game[k] / ng + sd[k] / ns))
    for key in keys:
        mark = ""
        if not game[key]:
            mark = "  <- showdown only"
        elif not sd[key]:
            mark = "  <- game only"
        print(f"  {100 * game[key] / ng:5.1f}%  {100 * sd[key] / ns:5.1f}%  {fmt_bucket(key)}{mark}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", nargs="*", default=[c.name for c in CASES])
    ap.add_argument("--game-seeds", type=int, default=200)
    ap.add_argument("--sd-seeds", type=int, default=2000)
    ap.add_argument("--rom", type=Path, default=None)
    ap.add_argument("--golden", type=Path, default=decomp.golden_path())
    ap.add_argument("--rng-seed", type=int, default=20261216, help="seeds the game-seed generator")
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()

    rom = args.rom or decomp.rom_path()
    cases = [BY_NAME[n] for n in args.cases]
    results, dump = [], {}
    t_game = t_sd = 0.0
    with GameTurn(rom) as turn, ShowdownEngine() as sd:
        turn.load(args.golden)
        golden = turn.emu.save_state()
        print(f"game seeds {args.game_seeds}, showdown seeds {args.sd_seeds} (pokemon-showdown {sd.version})")
        print("columns: game%  showdown%  bucket (P = player, O = opponent; HP lost, status, stages, PP left)")
        for case in cases:
            state = case.build()
            rng = random.Random(f"{args.rng_seed}:{case.name}")
            t0 = time.time()
            game = run_game(turn, golden, state, args.game_seeds, rng)
            t1 = time.time()
            sdc = run_showdown(sd, state, args.sd_seeds)
            t2 = time.time()
            t_game += t1 - t0
            t_sd += t2 - t1
            result = compare(case.name, game, sdc)
            results.append(result)
            print_case(case, game, sdc, result)
            dump[case.name] = {"game": [[k, v] for k, v in game.items()],
                               "showdown": [[k, v] for k, v in sdc.items()],
                               "tests": result["tests"]}
            sys.stdout.flush()
    print(f"\nruntime: game {t_game:.0f}s, showdown {t_sd:.0f}s")
    print("\nsummary:")
    for r in results:
        note = "FLAG" if r["flagged"] else "ok"
        print(f"  {r['name']:16s} joint p={r['p']:<8.3g} lowest p={r['p_min']:<8.3g} "
              f"({r['worst']}) {note}" + (f"  one-sided: {len(r['one_sided'])}" if r["one_sided"] else ""))
    if args.json:
        args.json.write_text(json.dumps(dump, indent=1))
    return 1 if any(r["flagged"] for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
