"""Pinned locations of pret/pokeemerald files that gen3fuzz depends on.

The decomp is the source of truth for RAM addresses (the .sym files on its
``symbols`` branch) and for game constants (headers on ``master``). Files are
fetched on demand into ``third_party/decomp/`` by ``tools/fetch_decomp.py``;
nothing from the decomp is needed at runtime except what has been generated
into ``gen3fuzz/data/``.
"""

from __future__ import annotations

from pathlib import Path

REPO = "pret/pokeemerald"

# Commit on the ``symbols`` branch holding pokeemerald.sym.
SYMBOLS_COMMIT = "34801648e774770df81fe27968075429778ebe31"
# Commit on ``master`` used for headers and source.
SOURCE_COMMIT = "6794a61d4d2d1efdc5a8002bd0fd05ac2a06f516"

# The ROM gen3fuzz targets: Pokemon Emerald (USA). Its symbol table and the
# hash that ``rom.require_revision`` expects.
TARGET_REVISION = "emerald"

# Symbol file for each supported ROM revision.
SYMBOL_FILES = {
    "emerald": "pokeemerald.sym",
}

# The user's ROM and golden savestate (gitignored).
LOCAL_DIR_NAME = "emerald"

# Source files read by tools/gen_tables.py and by the layout tests.
SOURCE_FILES = [
    "include/pokemon.h",
    "src/pokemon.c",
    "include/constants/species.h",
    "include/constants/moves.h",
    "include/constants/items.h",
    "include/constants/abilities.h",
    "include/constants/pokemon.h",
    "include/constants/battle.h",
    "include/constants/battle_move_effects.h",
    "include/constants/hold_effects.h",
]

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "third_party" / "decomp" / "pokeemerald"
LOCAL_DIR = ROOT / "local" / LOCAL_DIR_NAME


def rom_path() -> Path:
    """The Emerald ROM in local/emerald/ (the first .gba there)."""
    roms = sorted(LOCAL_DIR.glob("*.gba"))
    if not roms:
        raise FileNotFoundError(f"no .gba in {LOCAL_DIR}")
    return roms[0]


def golden_path() -> Path:
    return LOCAL_DIR / "golden.ss0"


def raw_url(commit: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{REPO}/{commit}/{path}"


def symbol_path(revision: str) -> Path:
    return CACHE_DIR / "symbols" / SYMBOL_FILES[revision]


def source_path(path: str) -> Path:
    return CACHE_DIR / "source" / path
