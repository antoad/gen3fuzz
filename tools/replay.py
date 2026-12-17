"""Re-run a fuzz finding (or any saved case) and print both engines' draws and logs.

    python tools/replay.py findings/abcd.json [--original] [--seed N]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gen3fuzz import decomp  # noqa: E402
from gen3fuzz.emu.battle import GameTurn  # noqa: E402
from gen3fuzz.emu.coverage import ScriptCoverage  # noqa: E402
from gen3fuzz.fuzz.diff import Runner  # noqa: E402
from gen3fuzz.rngevents import EventMapper  # noqa: E402
from gen3fuzz.showdown import ShowdownEngine  # noqa: E402
from gen3fuzz.state import BattleState  # noqa: E402


def describe(state: BattleState) -> str:
    out = []
    for i, s in enumerate(state.sides):
        m = s.party[0]
        out.append(f"{'PO'[i]}: {m.species} L{m.level} {m.moves[0].move} pp{m.moves[0].pp} {m.ability} "
                   f"{m.item} {m.status.kind or '-'}{m.status.counter or ''} hp {m.hp}/{m.max_hp} "
                   f"stats {m.stats} stages {{{', '.join(f'{k}{v:+d}' for k, v in m.stages.items() if v)}}} "
                   f"status2 {m.status2:#x}")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--original", action="store_true", help="the unshrunk state")
    ap.add_argument("--seed", type=int)
    args = ap.parse_args()
    doc = json.loads(Path(args.case).read_text())
    key = "state" if args.original or "shrunk" not in doc else None
    state = BattleState.from_json(json.dumps(doc["state"] if key else doc["shrunk"]["state"]))
    seed = args.seed if args.seed is not None else doc["seed"]
    with GameTurn(decomp.rom_path()) as turn, ShowdownEngine() as sd:
        turn.load(decomp.golden_path())
        runner = Runner(turn, turn.emu.save_state(), EventMapper(turn.sym, turn.emu.read),
                        ScriptCoverage(turn.sym, turn.emu.read), sd)
        r = runner.run(state, seed)
    print(describe(state))
    print(f"seed {seed}: {r.outcome} {r.reason}")
    for p in r.problems:
        print("  ", p)
    print("game draws:")
    for e in r.game_events:
        print("   ", e)
    print("showdown draws:")
    for d in r.showdown_draws:
        print("   ", d)
    print("game commands:", " ".join(c.removeprefix("Cmd_") for c in r.commands))
    print("showdown log:")
    print("\n".join("   " + line for line in r.log))
    return 0


if __name__ == "__main__":
    sys.exit(main())
