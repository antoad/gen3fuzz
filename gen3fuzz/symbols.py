"""Load pret .sym files so code can say ``sym.gBattleMons`` instead of an address.

A .sym line looks like ``02023be4 g 00000160 gBattleMons``: address, scope
(``g`` global, ``l`` local), size in bytes, name.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from pathlib import Path

from . import decomp


@dataclass(frozen=True)
class Symbol:
    name: str
    address: int
    size: int
    is_global: bool

    @property
    def end(self) -> int:
        return self.address + self.size


class Symbols:
    """Name and address lookup over one ROM revision's symbol table."""

    def __init__(self, symbols: list[Symbol]):
        self._by_name: dict[str, Symbol] = {}
        for s in symbols:
            # Globals win over locals of the same name; first global wins.
            prev = self._by_name.get(s.name)
            if prev is None or (s.is_global and not prev.is_global):
                self._by_name[s.name] = s
        # Sized symbols sorted by address, for reverse lookup.
        self._sorted = sorted(
            (s for s in symbols if s.size > 0), key=lambda s: (s.address, -s.size)
        )
        self._starts = [s.address for s in self._sorted]

    @classmethod
    def parse(cls, text: str) -> "Symbols":
        out = []
        for line in text.splitlines():
            parts = line.split()
            if len(parts) != 4:
                continue
            addr, scope, size, name = parts
            out.append(Symbol(name, int(addr, 16), int(size, 16), scope == "g"))
        return cls(out)

    @classmethod
    def load(cls, revision: str = decomp.TARGET_REVISION, path: Path | None = None) -> "Symbols":
        path = path or decomp.symbol_path(revision)
        if not path.exists():
            raise FileNotFoundError(
                f"{path} is missing; run `python tools/fetch_decomp.py` first"
            )
        return cls.parse(path.read_text())

    def __getitem__(self, name: str) -> Symbol:
        return self._by_name[name]

    def __getattr__(self, name: str) -> Symbol:
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return self._by_name[name]
        except KeyError:
            raise AttributeError(name) from None

    def __contains__(self, name: str) -> bool:
        return name in self._by_name

    def __len__(self) -> int:
        return len(self._by_name)

    def lookup(self, address: int) -> tuple[Symbol, int] | None:
        """Return the sized symbol containing ``address`` and the offset into it.

        Thumb code addresses have bit 0 set; it is ignored here so a return
        address read from LR resolves to its function.
        """
        address &= ~1 if address >= 0x08000000 else ~0
        i = bisect.bisect_right(self._starts, address) - 1
        while i >= 0:
            s = self._sorted[i]
            if s.address <= address < s.end:
                return s, address - s.address
            if s.address < address and address - s.address > 0x10000:
                break
            i -= 1
        return None
