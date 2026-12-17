"""The savestate container, without the emulator or a ROM."""

from gen3fuzz.emu import savestate


def test_png_state_round_trip():
    state = bytes(range(256)) * 40
    screen = (4, 2, bytes(range(24)))
    extdata = {2: b"save" * 8, 257: b"meta"}
    data = savestate.write_png_state(screen, state, extdata)
    assert data.startswith(savestate.PNG_SIGNATURE)
    sf = savestate.parse(data, len(state))
    assert sf.format == "png" and sf.state == state and sf.extdata == extdata
    kinds = [k for k, _ in savestate._png_chunks(data)]
    assert kinds[0] == b"IHDR" and kinds[-1] == b"IEND"


def test_png_is_valid_rgb():
    import struct
    import zlib

    w, h, rgb = 3, 2, bytes(range(18))
    chunks = dict(savestate._png_chunks(savestate.png(w, h, rgb)))
    assert struct.unpack(">II", chunks[b"IHDR"][:8]) == (w, h)
    rows = zlib.decompress(chunks[b"IDAT"])
    assert rows == b"\0" + rgb[:9] + b"\0" + rgb[9:]
