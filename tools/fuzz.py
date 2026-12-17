"""Run the M3 fuzz loop on several workers, one emulator and one Showdown each.

    python tools/fuzz.py --workers 14 --minutes 30 [--out findings] [--illegal]

Workers share corpus entries that add coverage through the parent process.
Progress goes to stdout every --tick seconds; the summary (turn rate, corpus,
coverage growth, skips by reason, deduplicated findings) to <out>/report.json.
Findings are JSON case files under <out>/ (draw-only differences under
<out>/draw_diff/, allowlisted ones under <out>/known/).
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import queue
import random
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def worker(index: int, args, inbox, outbox) -> None:
    from gen3fuzz.cases.m1 import CASES
    from gen3fuzz.emu.battle import GameTurn
    from gen3fuzz.emu.coverage import ScriptCoverage
    from gen3fuzz.fuzz.diff import Runner
    from gen3fuzz.fuzz.gamedata import GameData
    from gen3fuzz.fuzz.loop import Fuzzer
    from gen3fuzz.fuzz.mutate import Mutator
    from gen3fuzz.rngevents import EventMapper
    from gen3fuzz.showdown import ShowdownEngine

    rom = sorted((ROOT / "local").glob("*.gba"))[0]
    rng = random.Random(args.seed * 1000 + index)
    with GameTurn(rom) as turn, ShowdownEngine() as sd:
        turn.load(ROOT / "local" / "golden.ss0")
        golden = turn.emu.save_state()
        runner = Runner(turn, golden, EventMapper(turn.sym, turn.emu.read),
                        ScriptCoverage(turn.sym, turn.emu.read), sd)
        mutator = Mutator(GameData.load(rom, turn.sym), rng, illegal=args.illegal)
        fz = Fuzzer(runner, mutator, rng, Path(args.out), seeds_per_case=args.seeds_per_case)
        fz.seed_corpus([(c.name, c.build()) for c in CASES])
        for _ in range(args.random_seeds):
            fz.corpus.append(type(fz.corpus[0])(mutator.random_state(), 1, "random"))
        sent = set()

        def tick(f: Fuzzer) -> None:
            while True:
                try:
                    state_json, feats = inbox.get_nowait()
                except queue.Empty:
                    break
                f.offer(state_json, feats)
            new_feats = [list(x) for x in f.coverage - sent]
            sent.update(f.coverage)
            outbox.put(("tick", index, dict(f.stats), len(f.corpus), new_feats,
                        f.new_entries[:], f.new_findings[:]))
            f.new_entries.clear()
            f.new_findings.clear()

        from gen3fuzz.fuzz.loop import run_for

        run_for(fz, args.minutes * 60, on_tick=tick, tick=args.tick)
        tick(fz)
    outbox.put(("done", index))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 2))
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--out", default=str(ROOT / "findings"))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--seeds-per-case", type=int, default=2)
    ap.add_argument("--random-seeds", type=int, default=20, help="random states added to each corpus")
    ap.add_argument("--illegal", action="store_true", help="allow any ability on any species")
    ap.add_argument("--tick", type=float, default=30)
    args = ap.parse_args()
    Path(args.out).mkdir(parents=True, exist_ok=True)

    ctx = mp.get_context("spawn")
    inboxes = [ctx.Queue() for _ in range(args.workers)]
    outbox = ctx.Queue()
    procs = [ctx.Process(target=worker, args=(i, args, inboxes[i], outbox), daemon=True)
             for i in range(args.workers)]
    for p in procs:
        p.start()
    start = time.time()
    stats: dict[int, dict] = {}
    corpus: dict[int, int] = {}
    coverage: set = set()
    timeline = []
    findings: dict[str, dict] = {}
    done = 0
    last_print = 0.0
    while done < args.workers:
        try:
            msg = outbox.get(timeout=60)
        except queue.Empty:
            if not any(p.is_alive() for p in procs):
                break
            continue
        if msg[0] == "done":
            done += 1
            continue
        _, i, st, ncorpus, feats, entries, new_findings = msg
        stats[i], corpus[i] = st, ncorpus
        coverage.update(tuple(f) for f in feats)
        for state_json, efeats in entries:
            for j, box in enumerate(inboxes):
                if j != i:
                    box.put((state_json, efeats))
        for f in new_findings:
            findings.setdefault(f["signature"], f)
        total = sum((Counter(s) for s in stats.values()), Counter())
        elapsed = time.time() - start
        if elapsed - last_print >= args.tick or done:
            last_print = elapsed
            timeline.append({"t": round(elapsed), "turns": total["turns"], "coverage": len(coverage),
                             "corpus": sum(corpus.values())})
            print(f"[{elapsed/60:5.1f} min] turns {total['turns']} ({total['turns']/elapsed:.1f}/s) "
                  f"coverage {len(coverage)} corpus {sum(corpus.values())} "
                  f"mismatch sigs {sum(1 for f in findings.values() if f['outcome'] == 'mismatch')}",
                  flush=True)
    for p in procs:
        p.join(timeout=30)
    total = sum((Counter(s) for s in stats.values()), Counter())
    elapsed = time.time() - start
    report = {
        "workers": args.workers, "seconds": round(elapsed), "turns": total["turns"],
        "turns_per_sec": round(total["turns"] / elapsed, 2), "coverage": len(coverage),
        "coverage_by_kind": dict(Counter(f[0] for f in coverage)),
        "corpus_per_worker": corpus, "timeline": timeline,
        "outcomes": {k: v for k, v in total.items() if k.startswith("outcome:")},
        "skips": dict(Counter({k: v for k, v in total.items() if k.startswith("skip:")}).most_common()),
        "differences": dict(Counter({k: v for k, v in total.items()
                                     if k.startswith(("mismatch:", "draw_diff:", "known:"))}).most_common()),
        "findings": sorted(findings.values(), key=lambda f: (f["outcome"], f["signature"])),
    }
    (Path(args.out) / "report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k not in ("findings", "timeline")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
