"""Python face of the libmgba shim (see shim.h).

    emu = Emulator(rom_path)
    emu.load_state_file("local/emerald/golden.ss0")
    raw = emu.read(sym.gBattleMons.address, sym.gBattleMons.size)
    emu.run_frames(60)

Addresses come from gen3fuzz.symbols, never literals.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable

from . import savestate

try:
    from ._mgba import ffi, lib
except ImportError as exc:  # pragma: no cover - depends on local build
    raise ImportError(
        "gen3fuzz.emu._mgba is not built; run `python gen3fuzz/emu/_build.py` "
        "with MGBA_DIR set (docs/emulator.md)"
    ) from exc

# GBA work RAM regions, for hashing whole-machine state cheaply.
EWRAM = (0x02000000, 0x40000)
IWRAM = (0x03000000, 0x8000)


class EmulatorError(RuntimeError):
    pass


class Emulator:
    def __init__(self, rom_path: str | Path):
        handle = lib.emu_open(str(rom_path).encode("utf-8"))
        if handle == ffi.NULL:
            raise EmulatorError(f"could not open {rom_path}: {self.log() or 'no log'}")
        self._h = handle
        self.state_size = lib.emu_state_size(handle)
        self._breaks: dict[int, Callable[["Emulator", int], None]] = {}
        self._pc = ffi.new("uint32_t*")
        self.log()  # drop load-time chatter

    # -- lifecycle -------------------------------------------------------
    def close(self) -> None:
        if self._h is not None:
            lib.emu_close(self._h)
            self._h = None

    def __enter__(self) -> "Emulator":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()

    @staticmethod
    def log() -> str:
        """mGBA warnings and errors since the last call."""
        return ffi.string(lib.emu_log()).decode("utf-8", "replace")

    def reset(self) -> None:
        lib.emu_reset(self._h)

    # -- savestates ------------------------------------------------------
    def load_state(self, state: bytes) -> None:
        if not lib.emu_load_state(self._h, state, len(state)):
            raise EmulatorError(f"core rejected savestate: {self.log() or 'no log'}")

    def save_state(self) -> bytes:
        buf = ffi.new("uint8_t[]", self.state_size)
        if not lib.emu_save_state(self._h, buf, self.state_size):
            raise EmulatorError(f"saveState failed: {self.log() or 'no log'}")
        return bytes(ffi.buffer(buf))

    def load_state_file(self, path: str | Path) -> savestate.StateFile:
        sf = savestate.read(Path(path), self.state_size)
        self.load_state(sf.state)
        return sf

    # -- execution -------------------------------------------------------
    def set_keys(self, keys: int) -> None:
        lib.emu_set_keys(self._h, keys)

    def run_frame(self) -> None:
        """Run to the end of the frame, calling breakpoint handlers on the way."""
        if not self._breaks:
            lib.emu_run_frame(self._h)
            return
        while lib.emu_run_until_break(self._h, self._pc):
            pc = self._pc[0]
            handler = self._breaks.get(pc)
            if handler is not None:
                handler(self, pc)

    def run_frames(self, n: int) -> None:
        for _ in range(n):
            self.run_frame()

    # -- breakpoints -----------------------------------------------------
    def set_breakpoint(self, addr: int, handler: Callable[["Emulator", int], None]) -> None:
        """Call ``handler(emu, addr)`` before the instruction at ``addr`` runs.

        ``addr`` is the instruction address without the Thumb bit. While any
        breakpoint is set the CPU single-steps, which is much slower.
        """
        addr &= ~1
        lib.emu_set_breakpoint(self._h, addr)
        self._breaks[addr] = handler

    def clear_breakpoint(self, addr: int) -> None:
        addr &= ~1
        lib.emu_clear_breakpoint(self._h, addr)
        self._breaks.pop(addr, None)

    def clear_breakpoints(self) -> None:
        lib.emu_clear_breakpoints(self._h)
        self._breaks.clear()

    def reg(self, n: int) -> int:
        """r0-r15 (r15 is the pipelined PC); 16 is CPSR."""
        return lib.emu_read_reg(self._h, n)

    def write_reg(self, n: int, value: int) -> None:
        """Set r0-r14, or r15 to an instruction address (pipeline refilled)."""
        lib.emu_write_reg(self._h, n, value & 0xFFFFFFFF)

    def call_at(self, trap: int, calls: list[tuple[int, tuple[int, ...]]],
                max_frames: int = 10) -> list[int]:
        """Call Thumb functions in the game the next time it reaches ``trap``.

        ``trap`` is a Thumb instruction the game runs in normal (thread) code,
        such as a function entry its main loop calls every frame. There each
        ``(function, args)`` is called in turn: r0-r3 set from ``args``, LR
        pointing back at ``trap``; the call is over when ``trap`` is reached
        again with the same stack pointer. Registers r0-r15 are then put back
        and the game carries on from ``trap``. Returns each call's r0.
        """
        trap &= ~1
        results: list[int] = []

        def handler(emu: "Emulator", pc: int) -> None:
            if len(results) == len(calls):
                return
            saved = [self.reg(i) for i in range(15)]
            for func, args in calls:
                for i, a in enumerate(args):
                    self.write_reg(i, a)
                self.write_reg(14, trap | 1)
                self.write_reg(15, func & ~1)
                while not (lib.emu_run_until_break(self._h, self._pc)
                           and self._pc[0] == trap and self.reg(13) == saved[13]):
                    pass
                results.append(self.reg(0))
            for i, v in enumerate(saved):
                self.write_reg(i, v)
            self.write_reg(15, trap)

        self.set_breakpoint(trap, handler)
        try:
            for _ in range(max_frames):
                self.run_frame()
                if len(results) == len(calls):
                    break
        finally:
            self.clear_breakpoint(trap)
        if len(results) != len(calls):
            raise EmulatorError(f"trap {trap:#x} not reached in {max_frames} frames")
        return results

    def screen(self) -> tuple[int, int, bytes]:
        """The last frame as (width, height, RGB bytes)."""
        w, h = 240, 160
        buf = ffi.new("uint8_t[]", w * h * 4)
        if not lib.emu_screen(self._h, buf, w * h * 4):
            raise EmulatorError("screen buffer too small")
        rgbx = bytes(ffi.buffer(buf))
        rgb = bytearray(w * h * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = rgbx[0::4], rgbx[1::4], rgbx[2::4]
        return w, h, bytes(rgb)

    @property
    def frame(self) -> int:
        return lib.emu_frame_counter(self._h)

    # -- memory ----------------------------------------------------------
    def read8(self, addr: int) -> int:
        return lib.emu_read8(self._h, addr)

    def read16(self, addr: int) -> int:
        return lib.emu_read16(self._h, addr)

    def read32(self, addr: int) -> int:
        return lib.emu_read32(self._h, addr)

    def write8(self, addr: int, value: int) -> None:
        lib.emu_write8(self._h, addr, value)

    def write16(self, addr: int, value: int) -> None:
        lib.emu_write16(self._h, addr, value)

    def write32(self, addr: int, value: int) -> None:
        lib.emu_write32(self._h, addr, value)

    def read(self, addr: int, length: int) -> bytes:
        buf = ffi.new("uint8_t[]", length)
        lib.emu_read_block(self._h, addr, buf, length)
        return bytes(ffi.buffer(buf))

    def write(self, addr: int, data: bytes) -> None:
        lib.emu_write_block(self._h, addr, data, len(data))

    def ram_hash(self) -> str:
        h = hashlib.sha256()
        for addr, size in (EWRAM, IWRAM):
            h.update(self.read(addr, size))
        return h.hexdigest()
