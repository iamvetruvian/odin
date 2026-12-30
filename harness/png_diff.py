"""Pure-Python 8-bit RGB/RGBA PNG decoder, pixel diff engine, and diff writer.

Implements PNG chunk parsing and all 5 scanline filter modes (None, Sub, Up,
Average, Paeth) using only Python stdlib (`hashlib`, `struct`, `zlib`).
"""
from __future__ import annotations

import hashlib
import pathlib
import struct
import zlib
from dataclasses import dataclass

PNG_SIG = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True)
class ImageRGBA:
    width: int
    height: int
    rgba: bytes  # width * height * 4

    def sha256(self) -> str:
        return hashlib.sha256(struct.pack("!II", self.width, self.height) + self.rgba).hexdigest()


@dataclass(frozen=True)
class DiffResult:
    width: int
    height: int
    total_pixels: int
    diff_pixels: int
    max_channel_delta: int
    mean_abs_error: float
    size_mismatch: bool = False


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png(data: bytes) -> ImageRGBA:
    if not data.startswith(PNG_SIG):
        raise ValueError("Invalid PNG signature")
    pos = len(PNG_SIG)
    width = height = bit_depth = color_type = interlace = 0
    idat = bytearray()
    while pos + 8 <= len(data):
        length, ctype = struct.unpack("!I4s", data[pos:pos + 8])
        pos += 8
        chunk = data[pos:pos + length]
        pos += length + 4  # skip CRC
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, comp, flt, interlace = struct.unpack("!IIBBBBB", chunk)
            if bit_depth != 8 or comp != 0 or flt != 0 or interlace != 0:
                raise ValueError(f"Unsupported PNG format: depth={bit_depth} color={color_type} interlace={interlace}")
            if color_type not in (2, 6):
                raise ValueError(f"Unsupported PNG color_type={color_type} (expected RGB=2 or RGBA=6)")
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    if width <= 0 or height <= 0:
        raise ValueError("PNG missing valid IHDR")

    bpp = 4 if color_type == 6 else 3
    stride = width * bpp
    raw = zlib.decompress(bytes(idat))
    expected_len = height * (1 + stride)
    if len(raw) != expected_len:
        raise ValueError(f"PNG inflated length mismatch: got {len(raw)}, expected {expected_len}")

    out = bytearray(width * height * 4)
    prev = bytearray(stride)
    cur = bytearray(stride)
    rp = 0
    for y in range(height):
        flt = raw[rp]
        rp += 1
        row = raw[rp:rp + stride]
        rp += stride
        if flt == 0:
            cur[:] = row
        elif flt == 1:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (row[i] + left) & 0xFF
        elif flt == 2:
            for i in range(stride):
                cur[i] = (row[i] + prev[i]) & 0xFF
        elif flt == 3:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                up = prev[i]
                cur[i] = (row[i] + ((left + up) >> 1)) & 0xFF
        elif flt == 4:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                up = prev[i]
                ul = prev[i - bpp] if i >= bpp else 0
                cur[i] = (row[i] + _paeth(left, up, ul)) & 0xFF
        else:
            raise ValueError(f"Unknown PNG filter byte {flt}")

        base = y * width * 4
        if bpp == 4:
            out[base:base + width * 4] = cur
        else:
            for x in range(width):
                si = x * 3
                di = base + x * 4
                out[di] = cur[si]
                out[di + 1] = cur[si + 1]
                out[di + 2] = cur[si + 2]
                out[di + 3] = 255
        prev, cur = cur, prev

    return ImageRGBA(width, height, bytes(out))


def _chunk(ctype: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
    return struct.pack("!I", len(data)) + ctype + data + struct.pack("!I", crc)


def encode_png_rgba(img: ImageRGBA) -> bytes:
    raw = bytearray()
    stride = img.width * 4
    for y in range(img.height):
        raw.append(0)  # Filter None
        off = y * stride
        raw.extend(img.rgba[off:off + stride])
    ihdr = struct.pack("!IIBBBBB", img.width, img.height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return PNG_SIG + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def diff_images(actual: ImageRGBA, expected: ImageRGBA, *, channel_tolerance: int = 0) -> tuple[DiffResult, ImageRGBA]:
    if actual.width != expected.width or actual.height != expected.height:
        total = max(actual.width * actual.height, expected.width * expected.height)
        blank = ImageRGBA(actual.width, actual.height, bytes([255, 0, 255, 255]) * (actual.width * actual.height))
        return DiffResult(actual.width, actual.height, total, total, 255, 255.0, size_mismatch=True), blank

    n = actual.width * actual.height
    a = actual.rgba
    e = expected.rgba
    diff_px = 0
    max_delta = 0
    sum_delta = 0
    vis = bytearray(n * 4)

    for i in range(n):
        o = i * 4
        dr = abs(a[o] - e[o])
        dg = abs(a[o + 1] - e[o + 1])
        db = abs(a[o + 2] - e[o + 2])
        da = abs(a[o + 3] - e[o + 3])
        md = max(dr, dg, db, da)
        sum_delta += dr + dg + db + da
        if md > max_delta:
            max_delta = md
        if md > channel_tolerance:
            diff_px += 1
            vis[o] = 255
            vis[o + 1] = 0
            vis[o + 2] = 255
            vis[o + 3] = 255
        else:
            # Dim matching background to make mismatches stand out.
            vis[o] = a[o] // 3
            vis[o + 1] = a[o + 1] // 3
            vis[o + 2] = a[o + 2] // 3
            vis[o + 3] = 255

    mae = sum_delta / float(max(1, n * 4))
    return DiffResult(actual.width, actual.height, n, diff_px, max_delta, mae, size_mismatch=False), ImageRGBA(actual.width, actual.height, bytes(vis))


def write_diff_artifacts(out_dir: pathlib.Path, name: str, actual_png: bytes, expected_png: bytes, diff_img: ImageRGBA) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}_actual.png").write_bytes(actual_png)
    (out_dir / f"{name}_expected.png").write_bytes(expected_png)
    (out_dir / f"{name}_diff.png").write_bytes(encode_png_rgba(diff_img))
