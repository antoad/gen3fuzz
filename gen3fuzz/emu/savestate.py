"""Read mGBA savestate files (.ss0-.ss9) into the core's raw state bytes.

The mGBA frontend writes a savestate as a PNG: the screenshot in the image
data, the zlib-compressed core state in a private ``gbAs`` chunk, and extra
data (save memory, RTC, cheats, metadata) in ``gbAx`` chunks. Builds without
libpng write the raw state instead, possibly followed by extdata. Our libmgba
is built without libpng or zlib, so the container is unpacked here and only
the raw state is handed to the core. Extdata is not applied: flash save data
does not affect a battle in progress.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass
class StateFile:
    format: str  # "png" or "raw"
    state: bytes
    extdata: dict[int, bytes] = field(default_factory=dict)


def _png_chunks(data: bytes):
    pos = len(PNG_SIGNATURE)
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        yield kind, data[pos + 8:pos + 8 + length]
        pos += 12 + length  # length, type, data, crc
        if kind == b"IEND":
            break


def parse(data: bytes, state_size: int) -> StateFile:
    if data.startswith(PNG_SIGNATURE):
        state = None
        extdata: dict[int, bytes] = {}
        for kind, body in _png_chunks(data):
            if kind == b"gbAs":
                state = zlib.decompress(body)
            elif kind == b"gbAx":
                tag, size = struct.unpack("<II", body[:8])
                extdata[tag] = zlib.decompress(body[8:])[:size]
        if state is None:
            raise ValueError("PNG savestate has no gbAs chunk")
        if len(state) != state_size:
            raise ValueError(f"state is {len(state)} bytes, core expects {state_size}")
        return StateFile("png", state, extdata)
    if len(data) < state_size:
        raise ValueError(f"raw savestate is {len(data)} bytes, core expects {state_size}")
    return StateFile("raw", data[:state_size])


def read(path: Path, state_size: int) -> StateFile:
    return parse(Path(path).read_bytes(), state_size)


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(width: int, height: int, rgb: bytes) -> bytes:
    """An RGB image as PNG bytes."""
    rows = b"".join(b"\0" + rgb[y * width * 3:(y + 1) * width * 3] for y in range(height))
    return (PNG_SIGNATURE + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows, 9)) + _chunk(b"IEND", b""))


def write_png_state(screen: tuple[int, int, bytes], state: bytes,
                    extdata: dict[int, bytes] | None = None) -> bytes:
    """A savestate in the mGBA frontend's own format: the screenshot PNG with
    the zlib-compressed core state in a ``gbAs`` chunk and each extdata item
    (tag, data) in a ``gbAx`` chunk, before IEND."""
    image = png(*screen)
    end = image.rindex(b"IEND") - 4
    chunks = _chunk(b"gbAs", zlib.compress(state, 9))
    for tag, data in (extdata or {}).items():
        chunks += _chunk(b"gbAx", struct.pack("<II", tag, len(data)) + zlib.compress(data, 9))
    return image[:end] + chunks + image[end:]
