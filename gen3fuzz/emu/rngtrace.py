"""Record every Random() call the game makes, labelled by caller.

    with RngTracer(turn) as trace:
        turn.run_turn()
    for call in trace.calls:
        print(call.frame, call.caller, hex(call.value))

A breakpoint on ``Random`` fires before its first instruction: LR is the
return address in the caller, gRngValue still holds the old state.
Random() advances the state with the ISO C LCG and returns the high half
(src/random.c), so the value is computed rather than read back; ``verify``
checks that once against r0 at the return address.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from .battle import GameTurn

RAND_MULT = 1103515245
RAND_ADD = 24691  # ISO_RANDOMIZE1 in include/random.h


def lcg_next(state: int) -> int:
    return (RAND_MULT * state + RAND_ADD) & 0xFFFFFFFF


@dataclass(frozen=True)
class RngCall:
    frame: int
    caller: str  # function containing LR, "name+0xoff" when not at its start
    function: str  # caller without the offset
    lr: int
    state_before: int

    @property
    def state_after(self) -> int:
        return lcg_next(self.state_before)

    @property
    def value(self) -> int:
        return self.state_after >> 16


class RngTracer:
    def __init__(self, turn: GameTurn, verify: bool = True, capture=None):
        """``capture(emu)`` runs at each call; its results go in ``contexts``."""
        self.turn = turn
        self.emu = turn.emu
        self.sym = turn.sym
        self.random = self.sym["Random"].address
        self.rng_addr = self.sym["gRngValue"].address
        self.calls: list[RngCall] = []
        self._verify = verify
        self.verified: bool | None = None
        self._capture = capture
        self.contexts: list = []

    def _on_random(self, emu, pc) -> None:
        lr = emu.reg(14)
        hit = self.sym.lookup(lr & ~1)
        if hit is None:
            caller = function = f"{lr:#010x}"
        else:
            symbol, offset = hit
            function = symbol.name
            caller = f"{symbol.name}+{offset:#x}"
        call = RngCall(emu.frame, caller, function, lr, emu.read32(self.rng_addr))
        self.calls.append(call)
        if self._capture is not None:
            self.contexts.append(self._capture(emu))
        if self._verify and self.verified is None:
            ret = lr & ~1

            def check(emu2, pc2, call=call, ret=ret):
                self.verified = (emu2.reg(0) & 0xFFFF) == call.value
                emu2.clear_breakpoint(ret)

            emu.set_breakpoint(ret, check)

    def __enter__(self) -> "RngTracer":
        self.emu.set_breakpoint(self.random, self._on_random)
        return self

    def __exit__(self, *exc) -> None:
        self.emu.clear_breakpoints()

    def by_function(self) -> Counter:
        return Counter(c.function for c in self.calls)


def trace_events(turn: GameTurn, mapper=None, coverage=None, **run_args):
    """Run one turn under the tracer and return (TurnResult, EventList, tracer).

    With ``coverage`` (an emu.coverage.ScriptCoverage) the executed battle
    script commands are recorded in it as well.
    """
    from ..rngevents import EventMapper

    if mapper is None:
        mapper = EventMapper(turn.sym, turn.emu.read)
    capture = lambda emu: mapper.context(emu.read8, emu.read16)
    with RngTracer(turn, capture=capture, verify=False) as tracer:
        if coverage is not None:
            coverage.install(turn.emu)
        result = turn.run_turn(**run_args)
    return result, mapper.to_events(tracer.calls, tracer.contexts), tracer
