"""Run battle turns in Pokemon Showdown through adapters/showdown/engine.mjs.

    with ShowdownEngine() as sd:
        result = sd.run_turn(state, seed=7, choices=("move 1", "move 1"))

One long-lived Node process answers JSON lines, so many turns cost one
startup. Needs Node 18+ and ``npm ci`` in adapters/showdown.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .state import BattleState

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "adapters" / "showdown" / "engine.mjs"


def find_node() -> str | None:
    found = os.environ.get("GEN3FUZZ_NODE") or shutil.which("node")
    if found or sys.platform != "win32":
        return found
    default = Path(r"C:\Program Files\nodejs\node.exe")
    return str(default) if default.exists() else None


@dataclass
class ShowdownResult:
    state: BattleState
    log: list[str]
    seed: str | None
    ended: bool
    winner: str | None
    raw: dict = field(repr=False, default_factory=dict)


class ShowdownError(RuntimeError):
    pass


class ShowdownEngine:
    def __init__(self, node: str | None = None):
        node = node or find_node()
        if node is None:
            raise ShowdownError("node not found; install Node 18+ or set GEN3FUZZ_NODE")
        if not (ENGINE.parent / "node_modules" / "pokemon-showdown").exists():
            raise ShowdownError("run `npm ci` in adapters/showdown first")
        self._proc = subprocess.Popen(
            [node, str(ENGINE)], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1,
        )
        self._next_id = 0
        self.version = self._call({"cmd": "version"})["version"]

    def _call(self, req: dict) -> dict:
        self._next_id += 1
        req = {"id": self._next_id, **req}
        assert self._proc.stdin and self._proc.stdout
        self._proc.stdin.write(json.dumps(req) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise ShowdownError(f"engine exited with code {self._proc.poll()}")
        res = json.loads(line)
        if res.get("id") != req["id"]:
            raise ShowdownError(f"reply id {res.get('id')} for request {req['id']}")
        if not res.get("ok"):
            raise ShowdownError(res.get("error", "unknown error"))
        return res

    def run_turn(self, state: BattleState, seed: int | str,
                 choices: tuple[str, str] = ("move 1", "move 1"),
                 script: list[dict] | None = None,
                 quick_claw_roll: bool | None = None) -> ShowdownResult:
        """``script``: the game's battle draws, [{"label", "raw"}] in order. Showdown's
        own draws come back in ``raw["draws"]`` and unused events in ``raw["unused"]``."""
        req = {
            "cmd": "run_turn", "state": json.loads(state.to_json()),
            "seed": seed, "choices": list(choices),
        }
        if script is not None:
            req["script"] = script
        if quick_claw_roll is not None:
            req["quick_claw_roll"] = quick_claw_roll
        res = self._call(req)
        return ShowdownResult(
            state=BattleState.from_json(json.dumps(res["state"])),
            log=res["log"], seed=res["seed"], ended=res["ended"], winner=res["winner"], raw=res,
        )

    def move_info(self, moves: list[str]) -> dict[str, dict]:
        """{game move name: {"secondary": bool}} from Showdown's gen 3 dex."""
        return self._call({"cmd": "move_info", "moves": list(moves)})["moves"]

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.stdin.close()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()

    def __enter__(self) -> "ShowdownEngine":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
