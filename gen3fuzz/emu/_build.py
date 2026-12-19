"""Build the ``gen3fuzz.emu._mgba`` cffi extension against a static libmgba.

Set ``MGBA_DIR`` to an mGBA source checkout (tag 0.10.5) that has been
configured and built as a static library into ``$MGBA_DIR/build-msvc`` on
Windows or ``$MGBA_DIR/build`` elsewhere (override with ``MGBA_BUILD``); see
docs/emulator.md. Then:

    python gen3fuzz/emu/_build.py

The extension lands next to this file and is gitignored.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

from cffi import FFI

HERE = Path(__file__).resolve().parent


def _paths() -> tuple[Path, Path, Path]:
    try:
        src = Path(os.environ["MGBA_DIR"]).resolve()
    except KeyError:
        sys.exit("set MGBA_DIR to the mGBA source checkout (see docs/emulator.md)")
    default_build = src / ("build-msvc" if sys.platform == "win32" else "build")
    build = Path(os.environ.get("MGBA_BUILD", default_build)).resolve()
    candidates = [build / "Release" / "mgba.lib", build / "libmgba.a", build / "mgba.lib"]
    lib = next((c for c in candidates if c.exists()), None)
    if lib is None:
        sys.exit(f"no static libmgba under {build}; build mGBA first (docs/emulator.md)")
    return src, build, lib


def cdef_source() -> str:
    """shim.h with the include guard stripped, for ffi.cdef."""
    text = (HERE / "shim.h").read_text()
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))


def make_ffi() -> FFI:
    src, build, lib = _paths()
    ffi = FFI()
    ffi.cdef(cdef_source())
    defines = [("BUILD_STATIC", None), ("M_CORE_GBA", None)]
    libraries: list[str] = []
    extra_link: list[str] = [str(lib)]
    if sys.platform == "win32":
        defines += [("_WIN32_WINNT", "0x0600"), ("NOMINMAX", None),
                    ("WIN32_LEAN_AND_MEAN", None), ("_UNICODE", None), ("UNICODE", None)]
        libraries += ["ws2_32", "shlwapi", "user32", "shell32", "ole32"]
    else:
        # libmgba.a must be built with -fPIC (CMAKE_POSITION_INDEPENDENT_CODE=ON)
        # to link into the shared extension; it needs libm and pthreads.
        libraries += ["m", "pthread"]
    ffi.set_source(
        "gen3fuzz.emu._mgba",
        '#include "shim.h"',
        sources=[str(HERE / "shim.c")],
        include_dirs=[str(HERE), str(src / "include"), str(build / "include")],
        define_macros=defines,
        libraries=libraries,
        extra_link_args=extra_link,
    )
    return ffi


if __name__ == "__main__":
    ffi = make_ffi()
    # Compile from the repo root so the module path gen3fuzz.emu._mgba resolves.
    os.chdir(HERE.parent.parent)
    built = Path(ffi.compile(tmpdir=str(HERE.parent.parent / "build" / "cffi"), verbose=False))
    dest = HERE / built.name
    shutil.copy2(built, dest)
    print(dest)
