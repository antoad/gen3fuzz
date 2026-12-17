"""Identify a Gen 3 ROM from its header and hash.

The harness only reads the user's ROM from local/; it never ships or writes one.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from . import decomp

# From pret/pokeemerald's rom.sha1.
KNOWN_SHA1 = {
    "f3ae088181bf583e55daf962a92bb46f4f1d07b7": "emerald",
}

GAME_CODES = {"BPEE": "emerald", "BPRE": "firered", "BPGE": "leafgreen"}


@dataclass(frozen=True)
class RomInfo:
    title: str
    game_code: str
    version: int
    sha1: str

    @property
    def revision(self) -> str | None:
        """``emerald`` when the hash matches a known clean dump."""
        return KNOWN_SHA1.get(self.sha1)


def parse_header(data: bytes) -> RomInfo:
    if len(data) < 0xC0:
        raise ValueError("file is too small to be a GBA ROM")
    title = data[0xA0:0xAC].rstrip(b"\0").decode("ascii", "replace")
    code = data[0xAC:0xB0].decode("ascii", "replace")
    version = data[0xBC]
    return RomInfo(title, code, version, hashlib.sha1(data).hexdigest())


def identify(path: Path) -> RomInfo:
    return parse_header(path.read_bytes())


def require_revision(path: Path, expected: str = decomp.TARGET_REVISION) -> RomInfo:
    """Raise unless ``path`` is the expected clean ROM revision."""
    info = identify(path)
    if info.revision != expected:
        game = GAME_CODES.get(info.game_code, info.game_code)
        raise ValueError(
            f"{path.name}: expected {expected}, got {game} version {info.version} "
            f"(sha1 {info.sha1}); addresses would not match"
        )
    return info
