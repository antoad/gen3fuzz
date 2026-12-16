import pytest

from gen3fuzz import decomp


def _have_decomp() -> bool:
    paths = [decomp.symbol_path(r) for r in decomp.SYMBOL_FILES]
    paths += [decomp.source_path(p) for p in decomp.SOURCE_FILES]
    return all(p.exists() for p in paths)


def pytest_collection_modifyitems(config, items):
    if _have_decomp():
        return
    skip = pytest.mark.skip(reason="decomp files missing; run tools/fetch_decomp.py")
    for item in items:
        if "decomp" in item.keywords:
            item.add_marker(skip)
