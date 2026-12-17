"""Which battle script commands a turn executes.

The battle engine runs its scripts through ``gBattleScriptingCommandsTable``
from five places (RunBattleScriptCommands and friends, src/battle_main.c and
src/battle_util.c). Each calls the table entry through a ``_call_via_rN``
veneer. A breakpoint on those BL instructions reads the command byte at
``gBattlescriptCurrInstr`` and checks rN really is that command's function,
so other indirect calls in the same functions are not counted.

A command that waits (waitmessage, waitstate...) is dispatched again every
frame until it moves on; repeats at the same script address are collapsed.
"""

from __future__ import annotations

from ..rngevents import _bl_targets

DISPATCHERS = (
    "HandleTurnActionSelectionState",
    "HandleEndTurn_FinishBattle",
    "RunBattleScriptCommands_PopCallbacksStack",
    "RunBattleScriptCommands",
    "HandleAction_RunBattleScript",
)
THUMB_BL_SIZE = 4


class ScriptCoverage:
    def __init__(self, sym, read):
        self.sym = sym
        table = sym["gBattleScriptingCommandsTable"]
        raw = read(table.address, table.size)
        self.table = [int.from_bytes(raw[i:i + 4], "little") & ~1 for i in range(0, len(raw), 4)]
        self.names = []
        for addr in self.table:
            hit = sym.lookup(addr)
            self.names.append(hit[0].name if hit and hit[1] == 0 else f"{addr:#x}")
        veneers = {sym[f"_call_via_r{n}"].address & ~1: n for n in range(15)
                   if f"_call_via_r{n}" in sym}
        self.sites: dict[int, int] = {}  # BL address -> register
        for name in DISPATCHERS:
            f = sym[name]
            start = f.address & ~1
            for ret, target in _bl_targets(read(start, f.size), start):
                if target in veneers:
                    self.sites[ret - THUMB_BL_SIZE] = veneers[target]
        if not self.sites:
            raise ValueError("no battle script dispatch sites found")
        self.instr_addr = sym["gBattlescriptCurrInstr"].address
        self.commands: list[int] = []
        self._last_ptr = None

    def _on_dispatch(self, emu, pc) -> None:
        ptr = emu.read32(self.instr_addr)
        if ptr == self._last_ptr:
            return
        cmd = emu.read8(ptr)
        if cmd < len(self.table) and (emu.reg(self.sites[pc]) & ~1) == self.table[cmd]:
            self._last_ptr = ptr
            self.commands.append(cmd)

    def install(self, emu) -> None:
        self.commands = []
        self._last_ptr = None
        for addr in self.sites:
            emu.set_breakpoint(addr, self._on_dispatch)

    def command_names(self) -> list[str]:
        return [self.names[c] for c in self.commands]

    def features(self) -> set:
        """Commands and command bigrams, for coverage."""
        out = {("cmd", c) for c in self.commands}
        out |= {("pair", a, b) for a, b in zip(self.commands, self.commands[1:])}
        return out
