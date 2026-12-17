"""Coverage-guided fuzz loop over one-turn singles cases.

Each step picks a corpus entry (weighted toward interesting, little-used
ones), mutates it (fuzz.mutate), runs it for a few seeds in the game (traced)
and in Showdown (scripted with the game's draws, fuzz.diff), and keeps it if
it reached a coverage feature no earlier case did: a battle script command, a
pair of consecutive commands, an RNG event label, or a Showdown protocol
message kind with its effect.

Differences are deduplicated by SeedResult.signature, shrunk toward a plainer
case while the same difference persists, and saved as JSON under findings/.
"""

from __future__ import annotations

import copy
import hashlib
import json
import random
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..state import BattleState, MajorStatus
from .diff import Runner, SeedResult
from .mutate import Mutator

FINDING_OUTCOMES = ("mismatch",)
EXAMPLE_OUTCOMES = ("draw_diff", "known")


@dataclass
class Entry:
    state: BattleState
    interest: int
    origin: str
    picks: int = 0


@dataclass
class Fuzzer:
    runner: Runner
    mutator: Mutator
    rng: random.Random
    out_dir: Path
    seeds_per_case: int = 2
    corpus: list[Entry] = field(default_factory=list)
    coverage: set = field(default_factory=set)
    stats: Counter = field(default_factory=Counter)
    signatures: set = field(default_factory=set)
    new_entries: list[tuple[str, list]] = field(default_factory=list)  # for other workers
    new_findings: list[dict] = field(default_factory=list)

    # -- corpus ----------------------------------------------------------------
    def seed_corpus(self, states: list[tuple[str, BattleState]]) -> None:
        for name, state in states:
            state = self.mutator.finish(copy.deepcopy(state))
            results = self.evaluate(state, f"seed:{name}")
            feats = set().union(*(r.features for r in results))
            self.coverage |= feats
            self.corpus.append(Entry(state, max(r.interest for r in results), f"seed:{name}"))

    def offer(self, state_json: str, features: list) -> bool:
        """A case another worker found: keep it if it adds coverage here."""
        feats = {tuple(f) for f in features}
        if feats <= self.coverage:
            return False
        self.coverage |= feats
        self.corpus.append(Entry(BattleState.from_json(state_json), len(feats), "shared"))
        return True

    def pick(self) -> Entry:
        weights = [(1 + e.interest) / (1 + e.picks) for e in self.corpus]
        entry = self.rng.choices(self.corpus, weights)[0]
        entry.picks += 1
        return entry

    # -- one step ----------------------------------------------------------------
    def step(self) -> None:
        parent = self.pick()
        state, ops = self.mutator.mutate(parent.state)
        results = self.evaluate(state, "+".join(ops))
        feats = set().union(*(r.features for r in results)) if results else set()
        fresh = feats - self.coverage
        if fresh:
            self.coverage |= feats
            interest = max(r.interest for r in results) + len(fresh)
            self.corpus.append(Entry(state, interest, "+".join(ops)))
            self.new_entries.append((state.to_json(), [list(f) for f in feats]))
            self.stats["corpus_added"] += 1

    def evaluate(self, state: BattleState, origin: str) -> list[SeedResult]:
        results = []
        for _ in range(self.seeds_per_case):
            seed = self.rng.getrandbits(32)
            r = self.runner.run(state, seed)
            self.stats["turns"] += 1
            self.stats[f"outcome:{r.outcome}"] += 1
            if r.outcome == "skip":
                self.stats[f"skip:{r.reason}"] += 1
                continue
            results.append(r)
            if r.outcome in FINDING_OUTCOMES or r.outcome in EXAMPLE_OUTCOMES:
                self.record(state, r, origin)
        return results

    # -- findings ----------------------------------------------------------------
    def record(self, state: BattleState, r: SeedResult, origin: str) -> None:
        sig = r.signature(state)
        self.stats[f"{r.outcome}:{r.reason.split(':')[0] if r.outcome != 'mismatch' else r.reason}"] += 1
        if sig in self.signatures:
            return
        self.signatures.add(sig)
        sub = {"mismatch": "", "draw_diff": "draw_diff", "known": "known"}[r.outcome]
        path = self.out_dir / sub / f"{hashlib.sha1(sig.encode()).hexdigest()[:12]}.json"
        if path.exists():
            return
        shrunk, shrunk_result, steps = (state, r, [])
        if r.outcome == "mismatch":
            shrunk, shrunk_result, steps = self.shrink(state, r)
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            "signature": sig, "outcome": r.outcome, "reason": r.reason, "origin": origin,
            "seed": r.seed, "choices": ["move 1", "move 1"],
            "state": json.loads(state.to_json()), "result": r.to_json(),
            "shrunk": {"steps": steps, "state": json.loads(shrunk.to_json()), "result": shrunk_result.to_json()},
        }
        path.write_text(json.dumps(doc, indent=1, default=str))
        self.new_findings.append({"signature": sig, "path": str(path), "outcome": r.outcome})

    def shrink(self, state: BattleState, r: SeedResult):
        """Reset fields toward a plain case while the same difference stays."""
        target = r.reason.split("+")[0]
        steps = []
        for name, simplify in SIMPLIFICATIONS:
            for side in (0, 1):
                trial = copy.deepcopy(state)
                if simplify(trial.sides[side].party[0]) is False:
                    continue
                trial = self.mutator.finish(trial)
                if trial.to_json() == state.to_json():
                    continue
                r2 = self.runner.run(trial, r.seed)
                self.stats["shrink_runs"] += 1
                if r2.outcome == "mismatch" and r2.reason.split("+")[0] == target:
                    state, r = trial, r2
                    steps.append(f"{name}[{side}]")
        return state, r, steps


def _no_item(m):
    if m.item == "NONE":
        return False
    m.item = "NONE"


def _no_status(m):
    if m.status.kind is None:
        return False
    m.status = MajorStatus()


def _no_stages(m):
    if not any(m.stages.values()):
        return False
    m.stages = {k: 0 for k in m.stages}


def _full_hp(m):
    if m.hp == m.max_hp:
        return False
    m.hp = m.max_hp


def _no_status2(m):
    if not m.status2:
        return False
    m.status2 = 0


SIMPLIFICATIONS = [
    ("item", _no_item), ("status", _no_status), ("stages", _no_stages),
    ("status2", _no_status2), ("hp", _full_hp),
]


def run_for(fuzzer: Fuzzer, seconds: float, on_tick=None, tick: float = 15.0) -> None:
    end = time.time() + seconds
    last = time.time()
    while time.time() < end:
        fuzzer.step()
        if on_tick and time.time() - last >= tick:
            on_tick(fuzzer)
            last = time.time()
