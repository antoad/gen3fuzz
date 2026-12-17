"""Generate gen3fuzz/data/game_constants.json from the decomp headers.

Usage: python tools/fetch_decomp.py && python tools/gen_tables.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gen3fuzz import decomp  # noqa: E402

DEFINE = re.compile(r"^#define\s+([A-Z_][A-Z0-9_]*)\s+(.+?)\s*(?://.*)?$")
SAFE = re.compile(r"^[0-9a-fA-FxX\s()|&<>+\-*~]+$")

# Table name -> (header, prefix, names to drop)
TABLES = {
    "species": ("species.h", "SPECIES_", {"SPECIES_EGG"}),
    "moves": ("moves.h", "MOVE_", {"MOVE_UNAVAILABLE"}),
    "items": ("items.h", "ITEM_", set()),
    "abilities": ("abilities.h", "ABILITY_", set()),
    "types": ("pokemon.h", "TYPE_", set()),
    "status1": ("battle.h", "STATUS1_", set()),
    "status2": ("battle.h", "STATUS2_", set()),
    "status3": ("battle.h", "STATUS3_", set()),
    "side_status": ("battle.h", "SIDE_STATUS_", set()),
    "weather": ("battle.h", "B_WEATHER_", set()),
    "battle_type": ("battle.h", "BATTLE_TYPE_", set()),
    "battle_outcome": ("battle.h", "B_OUTCOME_", set()),
    "move_effect": ("battle_move_effects.h", "EFFECT_", set()),
    "hold_effect": ("hold_effects.h", "HOLD_EFFECT_", set()),
}

# Defines that are counts or ranges, not identities.
SKIP = re.compile(r"(^NUM_|_COUNT$|^FIRST_|^LAST_|_START$|_END$|^ITEMS_COUNT|^MOVES_COUNT)")


ENUM = re.compile(r"\benum\s*\w*\s*\{(.*?)\}\s*;", re.S)
MEMBER = re.compile(r"^([A-Z_][A-Z0-9_]*)\s*(?:=\s*(.+))?$")


def header_text(path: Path) -> str:
    """The header with enum members rewritten as #defines (pokeemerald's
    items.h is an enum), so one parser reads both styles."""
    text = path.read_text()
    extra = []
    for block in ENUM.findall(text):
        block = re.sub(r"//.*", "", block)
        block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
        prev = None
        for item in block.split(","):
            m = MEMBER.match(item.strip())
            if not m:
                continue
            name, expr = m.group(1), m.group(2)
            if expr is None:
                expr = "0" if prev is None else f"({prev}) + 1"
            extra.append(f"#define {name} {expr}")
            prev = name
    return text + "\n" + "\n".join(extra) + "\n"


def read_defines(paths: list[Path]) -> dict[str, int]:
    raw: dict[str, str] = {}
    for p in paths:
        for line in header_text(p).splitlines():
            m = DEFINE.match(line.strip())
            if m and "(" not in m.group(1):
                raw[m.group(1)] = m.group(2)
    values: dict[str, int] = {}
    # Resolve iteratively so defines may refer to earlier ones.
    for _ in range(10):
        progress = False
        for name, expr in raw.items():
            if name in values:
                continue
            sub = re.sub(
                r"\b[A-Z_][A-Z0-9_]*\b",
                lambda m: str(values[m.group(0)]) if m.group(0) in values else m.group(0),
                expr,
            )
            if SAFE.match(sub):
                try:
                    values[name] = int(eval(sub, {"__builtins__": {}}))  # noqa: S307
                    progress = True
                except Exception:
                    pass
        if not progress:
            break
    return values


def main() -> None:
    headers = [decomp.source_path(p) for p in decomp.SOURCE_FILES]
    missing = [str(p) for p in headers if not p.exists()]
    if missing:
        sys.exit(f"missing headers {missing}; run tools/fetch_decomp.py first")
    values = read_defines(headers)
    out: dict[str, object] = {
        "_source": f"{decomp.REPO}@{decomp.SOURCE_COMMIT}",
    }
    for table, (header, prefix, drop) in TABLES.items():
        names = {}
        text = header_text(decomp.source_path(f"include/constants/{header}"))
        for line in text.splitlines():
            m = DEFINE.match(line.strip())
            if not m:
                continue
            name = m.group(1)
            if not name.startswith(prefix) or name in drop or name not in values:
                continue
            short = name[len(prefix):]
            if SKIP.search(short) or SKIP.search(name):
                continue
            names[short] = values[name]
        out[table] = names
    dest = decomp.ROOT / "gen3fuzz" / "data" / "game_constants.json"
    dest.write_text(json.dumps(out, indent=1) + "\n")
    print(f"wrote {dest} ({', '.join(f'{k}={len(v)}' for k, v in out.items() if isinstance(v, dict))})")


if __name__ == "__main__":
    main()
