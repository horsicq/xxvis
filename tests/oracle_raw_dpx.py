# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""DPX/Cineon/XWD oracle. Usage: python -I oracle_raw_dpx.py DUMP WORK [filter]

ffmpeg writes and independently decodes DPX/XWD fixtures. Additional fixtures
are constructed directly from the documented file layouts and explicit sample
arrays; those arrays are the oracle when ffmpeg cannot decode a variant. Cineon
has no installed independent reader, so all Cineon cases use this latter route.
Samples use stored high bits, without a display/log transform. RGB555/565
ffmpeg native frames are independently unpacked by Pillow, allowing one level
for Pillow's 5/6-bit expansion rounding.
Every valid fixture also gets deterministic truncations and byte mutations;
each tested decoder has a five-second timeout and must exit 0 or the normal 2.
"""
import collections
import os
from pathlib import Path
import random
import struct
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from raw_capped import run as capped_run

from PIL import Image

FFMPEG = r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"
W, H = 13, 7


def run(args, timeout=5):
    return capped_run([str(x) for x in args], capture_output=True, timeout=timeout)


def tool(*args):
    r = run([FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1",
             "-filter_threads", "1", *args], timeout=30)
    if r.returncode:
        raise RuntimeError(r.stderr.decode(errors="replace").strip())
    return r.stdout


def samples(channels, bits, w=W, h=H):
    maxv = (1 << bits) - 1
    factor = 1 << max(0, bits - 10)
    rows = [[tuple((((x * 173 + y * 719 + c * 211 + x * y * 31) * factor) ^ (c * 811)) & maxv
                    for c in range(channels)) for x in range(w)] for y in range(h)]
    rows[0][0] = (0,) * channels
    rows[0][1] = (maxv,) * channels
    rows[0][2] = tuple(1 if c & 1 else maxv - 1 for c in range(channels))
    return rows


def expected(values, bits, descriptor="RGB", orientation=0):
    h, w = len(values), len(values[0])
    out = bytearray()
    for row in values:
        for pixel in row:
            v = [x >> (bits - 8) if bits >= 8 else x * 255 // ((1 << bits) - 1) for x in pixel]
            if descriptor == "ABGR":
                v = v[::-1]
            if len(v) == 1:
                v = v * 3
            if len(v) == 3:
                v.append(255)
            out.extend(v)
    im = Image.frombytes("RGBA", (w, h), bytes(out))
    transforms = [None, Image.Transpose.FLIP_LEFT_RIGHT, Image.Transpose.FLIP_TOP_BOTTOM,
                  Image.Transpose.ROTATE_180, Image.Transpose.TRANSPOSE,
                  Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_270,
                  Image.Transpose.TRANSVERSE]
    # DPX's column-first orientations 5/6 are clockwise/counterclockwise.
    transforms[5], transforms[6] = transforms[6], transforms[5]
    if orientation:
        im = im.transpose(transforms[orientation])
    return im.size[0], im.size[1], im.tobytes()


def pack_fields(values, bits, packing, endian, cineon=False):
    """Pack explicit integer samples into the format's scanline storage cells."""
    order = "little" if endian == "<" else "big"
    if not cineon and bits == 8:
        return bytes(values) + bytes((-len(values)) % 4)
    if not cineon and bits == 16:
        raw = b"".join(v.to_bytes(2, order) for v in values)
        return raw + bytes(-len(raw) % 4)
    if cineon:
        cell = 8 if packing <= 2 else 16 if packing <= 4 else 32
        left = bool(packing & 1)
    else:
        cell = 32 if bits == 10 else 16
        left = packing == 1
    if packing:
        per = cell // bits
        out = bytearray()
        for start in range(0, len(values), per):
            v = 0
            for i, sample in enumerate(values[start:start + per]):
                shift = (cell if left else per * bits) - bits * (i + 1)
                v |= sample << shift
            out.extend(v.to_bytes(cell // 8, order))
        if not cineon:
            out.extend(bytes(-len(out) % 4))
        return bytes(out)
    bitstring = "".join(format(v, "0%db" % bits) for v in values)
    bitstring += "0" * (-len(bitstring) % 32)
    return b"".join(int(bitstring[p:p + 32], 2).to_bytes(4, order) for p in range(0, len(bitstring), 32))


def dpx(values, bits, packing=0, endian=">", descriptor=50, orientation=0, padding=0):
    w, h = len(values[0]), len(values)
    head = bytearray(2048)
    head[:4] = b"SDPX" if endian == ">" else b"XPDS"
    head[8:12] = b"V2.0"
    put32 = lambda pos, v: struct.pack_into(endian + "I", head, pos, v)
    put16 = lambda pos, v: struct.pack_into(endian + "H", head, pos, v)
    put32(4, 2048); put32(24, 1664); put32(28, 384); put32(660, 0xffffffff)
    put16(768, orientation); put16(770, 1); put32(772, w); put32(776, h)
    head[800:804] = bytes([descriptor, 2, 2, bits])
    put16(804, packing); put32(808, 2048); put32(812, padding)
    raster = b"".join(pack_fields([v for p in row for v in p], bits, packing, endian) + bytes(padding) for row in values)
    put32(16, 2048 + len(raster))
    return bytes(head) + raster


def cineon(values, bits, packing, endian=">", planar=False, orientation=0, padding=0, sense=0):
    w, h, channels = len(values[0]), len(values), len(values[0][0])
    head = bytearray(2048)
    put = lambda pos, v: struct.pack_into(endian + "I", head, pos, v)
    put(0, 0x802a5fd7); put(4, 2048); put(8, 1024); put(12, 1024)
    head[24:28] = b"V4.5"
    head[192:194] = bytes([orientation, channels])
    for c in range(channels):
        pos = 196 + c * 28
        head[pos:pos + 3] = bytes([0, c, bits])
        put(pos + 4, w); put(pos + 8, h)
    head[680:684] = bytes([2 if planar else 0, packing, 0, sense])
    put(684, padding); put(688, 3)
    if planar:
        raster = b"".join(b"".join(pack_fields([p[c] for p in row], bits, packing, endian, True) + bytes(padding)
                                      for row in values) + bytes(3) for c in range(channels))
    else:
        raster = b"".join(pack_fields([v for p in row for v in p], bits, packing, endian, True) + bytes(padding)
                           for row in values) + bytes(3)
    put(20, 2048 + len(raster))
    return bytes(head) + raster


def xwd(values, bpp, depth, visual=4, masks=(0xff0000, 0xff00, 0xff), colors=(),
        byteorder=0, bitorder=0, unit=8, format_=2, xoff=0, endian=">"):
    w, h = len(values[0]), len(values)
    planes = depth if format_ == 1 else 1
    if format_ < 2 or bpp == 1:
        stride = ((w + xoff + unit - 1) // unit) * (unit // 8)
    else:
        stride = (((w + xoff) * bpp + 31) // 32) * 4
    raster = bytearray(stride * h * planes)
    for y in range(h):
        for x in range(w):
            pixel, sx = values[y][x], x + xoff
            if format_ < 2 or bpp == 1:
                for plane in range(planes):
                    bit = (pixel >> (planes - 1 - plane)) & 1
                    byte = (sx // unit) * (unit // 8)
                    b = (sx % unit) // 8
                    if byteorder != bitorder:
                        b = unit // 8 - 1 - b
                    shift = 7 - sx % 8 if bitorder else sx % 8
                    raster[(plane * h + y) * stride + byte + b] |= bit << shift
            elif bpp == 4:
                shift = 0 if (sx & 1) == byteorder else 4
                raster[y * stride + sx // 2] |= pixel << shift
            else:
                off = y * stride + sx * (bpp // 8)
                raster[off:off + bpp // 8] = pixel.to_bytes(bpp // 8, "big" if byteorder else "little")
    header = [105, 7, format_, depth, w, h, xoff, byteorder, unit, bitorder,
              32, bpp, stride, visual, *masks, 8, 256, len(colors), w, h, 0, 0, 0]
    cmap = b"".join(struct.pack(endian + "IHHHBB", p, r * 257, g * 257, b * 257, 7, 0) for p, r, g, b in colors)
    return struct.pack(endian + "25I", *header) + b"test\0" + cmap + raster


def rgb_raw(values, bits, fmt):
    """Encode known source samples in ffmpeg's named native pixel layout."""
    le = not fmt.endswith("be")
    order = "little" if le else "big"
    flat = [p for row in values for p in row]
    if fmt.startswith("gbrp"):
        return b"".join(v[c].to_bytes(2, order) for c in (1, 2, 0) for v in flat)
    if fmt == "abgr":
        flat = [p[::-1] for p in flat]
    return b"".join(v.to_bytes(1 if bits == 8 else 2, order) for p in flat for v in p)


def native_rgba(raw, bits, fmt, channels):
    step = 1 if bits == 8 else 2
    code = ("<" if not fmt.endswith("be") else ">") + ("B" if step == 1 else "H")
    vals = [x[0] for x in struct.iter_unpack(code, raw)]
    count = W * H
    if fmt.startswith("gbrp"):
        flat = [(vals[2 * count + i], vals[i], vals[count + i]) for i in range(count)]
    else:
        flat = [tuple(vals[i:i + channels]) for i in range(0, len(vals), channels)]
        if fmt == "abgr":
            flat = [p[::-1] for p in flat]
    return expected([flat[y * W:(y + 1) * W] for y in range(H)], bits)


def fixtures(work):
    cases = []

    def add(name, ext, data, ref, oracle="specification samples", external=False):
        path = work / (name + "." + ext)
        path.write_bytes(data)
        if external:
            try:
                if ext == "dpx":
                    bits, descriptor = data[803], data[800]
                    channels = 1 if descriptor == 6 else 3 if descriptor == 50 else 4
                    if bits in (10, 12) and channels == 3:
                        fmt, native_bits = "gbrp%dle" % bits, bits
                    elif bits > 8:
                        fmt, native_bits = {1: "gray16le", 3: "rgb48le", 4: "rgba64le"}[channels], 16
                    else:
                        fmt, native_bits = {1: "gray", 3: "rgb24", 4: "rgba"}[channels], 8
                    raw = tool("-i", path, "-frames:v", "1", "-pix_fmt", fmt, "-f", "rawvideo", "-")
                    ext_ref = native_rgba(raw, native_bits, fmt, channels)[2]
                    tol = 0
                else:
                    ext_ref = tool("-i", path, "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "-")
                    tol = 1 if name.startswith(("xwd_true15_", "xwd_true16_")) else 0
                if len(ext_ref) == len(ref[2]) and all(abs(a-b) <= tol for a, b in zip(ext_ref, ref[2])):
                    oracle = "ffmpeg + specification samples"
                else:
                    oracle += " (ffmpeg differs)"
            except Exception:
                pass  # The format variant remains explicitly spec-oracled.
        cases.append((name, path, ref, oracle))

    # ffmpeg-written DPX cases have a separate ffmpeg native-depth decode oracle.
    fmts = [("gray", 1, 8), ("rgb24", 3, 8), ("rgba", 4, 8), ("abgr", 4, 8),
            ("gray16le", 1, 16), ("gray16be", 1, 16), ("rgb48le", 3, 16), ("rgb48be", 3, 16),
            ("rgba64le", 4, 16), ("rgba64be", 4, 16), ("gbrp10le", 3, 10), ("gbrp10be", 3, 10),
            ("gbrp12le", 3, 12), ("gbrp12be", 3, 12)]
    for fmt, channels, bits in fmts:
        v = samples(channels, bits)
        src, path = work / (fmt + ".input"), work / ("ffmpeg_" + fmt + ".dpx")
        src.write_bytes(rgb_raw(v, bits, fmt))
        tool("-f", "rawvideo", "-pixel_format", fmt, "-video_size", "%dx%d" % (W, H), "-i", src,
             "-frames:v", "1", "-c:v", "dpx", "-pix_fmt", fmt, "-y", path)
        raw = tool("-i", path, "-frames:v", "1", "-pix_fmt", fmt, "-f", "rawvideo", "-")
        cases.append(("ffmpeg_" + fmt, path, native_rgba(raw, bits, fmt, channels), "ffmpeg native decode"))
    # XWD has no alpha channel: start with an opaque RGB source even for the
    # writer's four-byte pixel layouts. The independent ffmpeg reader supplies
    # the complete expected RGBA image.
    source = work / "xwd_rgb24.input"
    source.write_bytes(rgb_raw(samples(3, 8), 8, "rgb24"))
    for fmt in ("rgb24", "bgr24", "rgba", "bgra", "argb", "abgr", "rgb565le", "rgb565be",
                "bgr565le", "bgr565be", "rgb555le", "rgb555be", "bgr555le", "bgr555be",
                "rgb8", "bgr8", "rgb4_byte", "bgr4_byte", "pal8", "gray", "monow"):
        path = work / ("ffmpeg_xwd_" + fmt + ".xwd")
        tool("-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", "%dx%d" % (W, H), "-i", source,
             "-frames:v", "1", "-c:v", "xwd", "-pix_fmt", fmt, "-y", path)
        if "555" in fmt or "565" in fmt:
            raw = tool("-i", path, "-frames:v", "1", "-pix_fmt", fmt, "-f", "rawvideo", "-")
            if fmt.endswith("be"):
                swapped = bytearray(raw)
                swapped[0::2], swapped[1::2] = raw[1::2], raw[0::2]
                raw = bytes(swapped)
            mode = ("BGR" if fmt.startswith("rgb") else "RGB") + (";16" if "565" in fmt else ";15")
            raw = Image.frombytes("RGB", (W, H), raw, "raw", mode).convert("RGBA").tobytes()
            oracle = "ffmpeg native + Pillow raw unpack"
        else:
            raw = tool("-i", path, "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "-")
            oracle = "ffmpeg RGBA decode"
        cases.append(("ffmpeg_xwd_" + fmt, path, (W, H, raw), oracle))
    for bits, packing in [(1, 0), (8, 0), (10, 0), (10, 1), (10, 2), (12, 0), (12, 1), (12, 2), (16, 0)]:
        for endian in (">", "<"):
            for channels, descriptor in [(1, 6), (3, 50), (4, 51)]:
                v = samples(channels, bits)
                name = "dpx_%d_p%d_%s_%dc" % (bits, packing, "be" if endian == ">" else "le", channels)
                add(name, "dpx", dpx(v, bits, packing, endian, descriptor), expected(v, bits), external=True)
    v = samples(3, 10)
    add("dpx_end_of_line_padding", "dpx", dpx(v, 10, 1, padding=4), expected(v, 10))
    for orientation in range(8):
        v = samples(4, 8)
        add("dpx_abgr_orientation%d" % orientation, "dpx", dpx(v, 8, descriptor=52, orientation=orientation),
            expected(v, 8, "ABGR", orientation))
    # Independent DPX component planes (one element per RGB(A) channel).
    v = samples(4, 12)
    head = bytearray(dpx(v, 12, 1)[:2048]); struct.pack_into(">H", head, 770, 4)
    tail = bytearray()
    template = bytes(head[780:852])
    for c in range(4):
        element = bytearray(template); element[20] = c + 1
        struct.pack_into(">I", element, 28, 2048 + len(tail))
        head[780 + c * 72:852 + c * 72] = element
        for row in v:
            tail.extend(pack_fields([p[c] for p in row], 12, 1, ">"))
    struct.pack_into(">I", head, 16, 2048 + len(tail))
    add("dpx_component_planes", "dpx", bytes(head + tail), expected(v, 12))

    for bits, packing in [(1, 0), (8, 1), (8, 2), (10, 0), (10, 3), (10, 4), (10, 5), (10, 6),
                          (12, 0), (12, 3), (12, 4), (12, 5), (12, 6), (16, 3), (16, 4)]:
        for endian in (">", "<"):
            for planar in (False, True):
                v = samples(3, bits)
                add("cineon_%d_p%d_%s_%s" % (bits, packing, "be" if endian == ">" else "le", "plane" if planar else "pixel"),
                    "cin", cineon(v, bits, packing, endian, planar, padding=3), expected(v, bits))
    for channels in (1, 4):
        for orientation in range(8):
            v = samples(channels, 8)
            add("cineon_%dc_orientation%d" % (channels, orientation), "cin",
                cineon(v, 8, 1, orientation=orientation), expected(v, 8, orientation=orientation))
    v = samples(3, 10)
    positive = expected(v, 10)
    negative = bytes(255 - p if i % 4 != 3 else p for i, p in enumerate(positive[2]))
    add("cineon_negative_sense", "cin", cineon(v, 10, 5, sense=1), (*positive[:2], negative))

    # TrueColor masks, byte orders and optional sparse palettes.
    for bpp, depth, masks in [(16, 16, (0xf800, 0x7e0, 0x1f)), (16, 15, (0x7c00, 0x3e0, 0x1f)),
                             (24, 24, (0xff0000, 0xff00, 0xff)), (32, 24, (0xff0000, 0xff00, 0xff)),
                             (32, 30, (0x3ff00000, 0xffc00, 0x3ff))]:
        for byteorder in (0, 1):
            pixels = [[(x * 178911 + y * 714031) & ((1 << depth) - 1) for x in range(W)] for y in range(H)]
            rgb = bytearray()
            for row in pixels:
                for p in row:
                    for mask in masks:
                        shift = (mask & -mask).bit_length() - 1
                        maxv = mask >> shift
                        rgb.append((((p & mask) >> shift) * 255 + maxv // 2) // maxv)
                    rgb.append(255)
            add("xwd_true%d_bpp%d_order%d" % (depth, bpp, byteorder), "xwd", xwd(pixels, bpp, depth, masks=masks, byteorder=byteorder),
                (W, H, bytes(rgb)), external=True)
    v = samples(3, 8)
    pixels = [[(p[0] << 24) | (p[1] << 16) | (p[2] << 8) for p in row] for row in v]
    add("xwd_high24_masks", "xwd", xwd(pixels, 32, 24, masks=(0xff000000, 0xff0000, 0xff00)), expected(v, 8))
    for bpp in (1, 4, 8):
        palette = [(i, (i * 13) & 255, (255 - i * 7) & 255, (i * 73) & 255) for i in range(1 << bpp)]
        pixels = [[(x + y * 3) & ((1 << bpp) - 1) for x in range(W)] for y in range(H)]
        rgb = bytes(c for row in pixels for p in row for c in (*palette[p][1:], 255))
        for byteorder in (0, 1):
            for bitorder in (0, 1):
                add("xwd_palette%d_order%d_bit%d" % (bpp, byteorder, bitorder), "xwd",
                    xwd(pixels, bpp, bpp, visual=3, masks=(0, 0, 0), colors=palette, byteorder=byteorder, bitorder=bitorder),
                    (W, H, rgb), external=True)
    for unit in (8, 16, 32):
        for byteorder in (0, 1):
            for bitorder in (0, 1):
                pixels = [[(x ^ y) & 1 for x in range(W)] for y in range(H)]
                rgba = bytes(c for row in pixels for p in row for c in ((1-p) * 255, (1-p) * 255, (1-p) * 255, 255))
                add("xwd_xy_unit%d_order%d_bit%d" % (unit, byteorder, bitorder), "xwd",
                    xwd(pixels, 1, 1, visual=0, masks=(0, 0, 0), unit=unit, byteorder=byteorder,
                        bitorder=bitorder, format_=0, xoff=3), (W, H, rgba))
    pixels = [[(x + 3 * y) & 15 for x in range(W)] for y in range(H)]
    palette = [(i, i * 17, 255 - i * 17, (i * 37) & 255) for i in range(16)]
    rgba = bytes(c for row in pixels for p in row for c in (*palette[p][1:], 255))
    add("xwd_xy_planes", "xwd", xwd(pixels, 1, 4, visual=3, masks=(0, 0, 0), colors=palette, format_=1), (W, H, rgba))
    # Sparse palette pixel numbers and legacy little-endian header.
    palette = [(i * 13, i * 17, 255 - i * 17, (i * 37) & 255) for i in range(16)]
    sparse = [[p * 13 for p in row] for row in pixels]
    add("xwd_sparse_le_header", "xwd", xwd(sparse, 8, 8, visual=3, masks=(0, 0, 0), colors=palette, endian="<"), (W, H, rgba))
    # DirectColor uses the three independent colormap ramps selected by masks.
    palette = [(i * 0x010101, 255 - i, (i * 17) & 255, i ^ 0x55) for i in range(256)]
    pixels = [[(x * 17 << 16) | (y * 37 << 8) | ((x * 13 + y * 11) & 255) for x in range(W)] for y in range(H)]
    rgba = bytes(c for row in pixels for p in row for c in (255 - (p >> 16), (((p >> 8) & 255) * 17) & 255, (p & 255) ^ 0x55, 255))
    add("xwd_directcolor", "xwd", xwd(pixels, 32, 24, visual=5, colors=palette), (W, H, rgba))
    return cases


def unsupported(work):
    cases = []
    v = samples(3, 10)
    for name, pos, value in [("signed", 783, 1), ("rle", 807, 1), ("ycbcr", 800, 100), ("float32", 803, 32)]:
        blob = bytearray(dpx(v, 10, 1)); blob[pos] = value
        cases.append(("dpx_unsupported_" + name, "dpx", bytes(blob)))
    for name, pos, value in [("signed", 682, 1), ("line_interleave", 680, 1), ("channel_order", 197, 4), ("packing64", 681, 7)]:
        blob = bytearray(cineon(v, 10, 5)); blob[pos] = value
        cases.append(("cineon_unsupported_" + name, "cin", bytes(blob)))
    out = []
    for name, ext, data in cases:
        path = work / (name + "." + ext); path.write_bytes(data); out.append((name, path))
    return out


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    dump, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    flt = sys.argv[3] if len(sys.argv) > 3 else ""
    filters = flt.split(",")
    work.mkdir(parents=True, exist_ok=True)
    cases = fixtures(work)
    passed = failed = damaged = rejected = 0
    counts = collections.Counter()
    oracles = collections.Counter()
    rng = random.Random(0xD0C1A7)
    for name, path, ref, oracle in cases:
        if flt and not any(part in name for part in filters):
            continue
        raw = work / (name + ".decoded")
        try:
            result = run([dump, path, raw])
            if result.returncode:
                raise ValueError(result.stdout.decode(errors="replace").strip() + " " + result.stderr.decode(errors="replace").strip())
            data = raw.read_bytes(); head, actual = data.split(b"\n", 1)
            size = tuple(map(int, head.split()))
            tolerance = 1 if name.startswith("ffmpeg_xwd_") and ("555" in name or "565" in name) else 0
            pixels_match = len(actual) == len(ref[2]) and all(abs(a - b) <= tolerance for a, b in zip(actual, ref[2]))
            if size != ref[:2] or not pixels_match:
                first = next((i for i, (a, b) in enumerate(zip(actual, ref[2])) if a != b), None)
                raise ValueError("pixel mismatch size=%r expected=%r bytes=%d expected=%d first=%r" %
                                 (size, ref[:2], len(actual), len(ref[2]), first))
            print("PASS", name, "oracle=" + oracle, "tolerance=" + str(tolerance))
            passed += 1
            counts[path.suffix] += 1
            oracles[oracle] += 1
        except Exception as e:
            print("FAIL", name, str(e))
            failed += 1
        original = path.read_bytes()
        variants = [original[:p] for p in sorted({0, 4, 99, len(original) // 2, len(original) - 1}) if p < len(original)]
        for _ in range(3):
            mutation = bytearray(original)
            for _ in range(4):
                pos = rng.randrange(len(mutation)); mutation[pos] ^= 1 << rng.randrange(8)
            variants.append(bytes(mutation))
        badpath = work / ("damaged" + path.suffix)
        for blob in variants:
            badpath.write_bytes(blob)
            try:
                result = run([dump, badpath, raw])
                if result.returncode not in (0, 2):
                    raise ValueError("abnormal exit %d: %s" % (result.returncode, result.stderr.decode(errors="replace")))
                damaged += 1
            except Exception as e:
                print("FAIL damaged", name, str(e))
                failed += 1
    for name, path in unsupported(work):
        if flt and not any(part in name for part in filters):
            continue
        try:
            result = run([dump, path, work / "rejected.decoded"])
            if result.returncode != 2:
                raise ValueError("unsupported fixture returned %d" % result.returncode)
            rejected += 1
        except Exception as e:
            print("FAIL", name, str(e)); failed += 1
    print("oracle_raw_dpx: %d passed, %d failed, %d damaged cases, %d unsupported rejected; formats=%s; oracles=%s" %
          (passed, failed, damaged, rejected, dict(counts), dict(oracles)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
