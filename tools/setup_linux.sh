#!/usr/bin/env bash
# Set up gen3fuzz on Linux (tested on Ubuntu 26.04): build a static libmgba,
# make a venv, build the cffi extension, install the Showdown adapter and
# fetch the pinned decomp files. Safe to re-run; finished steps are skipped.
#
#   tools/setup_linux.sh              # mGBA goes to ../mgba
#   MGBA_DIR=/opt/mgba tools/setup_linux.sh
#   INSTALL_PACKAGES=1 tools/setup_linux.sh   # apt-get the toolchain first (sudo)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MGBA_DIR="${MGBA_DIR:-$(dirname "$ROOT")/mgba}"
MGBA_TAG=0.10.5
JOBS="${JOBS:-$(nproc)}"

if [[ "${INSTALL_PACKAGES:-0}" == 1 ]]; then
  sudo apt-get update
  sudo apt-get install -y build-essential cmake git python3-venv python3-dev nodejs npm
fi

for tool in cc cmake git python3 node npm; do
  command -v "$tool" >/dev/null || { echo "missing $tool (try INSTALL_PACKAGES=1)" >&2; exit 1; }
done

# 1. Static libmgba, position independent so it links into the extension.
if [[ ! -f "$MGBA_DIR/build/libmgba.a" ]]; then
  [[ -d "$MGBA_DIR" ]] || git clone --depth 1 --branch "$MGBA_TAG" https://github.com/mgba-emu/mgba.git "$MGBA_DIR"
  cmake -S "$MGBA_DIR" -B "$MGBA_DIR/build" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
    -DLIBMGBA_ONLY=ON -DM_CORE_GB=OFF -DBUILD_STATIC=ON -DBUILD_SHARED=OFF \
    -DUSE_DEBUGGERS=ON -DENABLE_SCRIPTING=OFF -DUSE_FFMPEG=OFF -DUSE_ZLIB=OFF \
    -DUSE_PNG=OFF -DUSE_LIBZIP=OFF -DUSE_MINIZIP=OFF -DUSE_SQLITE3=OFF -DUSE_ELF=OFF \
    -DUSE_LUA=OFF -DUSE_EDITLINE=OFF -DUSE_EPOXY=OFF -DUSE_DISCORD_RPC=OFF
  cmake --build "$MGBA_DIR/build" -j "$JOBS"
fi

# 2. Python venv with the dev and emu extras.
cd "$ROOT"
[[ -d .venv ]] || python3 -m venv .venv
.venv/bin/pip install -q -e ".[dev,emu]"

# 3. The cffi extension.
MGBA_DIR="$MGBA_DIR" .venv/bin/python gen3fuzz/emu/_build.py

# 4. Showdown adapter and decomp files.
(cd adapters/showdown && npm ci --no-audit --no-fund)
.venv/bin/python tools/fetch_decomp.py

echo
echo "Done. Put the Emerald ROM and golden.ss0 in local/emerald/, then:"
echo "  .venv/bin/pytest            # everything"
echo "  .venv/bin/pytest -m 'not rom'  # without the ROM"
