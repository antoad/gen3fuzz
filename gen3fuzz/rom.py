"""Identify a FireRed/LeafGreen ROM from its header and hash.

The harness only reads the user's ROM from local/; it never ships or writes one.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from . import decomp

# From pret/pokefirered's *.sha1 files.
KNOWN_SHA1 = {
    "41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc": "firered_rev0",
    "dd5945db9b930750cb39d00c84da8571feebf417": "firered_rev1",
}

GAME_CODES = {"BPRE": "firered", "BPGE": "leafgreen"}


@dataclass(frozen=True)
class RomInfo:
    title: str
    game_code: str
    version: int
    sha1: str

    @property
    def revision(self) -> str | None:
        """``firered_rev1`` etc. when the hash matches a known clean dump."""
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
