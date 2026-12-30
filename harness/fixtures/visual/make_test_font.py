#!/usr/bin/env python3
"""Generate a minimal, OS-independent TrueType font from the OpenType spec.

Builds `OdinTestFont` (1000 UPM, ascent=800, descent=-200) with exact square
1em-wide glyphs for ASCII 0x20..0x7E (space has empty outline, others are
distinct crisp blocks/bars) so visual reftests never depend on host fonts.
"""
from __future__ import annotations

import pathlib
import struct


def _pad4(data: bytes) -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + b"\x00" * (4 - rem)


def _checksum(data: bytes) -> int:
    padded = _pad4(data)
    total = 0
    for i in range(0, len(padded), 4):
        total = (total + struct.unpack("!I", padded[i:i + 4])[0]) & 0xFFFFFFFF
    return total


def _rect_glyph(x0: int, y0: int, x1: int, y1: int) -> bytes:
    """Simple TrueType glyph with one clockwise rectangular contour."""
    pts = [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]
    xs: list[int] = []
    ys: list[int] = []
    px = py = 0
    for x, y in pts:
        xs.append(x - px)
        ys.append(y - py)
        px, py = x, y
    flags = bytes([0x01] * 4)  # on-curve, 16-bit deltas
    x_bytes = b"".join(struct.pack("!h", d) for d in xs)
    y_bytes = b"".join(struct.pack("!h", d) for d in ys)
    return struct.pack("!hhhhh", 1, x0, y0, x1, y1) + struct.pack("!HH", 3, 0) + flags + x_bytes + y_bytes


def build_font_bytes(family: str = "OdinTestFont") -> bytes:
    upm = 1000
    ascent = 800
    descent = -200
    chars = list(range(0x20, 0x7F))
    num_glyphs = 1 + len(chars)  # glyph 0 = .notdef

    # Build glyf + loca + hmtx
    glyf = bytearray()
    loca_offsets = [0]
    hmtx = bytearray()

    # Glyph 0: .notdef (hollow/solid box 1000x800)
    g0 = _rect_glyph(0, -200, 1000, 800)
    glyf.extend(g0)
    if len(glyf) % 2:
        glyf.append(0)
    loca_offsets.append(len(glyf))
    hmtx.extend(struct.pack("!Hh", upm, 0))

    for cp in chars:
        if cp == 0x20:
            glyph = b""
        elif cp in (ord("p"), ord("q"), ord("g"), ord("y")):
            glyph = _rect_glyph(0, -200, 1000, 600)
        elif cp in (ord("a"), ord("x"), ord("e"), ord("o")):
            glyph = _rect_glyph(0, 0, 1000, 600)
        elif cp == ord("-"):
            glyph = _rect_glyph(0, 250, 1000, 450)
        else:
            # Distinct full-em square block (like Ahem) for deterministic box tests
            glyph = _rect_glyph(0, -200, 1000, 800)
        glyf.extend(glyph)
        if len(glyf) % 2:
            glyf.append(0)
        loca_offsets.append(len(glyf))
        hmtx.extend(struct.pack("!Hh", upm, 0))

    # loca format 0 (short offsets = byte offset / 2)
    loca = b"".join(struct.pack("!H", off // 2) for off in loca_offsets)

    # cmap format 4 mapping 0x20..0x7E -> glyph 1..len(chars)
    start_code = struct.pack("!HH", 0x20, 0xFFFF)
    end_code = struct.pack("!HH", 0x7E, 0xFFFF)
    id_delta = struct.pack("!hh", (1 - 0x20), 1)
    id_range_offset = struct.pack("!HH", 0, 0)
    seg_count = 2
    seg_count_x2 = seg_count * 2
    search_range = 4
    entry_selector = 1
    range_shift = 0
    subtable_body = (
        struct.pack("!HHHH", seg_count_x2, search_range, entry_selector, range_shift)
        + end_code + struct.pack("!H", 0)
        + start_code + id_delta + id_range_offset
    )
    subtable = struct.pack("!HHH", 4, 6 + len(subtable_body), 0) + subtable_body
    # Header + 2 encoding records (platform 0 Unicode & platform 3 Windows BMP) pointing to same subtable
    cmap_header = struct.pack("!HH", 0, 2)
    rec0 = struct.pack("!HHI", 0, 3, 4 + 16)
    rec1 = struct.pack("!HHI", 3, 1, 4 + 16)
    cmap = cmap_header + rec0 + rec1 + subtable

    # head (54 bytes)
    head = bytearray(struct.pack(
        "!IIIIHHqqhhhhHHhhh",
        0x00010000,  # major/minor
        0x00010000,  # fontRevision
        0,           # checksumAdjustment (patched later)
        0x5F0F3CF5,  # magicNumber
        0x000B,      # flags
        upm,         # unitsPerEm
        0, 0,        # created, modified
        0, -200, 1000, 800,  # bbox
        0,           # macStyle
        8,           # lowestRecPPEM
        2,           # fontDirectionHint
        0,           # indexToLocFormat = short (0)
        0,           # glyphDataFormat
    ))
    assert len(head) == 54

    # hhea (36 bytes)
    hhea = struct.pack(
        "!IhhhHhhhhhhhhhhhH",
        0x00010000, ascent, descent, 0, upm, 0, 0, 1000,
        1, 0, 0, 0, 0, 0, 0, 0, num_glyphs,
    )
    assert len(hhea) == 36

    # maxp v1.0 (32 bytes)
    maxp = struct.pack("!I" + "H" * 14, 0x00010000, num_glyphs, 4, 1, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0)
    assert len(maxp) == 32

    # OS/2 v1 (86 bytes)
    os2 = struct.pack(
        "!HhHHHhhhhhhhhhhh10B4I4sHHHhhhHHII",
        1, upm, 400, 5, 0,
        650, 600, 0, 75, 650, 600, 0, 140, 50, -100, 50,
        0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        1, 0, 0, 0, b"ODIN", 0x0040, 0x20, 0x7E,
        ascent, descent, 0, 800, 200, 0, 0,
    )
    assert len(os2) == 86

    # name table (format 0)
    names = {
        1: family,
        2: "Regular",
        3: family,
        4: family,
        5: "Version 1.0",
        6: family.replace(" ", ""),
    }
    str_buf = bytearray()
    records = bytearray()
    for nid, text in sorted(names.items()):
        enc = text.encode("utf-16-be")
        records.extend(struct.pack("!HHHHHH", 3, 1, 0x0409, nid, len(enc), len(str_buf)))
        str_buf.extend(enc)
    name_tbl = struct.pack("!HHH", 0, len(names), 6 + len(records)) + bytes(records) + bytes(str_buf)

    # post v3.0 (32 bytes)
    post = struct.pack("!IIhhIIIII", 0x00030000, 0, -100, 50, 1, 0, 0, 0, 0)
    assert len(post) == 32

    tables: dict[bytes, bytes] = {
        b"OS/2": os2,
        b"cmap": cmap,
        b"glyf": bytes(glyf),
        b"head": bytes(head),
        b"hhea": hhea,
        b"hmtx": bytes(hmtx),
        b"loca": loca,
        b"maxp": maxp,
        b"name": name_tbl,
        b"post": post,
    }
    sorted_tags = sorted(tables.keys())
    num_tables = len(sorted_tags)
    search_range = 1
    entry_selector = 0
    while search_range * 2 <= num_tables:
        search_range *= 2
        entry_selector += 1
    search_range *= 16
    range_shift = num_tables * 16 - search_range

    header = struct.pack("!IHHHH", 0x00010000, num_tables, search_range, entry_selector, range_shift)
    offset = 12 + num_tables * 16
    directory = bytearray()
    body = bytearray()
    head_offset = 0
    for tag in sorted_tags:
        raw = tables[tag]
        if tag == b"head":
            head_offset = offset
        directory.extend(struct.pack("!4sIII", tag, _checksum(raw), offset, len(raw)))
        padded = _pad4(raw)
        body.extend(padded)
        offset += len(padded)

    font = bytearray(header + bytes(directory) + bytes(body))
    adj = (0xB1B0AFBA - _checksum(bytes(font))) & 0xFFFFFFFF
    struct.pack_into("!I", font, head_offset + 8, adj)
    return bytes(font)


def main() -> None:
    out = pathlib.Path(__file__).resolve().parent / "ahem_minimal.ttf"
    data = build_font_bytes("OdinTestFont")
    out.write_bytes(data)
    print(f"Wrote {out} ({len(data)} bytes)")


if __name__ == "__main__":
    main()
