"""Download the pinned pret/pokefirered files into third_party/decomp/.

Usage: python tools/fetch_decomp.py
"""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gen3fuzz import decomp  # noqa: E402


def fetch(url: str, dest: Path) -> None:
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"fetching {url}")
    with urllib.request.urlopen(url, timeout=60) as resp:
        data = resp.read()
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(dest)


def main() -> None:
    for revision, name in decomp.SYMBOL_FILES.items():
        fetch(decomp.raw_url(decomp.SYMBOLS_COMMIT, name), decomp.symbol_path(revision))
    for path in decomp.SOURCE_FILES:
        fetch(decomp.raw_url(decomp.SOURCE_COMMIT, path), decomp.source_path(path))


if __name__ == "__main__":
    main()
