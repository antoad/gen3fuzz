"""Pinned locations of pret/pokefirered files that gen3fuzz depends on.

The decomp is the source of truth for RAM addresses (the .sym files on its
``symbols`` branch) and for game constants (headers on ``master``). Files are
fetched on demand into ``third_party/decomp/`` by ``tools/fetch_decomp.py``;
nothing from the decomp is needed at runtime except what has been generated
into ``gen3fuzz/data/``.
"""

from __future__ import annotations

from pathlib import Path

REPO = "pret/pokefirered"

# Commit on the ``symbols`` branch holding pokefirered*.sym.
SYMBOLS_COMMIT = "3b401eaf14f193946899eb7c056d5ac02a470126"
# Commit on ``master`` used for headers and source.
SOURCE_COMMIT = "ce6406d8c2eaf46d543c8a2606de0c3cb1951982"

# The ROM revision gen3fuzz targets by default: FireRed (USA) 1.0. Both
# revisions are supported; this only picks the default symbol table and the
# hash that ``rom.require_revision`` expects.
TARGET_REVISION = "firered_rev0"

# Symbol file for each supported ROM revision.
SYMBOL_FILES = {
    "firered_rev0": "pokefirered.sym",
    "firered_rev1": "pokefirered_rev1.sym",
}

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
CACHE_DIR = ROOT / "third_party" / "decomp"


def raw_url(commit: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{REPO}/{commit}/{path}"


def symbol_path(revision: str) -> Path:
    return CACHE_DIR / "symbols" / SYMBOL_FILES[revision]


def source_path(path: str) -> Path:
    return CACHE_DIR / "source" / path
