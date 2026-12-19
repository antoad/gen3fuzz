# Building the emulator extension

gen3fuzz drives mGBA through a small C shim (`gen3fuzz/emu/shim.c`) compiled
with cffi against a static libmgba. mGBA's own Python bindings are not used:
their build assumes a Unix toolchain and they do not expose the debugger.

## Linux (Ubuntu)

`tools/setup_linux.sh` does every step below: it builds a static libmgba in
`../mgba`, makes `.venv`, builds the extension, runs `npm ci` for the
Showdown adapter and fetches the decomp files. `INSTALL_PACKAGES=1` first
installs the toolchain with apt (`build-essential cmake git python3-venv
python3-dev nodejs npm`); `MGBA_DIR` puts mGBA elsewhere.

```
INSTALL_PACKAGES=1 tools/setup_linux.sh
.venv/bin/pytest
```

By hand, the mGBA configure is the Windows one below with the default
generator, `-DCMAKE_BUILD_TYPE=Release` and
`-DCMAKE_POSITION_INDEPENDENT_CODE=ON` (the static library is linked into a
shared Python extension, so it must be built with `-fPIC`), into
`$MGBA_DIR/build`:

```
cmake -S ../mgba -B ../mgba/build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_POSITION_INDEPENDENT_CODE=ON <the -D options from step 1>
cmake --build ../mgba/build -j
MGBA_DIR=../mgba .venv/bin/python gen3fuzz/emu/_build.py
```

This writes `gen3fuzz/emu/_mgba.cpython-3XX-x86_64-linux-gnu.so`
(gitignored). Tested on Ubuntu 26.04 (gcc 15, CMake 4.2, Python 3.14,
Node 22).

## Requirements (Windows)

* Visual Studio 2022 with the C++ workload (MSVC 14.4x, Windows SDK)
* CMake 3.x or 4.x
* Python 3.12 with `pip install -e .[dev,emu]`

## 1. Build libmgba

mGBA is kept outside this repo. Tag 0.10.5:

```
git clone --depth 1 --branch 0.10.5 https://github.com/mgba-emu/mgba.git ../mgba
cmake -S ../mgba -B ../mgba/build-msvc -G "Visual Studio 17 2022" -A x64 ^
  -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DLIBMGBA_ONLY=ON -DM_CORE_GB=OFF ^
  -DBUILD_STATIC=ON -DBUILD_SHARED=OFF -DUSE_DEBUGGERS=ON -DENABLE_SCRIPTING=OFF ^
  -DUSE_FFMPEG=OFF -DUSE_ZLIB=OFF -DUSE_PNG=OFF -DUSE_LIBZIP=OFF -DUSE_MINIZIP=OFF ^
  -DUSE_SQLITE3=OFF -DUSE_ELF=OFF -DUSE_LUA=OFF -DUSE_EDITLINE=OFF -DUSE_EPOXY=OFF ^
  -DUSE_DISCORD_RPC=OFF
cmake --build ../mgba/build-msvc --config Release
```

* `CMAKE_POLICY_VERSION_MINIMUM=3.5` is needed with CMake 4, which rejects
  mGBA's old `cmake_minimum_required`.
* `LIBMGBA_ONLY=ON` skips the frontends; without it Windows configure stops
  with "Windows requires epoxy module!".
* zlib and libpng are off, so savestate PNG containers are unpacked in Python
  (`gen3fuzz/emu/savestate.py`).

## 2. Build the extension

```
set MGBA_DIR=C:\path\to\mgba
python gen3fuzz/emu/_build.py
```

`MGBA_BUILD` overrides the build folder (default `$MGBA_DIR/build-msvc` on
Windows, `$MGBA_DIR/build` elsewhere).
This writes `gen3fuzz/emu/_mgba.cp312-win_amd64.pyd` (gitignored).

## 3. Check

```
python -m pytest -m rom
```

needs the ROM and `golden.ss0` in `local/emerald/`.

## Savestates

`.ss0`-`.ss9` files from the mGBA frontend are PNGs: the screenshot, the
zlib-compressed core state in a `gbAs` chunk, and `gbAx` extdata chunks
(save memory and others). Only the core state is loaded; extdata is kept on
the returned `StateFile` but not applied.

## Breakpoints

`Emulator.set_breakpoint(addr, handler)` stops before the instruction at
`addr` (no Thumb bit) and calls `handler(emu, addr)`; `emu.reg(n)` reads r0-r15
and CPSR (16). The shim attaches mGBA's ARM debugger on first use. While any
breakpoint is set the CPU single-steps; with none set `run_frame` is the plain
full-speed path.
