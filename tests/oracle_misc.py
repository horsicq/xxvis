# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Decoder oracle for the lane-misc codecs (icons, small bitmaps, camera raw
previews, PICT, ...).

usage: python -I oracle_misc.py <xxvis_dump_frames> <work dir> [filter] [--no-fuzz]

Every fixture is written here, either by an independent writer (Pillow) or
from the format specification, together with the pixels it must decode to.
Those expected pixels never come from xxvis: they are the source pixels the
fixture was built from, or an independent decoder's output (Pillow / ffmpeg).
Where a second reader exists for a spec-built fixture (Pillow reads ICNS RLE
and CUR, ffmpeg decodes PICT) the fixture is first checked against it.

Every frame is compared; fully transparent pixels compare on alpha only.
Then a damaged-input pass: per fixture 64 truncations + N random byte changes
(fixed seed) decoded in one process (xxvis_dump_frames --fuzz); a crash, a
non-zero exit or a run over the time limit fails.

Exit 0 all good, 1 on a failure, 77 when Pillow is missing.
"""
import io
import os
import random
import struct
import subprocess
import sys
import zlib

try:
    from PIL import Image, ImageDraw
except ImportError:
    print("Pillow not installed: skipping")
    sys.exit(77)

FFMPEG = r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"
FUZZ_COUNT = 400


CAPPED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capped_run.py")


class Result:
    def __init__(self, returncode, stdout):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


def run(cmd, out_file, timeout=60, mem_mb=2048):
    """Runs @p cmd under capped_run.py (memory, time and output caps, output to
    a file, never to memory); returns the exit code and the first 64 KB of the
    output.  124 = timeout, 125 = output cap, 126 = memory cap."""
    full = [sys.executable, "-I", CAPPED, "--mem-mb", str(mem_mb), "--timeout", str(timeout), "--out", out_file, "--max-out-mb", "32", "--"] + list(cmd)
    rc = subprocess.call(full, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout + 60)
    try:
        with open(out_file, "rb") as f:
            text = f.read(65536).decode("utf-8", "replace")
    except OSError:
        text = ""
    return Result(rc, text)


# ---------------------------------------------------------------- helpers

def base_image(w=67, h=45, seed=0):
    im = Image.new("RGBA", (w, h))
    px = im.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = ((x * 255) // max(1, w - 1), (y * 255) // max(1, h - 1), (x * 7 + y * 3 + seed * 40) & 255, (x * 3 + y * 11 + seed) & 255)
    d = ImageDraw.Draw(im)
    d.ellipse((w // 12, h // 9, (w * 3) // 5, (h * 2) // 3), fill=(255, (seed * 70) & 255, 0, 255))
    d.rectangle(((w * 2) // 3, h // 6, (w * 9) // 10, (h * 8) // 9), fill=(0, 0, 0, 0))
    d.line((0, h - 1, w - 1, 0), fill=(255, 255, 255, 128), width=max(1, w // 20))
    return im


def frame(im, delay=None):
    """Expected frame from a Pillow image (converted to RGBA)."""
    im = im.convert("RGBA")
    return (im.size[0], im.size[1], im.tobytes(), delay)


def frame_raw(w, h, rgba, delay=None):
    assert len(rgba) == w * h * 4
    return (w, h, bytes(rgba), delay)


FIXTURES = []  # (name, ext, data, [frames], tolerance, note, codec)


def add(name, ext, data, frames, tol=0, note="", codec=None):
    FIXTURES.append((name, ext, bytes(data), frames, tol, note, codec))


def same_pixels(a, b, tol):
    """(bad pixel count, worst difference) of two RGBA byte strings."""
    bad = worst = 0
    for i in range(0, len(a), 4):
        if a[i + 3] == 0 and b[i + 3] == 0:
            continue
        d = max(abs(a[i + k] - b[i + k]) for k in range(4))
        worst = max(worst, d)
        if d > tol:
            bad += 1
    return bad, worst


def check_second_reader(name, got, want, tol=0):
    bad, worst = same_pixels(got, want, tol)
    if bad:
        raise AssertionError("%s: second reader disagrees with the fixture (%d pixels, max %d)" % (name, bad, worst))


# ---------------------------------------------------------------- ICNS

def icns_rle(plane):
    out = bytearray()
    i, n = 0, len(plane)
    lit = bytearray()

    def flush():
        while lit:
            chunk = lit[:128]
            out.append(len(chunk) - 1)
            out.extend(chunk)
            del lit[:128]
    while i < n:
        run = 1
        while i + run < n and run < 130 and plane[i + run] == plane[i]:
            run += 1
        if run >= 3:
            flush()
            out.append(0x80 + run - 3)
            out.append(plane[i])
            i += run
        else:
            lit.extend(plane[i:i + run])
            i += run
    flush()
    return bytes(out)


def icns_pack(elements):
    body = b"".join(t + struct.pack(">I", 8 + len(d)) + d for t, d in elements)
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def posterize(im, levels=6):
    """Large flat areas so the run-length coder has runs."""
    return im.point(lambda v: (v // (256 // levels)) * (255 // (levels - 1)))


MAC4 = [0xFFFFFF, 0xFCF305, 0xFF6402, 0xDD0806, 0xF20884, 0x4600A5, 0x0000D4, 0x02ABEA,
        0x1FB714, 0x006411, 0x562C05, 0x90713A, 0xC0C0C0, 0x808080, 0x404040, 0x000000]


def mac8(i):
    ramp = [0xEE, 0xDD, 0xBB, 0xAA, 0x88, 0x77, 0x55, 0x44, 0x22, 0x11]
    if i < 215:
        return ((255 - 51 * (i // 36)) << 16) | ((255 - 51 * ((i // 6) % 6)) << 8) | (255 - 51 * (i % 6))
    if i < 225:
        return ramp[i - 215] << 16
    if i < 235:
        return ramp[i - 225] << 8
    if i < 245:
        return ramp[i - 235]
    if i < 255:
        return ramp[i - 245] * 0x010101
    return 0


def pack_bits(values, bits):
    out = bytearray()
    acc = nb = 0
    for v in values:
        acc = (acc << bits) | v
        nb += bits
        if nb == 8:
            out.append(acc)
            acc = nb = 0
    if nb:
        out.append(acc << (8 - nb))
    return bytes(out)


def build_icns():
    # 1. Pillow writes ICNS (PNG entries); the reference is Pillow's decode of each PNG.
    src = base_image(64, 64, 1).resize((256, 256))
    bio = io.BytesIO()
    src.save(bio, "ICNS")
    data = bio.getvalue()
    frames = []
    pos = 8
    while pos + 8 <= len(data):
        t, l = data[pos:pos + 4], struct.unpack(">I", data[pos + 4:pos + 8])[0]
        if t != b"TOC ":
            frames.append(frame(Image.open(io.BytesIO(data[pos + 8:pos + l]))))
        pos += l
    add("icns_pillow_png", "icns", data, frames, 0, "Pillow-written, 8 PNG entries ic07..ic14")

    # 2. RLE 24-bit + 8-bit masks, all four sizes; Pillow reads these too.
    elements, frames = [], []
    for tag, mtag, s in ((b"is32", b"s8mk", 16), (b"il32", b"l8mk", 32), (b"ih32", b"h8mk", 48), (b"it32", b"t8mk", 128)):
        im = posterize(base_image(s, s, s))
        r, g, b, a = im.split()
        rle = icns_rle(r.tobytes()) + icns_rle(g.tobytes()) + icns_rle(b.tobytes())
        if tag == b"it32":
            rle = b"\0\0\0\0" + rle
        elements += [(tag, rle), (mtag, a.tobytes())]
        frames.append(frame(im))
    data = icns_pack(elements)
    ref = Image.open(io.BytesIO(data))
    for f in frames:
        check_second_reader("icns_rle", ref.icns.getimage((f[0], f[1], 1)).convert("RGBA").tobytes(), f[2])
    add("icns_rle_masks", "icns", data, frames, 0, "is32/il32/ih32/it32 RLE + 8-bit masks; checked with Pillow")

    # 3. uncompressed is32 (w*h*3) without a mask; Pillow reads it.
    im = base_image(16, 16, 3).convert("RGB")
    data = icns_pack([(b"is32", im.tobytes())])
    ref = Image.open(io.BytesIO(data))
    check_second_reader("icns_raw", ref.icns.getimage((16, 16, 1)).convert("RGBA").tobytes(), im.convert("RGBA").tobytes())
    add("icns_raw_rgb", "icns", data, [frame(im)], 0, "raw is32, no mask; checked with Pillow")

    # 4. ARGB entries (ic04 16, ic05 32, icsb 18): spec, no second reader.
    elements, frames = [], []
    for tag, s in ((b"ic04", 16), (b"ic05", 32), (b"icsb", 18)):
        im = posterize(base_image(s, s, s + 1))
        r, g, b, a = im.split()
        elements.append((tag, b"ARGB" + b"".join(icns_rle(c.tobytes()) for c in (a, r, g, b))))
        frames.append(frame(im))
    add("icns_argb", "icns", icns_pack(elements), frames, 0, "ARGB RLE entries (spec)")

    # 5. 1-bit (ICON, ICN#, ics#, icm#, ich#) and 4/8-bit with masks: spec.
    elements, frames = [], []
    rnd = random.Random(5)
    masks = {}
    for tag, w, h, has_mask in ((b"ICON", 32, 32, False), (b"ICN#", 32, 32, True), (b"ics#", 16, 16, True), (b"icm#", 16, 12, True), (b"ich#", 48, 48, True)):
        bits = [rnd.randrange(2) for _ in range(w * h)]
        mask = [1 if (x * y + x) % 7 else 0 for y in range(h) for x in range(w)] if has_mask else None
        payload = pack_bits(bits, 1) + (pack_bits(mask, 1) if mask else b"")
        elements.append((tag, payload))
        if mask:
            masks[(w, h)] = mask
        px = bytearray()
        for i, v in enumerate(bits):
            c = 0 if v else 255
            px += bytes((c, c, c, 255 if mask is None or mask[i] else 0))
        frames.append(frame_raw(w, h, px))
    for tag, w, h, bits in ((b"icl4", 32, 32, 4), (b"ics4", 16, 16, 4), (b"icm4", 16, 12, 4), (b"ich4", 48, 48, 4),
                            (b"icl8", 32, 32, 8), (b"ics8", 16, 16, 8), (b"icm8", 16, 12, 8), (b"ich8", 48, 48, 8)):
        vals = [rnd.randrange(1 << bits) for _ in range(w * h)]
        elements.append((tag, pack_bits(vals, bits)))
        mask = masks.get((w, h))
        px = bytearray()
        for i, v in enumerate(vals):
            c = MAC4[v] if bits == 4 else mac8(v)
            px += bytes((c >> 16, (c >> 8) & 255, c & 255, 255 if mask is None or mask[i] else 0))
        frames.append(frame_raw(w, h, px))
    add("icns_1_4_8bit", "icns", icns_pack(elements), frames, 0, "1-bit with masks, 4/8-bit Mac palettes (spec)")

    # 6. a JPEG 2000 entry is skipped, the PNG one decodes.
    im = base_image(32, 32, 7)
    png = io.BytesIO()
    im.save(png, "PNG")
    jp2 = b"\0\0\0\x0cjP  \r\n\x87\n" + b"\0" * 64
    add("icns_jp2_skip", "icns", icns_pack([(b"ic08", jp2), (b"icp5", png.getvalue())]), [frame(im)], 0, "JPEG2000 entry skipped (spec)")


# ---------------------------------------------------------------- ANI

def riff_chunk(cid, data):
    return cid + struct.pack("<I", len(data)) + data + (b"\0" if len(data) & 1 else b"")


def ico_bytes(im, fmt):
    bio = io.BytesIO()
    if fmt == "bmp":
        im.save(bio, "ICO", sizes=[im.size], bitmap_format="bmp")
    else:
        im.save(bio, "ICO", sizes=[im.size])
    return bio.getvalue()


def ico_to_cur(data, hx, hy):
    d = bytearray(data)
    d[2:4] = struct.pack("<H", 2)
    d[6 + 4:6 + 8] = struct.pack("<HH", hx, hy)
    return bytes(d)


def build_ani():
    pics = [ico_bytes(base_image(32, 32, 1), "png"), ico_bytes(base_image(32, 32, 2), "bmp"), ico_bytes(base_image(48, 48, 3), "bmp")]
    refs = [frame(Image.open(io.BytesIO(p))) for p in pics]
    seq = [0, 1, 2, 1, 0, 2]
    rate = [6, 3, 10, 1, 60, 7]
    anih = struct.pack("<9I", 36, len(pics), len(seq), 0, 0, 0, 0, 10, 1)
    fram = b"fram" + b"".join(riff_chunk(b"icon", p) for p in pics)
    body = b"ACON" + riff_chunk(b"anih", anih) + riff_chunk(b"rate", struct.pack("<%dI" % len(rate), *rate)) + \
        riff_chunk(b"seq ", struct.pack("<%dI" % len(seq), *seq)) + riff_chunk(b"LIST", fram)
    data = b"RIFF" + struct.pack("<I", len(body)) + body
    frames = [(refs[s][0], refs[s][1], refs[s][2], (r * 1000 + 30) // 60) for s, r in zip(seq, rate)]
    add("ani_seq_rate", "ani", data, frames, 0, "3 ICO pictures (PNG and BMP entries) via seq/rate; ref = Pillow ICO decode")

    # CUR pictures, no seq/rate: display rate from anih, Pillow reads CUR.
    curs = [ico_to_cur(ico_bytes(base_image(32, 32, k), "bmp"), 3, 5) for k in (4, 5, 6, 7)]
    refs = [frame(Image.open(io.BytesIO(c))) for c in curs]
    anih = struct.pack("<9I", 36, len(curs), len(curs), 0, 0, 0, 0, 4, 1)
    fram = b"fram" + b"".join(riff_chunk(b"icon", c) for c in curs)
    info = riff_chunk(b"LIST", b"INFO" + riff_chunk(b"INAM", b"test cursor\0"))
    body = b"ACON" + info + riff_chunk(b"anih", anih) + riff_chunk(b"LIST", fram)
    data = b"RIFF" + struct.pack("<I", len(body)) + body
    add("ani_cur_plain", "ani", data, [(r[0], r[1], r[2], (4 * 1000 + 30) // 60) for r in refs], 0, "4 CUR pictures, anih rate; ref = Pillow CUR decode")


# ---------------------------------------------------------------- Xcursor

def build_xcursor():
    rnd = random.Random(11)
    images = []
    for size, n, delay in ((24, 1, 0), (32, 3, 50), (16, 1, 0)):
        for k in range(n):
            im = base_image(size, size, size + k)
            px = bytearray(im.tobytes())
            for i in range(0, len(px), 4):  # alpha 0 or >= 128: unpremultiply is within 1
                a = px[i + 3]
                px[i + 3] = 0 if a < 40 else max(128, a)
            images.append((size, size, size, bytes(px), delay))
    hdr_size = 16
    ntoc = len(images) + 1
    pos = hdr_size + ntoc * 12
    toc, chunks = b"", b""
    comment = b"made by oracle_misc"
    toc += struct.pack("<III", 0xfffe0001, 1, pos)
    c = struct.pack("<IIIII", 20, 0xfffe0001, 1, 1, len(comment)) + comment
    chunks += c
    pos += len(c)
    frames = []
    for nominal, w, h, px, delay in images:
        toc += struct.pack("<III", 0xfffd0002, nominal, pos)
        out = bytearray(struct.pack("<9I", 36, 0xfffd0002, nominal, 1, w, h, 1, 2, delay))
        for i in range(0, len(px), 4):
            r, g, b, a = px[i:i + 4]
            pr, pg, pb = ((r * a + 127) // 255, (g * a + 127) // 255, (b * a + 127) // 255)
            out += struct.pack("<I", (a << 24) | (pr << 16) | (pg << 8) | pb)
        chunks += out
        pos += len(out)
        frames.append(frame_raw(w, h, px, delay))
    data = b"Xcur" + struct.pack("<III", hdr_size, 0x10000, ntoc) + toc + chunks
    add("xcursor_sizes_anim", "xcursor", data, frames, 1,
        "3 sizes, 3-frame animation, comment (spec); tolerance 1: premultiplied storage, alpha >= 128")


# ---------------------------------------------------------------- Palm

PALM_SPECIAL = [(17, 17, 17), (34, 34, 34), (68, 68, 68), (85, 85, 85), (119, 119, 119), (136, 136, 136), (170, 170, 170),
                (187, 187, 187), (221, 221, 221), (238, 238, 238), (192, 192, 192), (128, 0, 0), (128, 0, 128), (0, 128, 0), (0, 128, 128)]


def palm_sys8():
    """Palm OS system palette, taken from Pillow's PalmImagePlugin table."""
    from PIL import PalmImagePlugin
    v = list(PalmImagePlugin._Palm8BitColormapValues)
    return v + [(0, 0, 0)] * (256 - len(v))


def palm_gray(bpp, idx):
    m = (1 << bpp) - 1
    g = 255 - (idx * 255) // m
    return (g, g, g)


def palm_rowbytes(w, bpp):
    return ((w * bpp + 15) // 16) * 2


def palm_pack_row(vals, bpp, rb):
    if bpp == 16:
        row = b"".join(struct.pack(">H", v) for v in vals)
    else:
        row = pack_bits(vals, bpp)
    return row + b"\0" * (rb - len(row))


def palm_scanline(rows, rb):
    out = bytearray()
    prev = bytes(rb)
    for row in rows:
        for j in range(0, rb, 8):
            flags = 0
            data = bytearray()
            for k in range(8):
                if j + k >= rb:
                    break
                if row[j + k] != prev[j + k] or (j + k) % 5 == 0:  # also some unchanged bytes sent literally
                    flags |= 0x80 >> k
                    data.append(row[j + k])
            out.append(flags)
            out += data
        prev = row
    return bytes(out)


def palm_rle(rows):
    out = bytearray()
    for row in rows:
        i = 0
        while i < len(row):
            run = 1
            while i + run < len(row) and run < 255 and row[i + run] == row[i]:
                run += 1
            out += bytes((run, row[i]))
            i += run
    return bytes(out)


def palm_packbits(rows, unit):
    out = bytearray()
    for row in rows:
        units = [row[i:i + unit] for i in range(0, len(row), unit)]
        i = 0
        while i < len(units):
            run = 1
            while i + run < len(units) and run < 128 and units[i + run] == units[i]:
                run += 1
            if run >= 2:
                out.append((1 - run) & 0xFF)
                out += units[i]
                i += run
            else:
                j = i
                lit = []
                while j < len(units) and len(lit) < 128 and not (j + 1 < len(units) and units[j + 1] == units[j]):
                    lit.append(units[j])
                    j += 1
                if not lit:
                    lit.append(units[j])
                    j += 1
                out.append(len(lit) - 1)
                out += b"".join(lit)
                i = j
    return bytes(out)


def palm_bitmap(w, h, bpp, version, vals, palette=None, comp=None, trans=None, direct_trans=None, pixfmt=0, next_off=0, sizes_incl=True):
    """vals: w*h indices (or 565 values for 16 bpp).  Returns header + data."""
    rb = palm_rowbytes(w, bpp)
    rows = [palm_pack_row(vals[y * w:(y + 1) * w], bpp, rb) for y in range(h)]
    if pixfmt == 2:
        rows = [b"".join(r[i + 1:i + 2] + r[i:i + 1] for i in range(0, len(r), 2)) for r in rows]
    flags = 0
    if comp is not None:
        flags |= 0x8000
    if palette is not None:
        flags |= 0x4000
    if trans is not None or direct_trans is not None:
        flags |= 0x2000
    if bpp == 16 and version == 2:
        flags |= 0x0400
    ctab = b""
    if palette is not None:
        ctab = struct.pack(">H", len(palette)) + b"".join(bytes((i, r, g, b)) for i, (r, g, b) in enumerate(palette))
    if bpp == 16 and version == 2:
        tr = direct_trans or (0, 0, 0)
        ctab += bytes((5, 6, 5, 0, 0)) + bytes(tr)
    if comp is None:
        data = b"".join(rows)
    else:
        if comp == 0:
            data = palm_scanline(rows, rb)
        elif comp == 1:
            data = palm_rle(rows)
        else:
            data = palm_packbits(rows, 2 if bpp == 16 else 1)
        if version == 3:
            data = struct.pack(">I", len(data)) + data
        else:
            data = struct.pack(">H", len(data) + (2 if sizes_incl else 0)) + data
    if version == 3:
        tv = trans if trans is not None else 0
        hdr = struct.pack(">HHHHBBBBBBHII", w, h, rb, flags, bpp, 3, 24, pixfmt, 0, comp if comp is not None else 0xFF, 72, tv, next_off)
    else:
        hdr = struct.pack(">HHHHBBHBBH", w, h, rb, flags, bpp, version, next_off // 4, trans or 0, comp if comp is not None else 0xFF, 0)
    return hdr + ctab + data


def to565(r, g, b):
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def from565(v):
    r, g, b = v >> 11, (v >> 5) & 63, v & 31
    return ((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2))


def build_palm():
    # Pillow-written: mode 1 (v0), L at 1/2/4 bpp (v1), P with colormap (v1)
    src = base_image(61, 37, 2)
    im1 = src.convert("1")
    bio = io.BytesIO()
    im1.save(bio, "PALM")
    add("palm_pillow_1", "palm", bio.getvalue(), [frame(im1)], 0, "Pillow-written v0 1 bpp")
    # (Pillow 12.3 cannot write L at 1/2/4 bpp: it marks the image P and fails on the palette)
    pim = src.convert("RGB").quantize(200)
    bio = io.BytesIO()
    pim.save(bio, "PALM")
    add("palm_pillow_p8", "palm", bio.getvalue(), [frame(pim)], 0, "Pillow-written v1 8 bpp with colour table")

    # spec-built variants
    rnd = random.Random(3)
    w, h = 45, 23
    sysp = palm_sys8()

    def blocky(maxv, w=w, h=h):
        return [((x // 5) * 7 + (y // 3) * 11 + (rnd.randrange(3) == 0)) % (maxv + 1) for y in range(h) for x in range(w)]

    def expect_idx(vals, pal, trans=None, w=w, h=h):
        px = bytearray()
        for v in vals:
            px += bytes(pal[v]) + (b"\x00" if v == trans else b"\xff")
        return frame_raw(w, h, px)

    vals = blocky(230)
    add("palm_v2_8_rle_sys", "palm", palm_bitmap(w, h, 8, 2, vals, comp=1), [expect_idx(vals, sysp)], 0, "v2 8 bpp RLE, system palette (spec)")
    pal = [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(40)]
    vals = blocky(39)
    add("palm_v2_8_packbits_ctab_trans", "palm", palm_bitmap(w, h, 8, 2, vals, palette=pal, comp=2, trans=5),
        [expect_idx(vals, pal, 5)], 0, "v2 8 bpp PackBits, colour table, transparent index (spec)")
    vals = blocky(15)
    add("palm_v2_4_scanline", "palm", palm_bitmap(w, h, 4, 2, vals, comp=0),
        [expect_idx(vals, [palm_gray(4, i) for i in range(16)])], 0, "v2 4 bpp scanline (spec)")
    vals = blocky(15)
    add("palm_v1_4_none", "palm", palm_bitmap(w, h, 4, 1, vals),
        [expect_idx(vals, [palm_gray(4, i) for i in range(16)])], 0, "v1 4 bpp gray uncompressed (spec)")
    vals = blocky(3)
    add("palm_v1_2_scanline", "palm", palm_bitmap(w, h, 2, 1, vals, comp=0),
        [expect_idx(vals, [palm_gray(2, i) for i in range(4)])], 0, "v1 2 bpp scanline (v1 compressed = scanline) (spec)")
    rgb = base_image(w, h, 9).convert("RGB").tobytes()
    vals = [to565(*rgb[i:i + 3]) for i in range(0, len(rgb), 3)]
    vals = [vals[(i // 4) * 4] if i % 3 else vals[i] for i in range(len(vals))]  # some runs
    tc = (255, 0, 0)
    for i in range(0, len(vals), 17):
        vals[i] = to565(*tc)

    def expect565(vals, trans=None, w=w, h=h):
        px = bytearray()
        for v in vals:
            px += bytes(from565(v)) + (b"\x00" if v == trans else b"\xff")
        return frame_raw(w, h, px)
    add("palm_v2_16_scanline_trans", "palm", palm_bitmap(w, h, 16, 2, vals, comp=0, direct_trans=tc),
        [expect565(vals, to565(*tc))], 0, "v2 16 bpp direct, scanline, transparent colour (spec)")
    add("palm_v2_16_packbits", "palm", palm_bitmap(w, h, 16, 2, vals, comp=2), [expect565(vals)], 0, "v2 16 bpp PackBits 16-bit units (spec)")
    add("palm_v3_16_le_packbits", "palm", palm_bitmap(w, h, 16, 3, vals, comp=2, pixfmt=2, trans=to565(*tc)),
        [expect565(vals, to565(*tc))], 0, "v3 16 bpp little-endian, PackBits, transparent value (spec)")
    vals8 = blocky(200)
    add("palm_v3_8_none", "palm", palm_bitmap(w, h, 8, 3, vals8), [expect_idx(vals8, sysp)], 0, "v3 8 bpp uncompressed (spec)")

    # bitmap family: v1 1 bpp -> v2 8 bpp -> separator -> v3 16 bpp
    v1 = [rnd.randrange(2) for _ in range(w * h)]
    b3 = palm_bitmap(w, h, 16, 3, vals, comp=1)
    b2 = palm_bitmap(w, h, 8, 2, vals8, comp=2)
    pad = lambda b: b + b"\0" * ((-len(b)) % 4)
    b1len = len(pad(palm_bitmap(w, h, 1, 1, v1, next_off=4)))
    b1 = pad(palm_bitmap(w, h, 1, 1, v1, next_off=b1len))
    b2 = pad(palm_bitmap(w, h, 8, 2, vals8, comp=2, next_off=len(pad(b2))))
    sep = struct.pack(">HHHHBBHBBH", 0, 0, 0, 0, 0xFF, 1, 0, 0, 0, 0)
    data = b1 + b2 + sep + b3
    add("palm_family", "palm", data, [expect_idx(v1, [palm_gray(1, 0), palm_gray(1, 1)]), expect_idx(vals8, sysp), expect565(vals)], 0,
        "family v1 1 bpp -> v2 8 bpp PackBits -> density separator -> v3 16 bpp RLE (spec)")


# ---------------------------------------------------------------- Nokia OTA

def build_otb():
    rnd = random.Random(7)
    for name, w, h, ext16 in (("otb_72x14", 72, 14, False), ("otb_odd_13x5", 13, 5, False), ("otb_ext_300x20", 300, 20, True)):
        bits = [rnd.randrange(2) for _ in range(w * h)]
        rows = b"".join(pack_bits(bits[y * w:(y + 1) * w], 1) for y in range(h))
        hdr = struct.pack(">BHHB", 0x10, w, h, 1) if ext16 else bytes((0, w, h, 1))
        px = bytearray()
        for v in bits:
            c = 0 if v else 255
            px += bytes((c, c, c, 255))
        add(name, "otb", hdr + rows, [frame_raw(w, h, px)], 0, "spec-built OTA bitmap" + (" (16-bit size field)" if ext16 else ""))


# ---------------------------------------------------------------- RISC OS sprite

ROS_PAL4 = [0xffffff, 0xbbbbbb, 0x777777, 0x000000]
ROS_PAL16 = [0xffffff, 0xdddddd, 0xbbbbbb, 0x999999, 0x777777, 0x555555, 0x333333, 0x000000,
             0x4499ff, 0xeeee00, 0x00cc00, 0xdd0000, 0xeeeebb, 0x558800, 0xffbb00, 0x00bbff]


def ros_pal256(k):
    # PRM: bits 0-1 tint, bit 2 red2, bit 3 blue2, bit 4 red3, bit 5 green2, bit 6 green3, bit 7 blue3
    t = k & 3
    r = t | (((k >> 2) & 1) << 2) | (((k >> 4) & 1) << 3)
    g = t | (((k >> 5) & 1) << 2) | (((k >> 6) & 1) << 3)
    b = t | (((k >> 3) & 1) << 2) | (((k >> 7) & 1) << 3)
    return (r * 17 << 16) | (g * 17 << 8) | b * 17


def ros_put(buf, bitpos, bpp, v):
    for k in range(bpp):
        if (v >> k) & 1:
            buf[(bitpos + k) >> 3] |= 1 << ((bitpos + k) & 7)


def ros_sprite(name, w, h, bpp, mode, vals, palette=None, mask=None, lw=0, new=False, alpha8=False):
    """vals: per pixel index / 16-bit / 0xRRGGBB values; mask: per pixel 0/1 (or 0..255 when alpha8)."""
    total = (lw + w) * bpp
    words = (total + 31) // 32
    first_bit = lw * bpp
    last_bit = (total - 1) % 32
    rows = bytearray()
    for y in range(h):
        row = bytearray(words * 4)
        for x in range(w):
            v = vals[y * w + x]
            if bpp == 32:
                row[(lw + x) * 4:(lw + x) * 4 + 4] = bytes(((v >> 16) & 255, (v >> 8) & 255, v & 255, 0))
            else:
                ros_put(row, (lw + x) * bpp, bpp, v)
        rows += row
    mrows = b""
    if mask is not None:
        mb = bytearray()
        for y in range(h):
            if not new:
                row = bytearray(words * 4)
                for x in range(w):
                    if mask[y * w + x]:
                        ros_put(row, (lw + x) * bpp, bpp, (1 << bpp) - 1)
            else:
                mbpp = 8 if alpha8 else 1
                row = bytearray(((mbpp * w + 31) // 32) * 4)
                for x in range(w):
                    ros_put(row, x * mbpp, mbpp, mask[y * w + x] if alpha8 else (1 if mask[y * w + x] else 0))
            mb += row
        mrows = bytes(mb)
    pal = b""
    if palette is not None:
        for (r, g, b) in palette:
            pal += bytes((0, r, g, b)) * 2
    image_off = 44 + len(pal)
    mask_off = image_off + len(rows) if mask is not None else image_off
    size = 44 + len(pal) + len(rows) + len(mrows)
    nm = name.encode()[:12].ljust(12, b"\0")
    hdr = struct.pack("<I", size) + nm + struct.pack("<8I", words - 1, h - 1, first_bit, last_bit, image_off, mask_off, mode, 0)[:28]
    return hdr + pal + rows + mrows


def ros_area(sprites):
    body = b"".join(sprites)
    return struct.pack("<III", len(sprites), 16, 16 + len(body)) + body


def build_rosprite():
    rnd = random.Random(21)
    sprites, frames = [], []

    def expect(w, h, vals, conv, mask=None, alpha8=False):
        px = bytearray()
        for i, v in enumerate(vals):
            c = conv(v)
            a = 255 if mask is None else (mask[i] if alpha8 else (255 if mask[i] else 0))
            px += bytes(((c >> 16) & 255, (c >> 8) & 255, c & 255, a))
        return frame_raw(w, h, px)

    def blocky(w, h, maxv):
        return [((x // 3) * 5 + (y // 2) * 3 + rnd.randrange(2)) % (maxv + 1) for y in range(h) for x in range(w)]

    def newmode(t, dpi=90):
        return (t << 27) | (dpi << 14) | (dpi << 1) | 1

    w, h = 37, 13
    v = blocky(w, h, 15)
    m = [1 if (x + y) % 4 else 0 for y in range(h) for x in range(w)]
    sprites.append(ros_sprite("old4mask", w, h, 4, 12, v, mask=m, lw=2))
    frames.append(expect(w, h, v, lambda k: ROS_PAL16[k], m))
    w, h = 30, 11
    pal = [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(256)]
    v = blocky(w, h, 255)
    sprites.append(ros_sprite("old8pal", w, h, 8, 28, v, palette=pal))
    frames.append(expect(w, h, v, lambda k: (pal[k][0] << 16) | (pal[k][1] << 8) | pal[k][2]))
    w, h = 19, 7
    v = blocky(w, h, 3)
    sprites.append(ros_sprite("old2", w, h, 2, 1, v, lw=3))
    frames.append(expect(w, h, v, lambda k: ROS_PAL4[k]))
    w, h = 45, 9
    v = blocky(w, h, 1)
    sprites.append(ros_sprite("old1", w, h, 1, 0, v))
    frames.append(expect(w, h, v, lambda k: 0xffffff if k == 0 else 0))
    w, h = 26, 10
    v = blocky(w, h, 255)
    sprites.append(ros_sprite("old8def", w, h, 8, 13, v))
    frames.append(expect(w, h, v, ros_pal256))
    w, h = 33, 12
    v = blocky(w, h, 1)
    m = [1 if (x * y) % 5 else 0 for y in range(h) for x in range(w)]
    sprites.append(ros_sprite("new1mask", w, h, 1, newmode(1), v, mask=m, new=True))
    frames.append(expect(w, h, v, lambda k: 0xffffff if k == 0 else 0, m))
    w, h = 21, 9
    rgb = base_image(w, h, 4).convert("RGB").tobytes()
    v = [(rgb[i] >> 3) | ((rgb[i + 1] >> 3) << 5) | ((rgb[i + 2] >> 3) << 10) for i in range(0, len(rgb), 3)]
    m = [1 if (x + 2 * y) % 3 else 0 for y in range(h) for x in range(w)]
    s5 = lambda c: int(c * 255 / 31 + 0.5)
    sprites.append(ros_sprite("new16mask", w, h, 16, newmode(5), v, mask=m, new=True))
    frames.append(expect(w, h, v, lambda k: (s5(k & 31) << 16) | (s5((k >> 5) & 31) << 8) | s5((k >> 10) & 31), m))
    w, h = 17, 8
    im = base_image(w, h, 5)
    rgba = im.tobytes()
    v = [(rgba[i] << 16) | (rgba[i + 1] << 8) | rgba[i + 2] for i in range(0, len(rgba), 4)]
    m = [rgba[i + 3] for i in range(0, len(rgba), 4)]
    sprites.append(ros_sprite("new32alpha", w, h, 32, newmode(6) | 0x80000000, v, mask=m, new=True, alpha8=True))
    frames.append(expect(w, h, v, lambda k: k, m, alpha8=True))
    w, h = 23, 6
    pal = [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(16)]
    v = blocky(w, h, 15)
    sprites.append(ros_sprite("new4pal", w, h, 4, newmode(3), v, palette=pal))
    frames.append(expect(w, h, v, lambda k: (pal[k][0] << 16) | (pal[k][1] << 8) | pal[k][2]))
    # a CMYK sprite (type 7) is skipped
    sprites.append(ros_sprite("cmyk", 4, 2, 32, newmode(7), [0] * 8))
    add("rosprite_all_kinds", "spr", ros_area(sprites), frames, 0,
        "old 1/2/4/8 bpp (wastage, old mask, custom/default palettes), new 1/4/16/32 bpp (1-bit / 8-bit alpha masks), CMYK skipped (spec)")


# ---------------------------------------------------------------- DEC SIXEL

VT340 = [(0, 0, 0), (20, 20, 80), (80, 13, 13), (20, 80, 20), (80, 20, 80), (20, 80, 80), (80, 80, 20), (53, 53, 53),
         (26, 26, 26), (33, 33, 60), (60, 26, 26), (33, 60, 33), (60, 33, 60), (33, 60, 60), (60, 60, 33), (80, 80, 80)]


def pct8(p):
    return (p * 255 + 50) // 100


def sixel_body(idx, w, h, skip=None):
    """Sixel data for an index image; pixels whose index == skip are not drawn."""
    out = []
    for band in range(0, h, 6):
        colors = sorted(set(idx[y * w + x] for y in range(band, min(h, band + 6)) for x in range(w)) - {skip})
        for c in colors:
            chars = []
            for x in range(w):
                bits = 0
                for b in range(6):
                    y = band + b
                    if y < h and idx[y * w + x] == c:
                        bits |= 1 << b
                chars.append(chr(63 + bits))
            line, i = "#%d" % c, 0
            while i < len(chars):
                j = i
                while j < len(chars) and chars[j] == chars[i]:
                    j += 1
                n = j - i
                line += ("!%d%s" % (n, chars[i])) if n > 3 else chars[i] * n
                i = j
            out.append(line + "$")
        out.append("-\n")
    return "".join(out)


def build_sixel():
    w, h = 61, 45
    q = base_image(w, h, 6).convert("RGB").quantize(30)
    pal = q.getpalette()[:90]
    idx = list(q.tobytes())
    pcts = [tuple(round(pal[i * 3 + k] * 100 / 255) for k in range(3)) for i in range(30)]
    defs = "".join("#%d;2;%d;%d;%d" % (i, *pcts[i]) for i in range(30))
    data = "\x1bP0;0;0q\"1;1;%d;%d" % (w, h) + defs + sixel_body(idx, w, h) + "\x1b\\"
    px = bytearray()
    for v in idx:
        px += bytes(pct8(c) for c in pcts[v]) + b"\xff"
    add("sixel_rgb_percent", "six", data.encode(), [frame_raw(w, h, px)], 0, "30 RGB-percent registers, repeats, height 45 (spec)")

    # transparent background: register 0 pixels are not drawn
    data = "\x1bP0;1;0q\"1;1;%d;%d" % (w, h) + defs + sixel_body(idx, w, h, skip=0) + "\x1b\\"
    px = bytearray()
    for v in idx:
        px += (bytes(pct8(c) for c in pcts[v]) + b"\xff") if v else b"\0\0\0\0"
    add("sixel_p2_transparent", "six", data.encode(), [frame_raw(w, h, px)], 0, "P2=1: undrawn pixels transparent (spec)")

    # HLS definitions with exact colours + default VT340 registers; no raster attributes
    hls = {16: (0, 50, 100, (0, 0, 255)), 17: (120, 50, 100, (255, 0, 0)), 18: (240, 50, 100, (0, 255, 0)),
           19: (60, 50, 100, (255, 0, 255)), 20: (0, 100, 0, (255, 255, 255)), 21: (300, 50, 100, (0, 255, 255))}
    w2, h2 = 40, 20
    rnd = random.Random(8)
    regs = list(range(1, 16)) + list(hls)
    idx2 = [regs[((x // 4) + (y // 3) * 3 + rnd.randrange(2)) % len(regs)] if (x + y) % 7 else 0 for y in range(h2) for x in range(w2)]
    defs = "".join("#%d;1;%d;%d;%d" % (k, a, b, c) for k, (a, b, c, _) in hls.items())
    data = "\x1bPq" + defs + sixel_body(idx2, w2, h2, skip=0) + "\x1b\\"
    px = bytearray()
    for v in idx2:
        if v in hls:
            px += bytes(hls[v][3]) + b"\xff"
        else:
            px += bytes(pct8(c) for c in VT340[v]) + b"\xff"   # 0 = background = register 0 (black)
    add("sixel_hls_vt340", "six", data.encode(), [frame_raw(w2, h2, px)], 0, "HLS registers, VT340 default registers, background reg 0, no raster attrs (spec)")

    # 8-bit C1 controls, two images in one stream
    a = sixel_body(idx2, w2, h2)
    data = b"\x90q" + a.encode() + b"\x9c" + b"\r\n" + b"\x900;0;0q" + ("#1;2;100;0;0" + "!%d~-" % 9 + "!%d~" % 9).encode() + b"\x9c"
    f1 = bytearray()
    for v in idx2:
        f1 += (bytes(hls[v][3]) if v in hls else bytes(pct8(c) for c in VT340[v])) + b"\xff"
    # second image: register 1 red, 9 x 12 filled (hls regs undefined there, so 16+ would be black)
    f2 = bytes((255, 0, 0, 255)) * (9 * 12)
    # first image uses HLS registers without definitions in this stream -> black (registers beyond 15 start black)
    f1 = bytearray()
    for v in idx2:
        f1 += (b"\0\0\0" if v in hls else bytes(pct8(c) for c in VT340[v])) + b"\xff"
    add("sixel_c1_two_images", "six", data, [frame_raw(w2, h2, f1), frame_raw(9, 12, f2)], 0, "8-bit DCS/ST, two images, undefined registers black (spec)")


# ---------------------------------------------------------------- MIFF

def miff_header(**kw):
    lines = ["id=ImageMagick  version=1.0"]
    for k, v in kw.items():
        k = k.replace("_", "-").replace("quantum-format", "quantum:format")
        if k.startswith("profile-"):
            k = "profile:" + k[8:]
        lines.append("%s=%s" % (k, v))
    return ("\n".join(lines) + "\n\f\n:\x1a").encode()


def samples(vals, depth, lsb=False):
    if depth == 8:
        return bytes(vals)
    out = bytearray()
    for v in vals:
        v16 = v * 257
        out += struct.pack("<H" if lsb else ">H", v16)
    return bytes(out)


def miff_rle(px, packet):
    out = bytearray()
    i = 0
    n = len(px) // packet
    while i < n:
        j = i
        while j + 1 < n and j - i < 255 and px[(j + 1) * packet:(j + 2) * packet] == px[i * packet:(i + 1) * packet]:
            j += 1
        out += px[i * packet:(i + 1) * packet] + bytes((j - i,))
        i = j + 1
    return bytes(out)


def zip_chunks(raw, rnd):
    z = zlib.compress(raw, 6)
    out = bytearray()
    i = 0
    while i < len(z):
        n = min(len(z) - i, rnd.randrange(50, 700))
        out += struct.pack(">I", n) + z[i:i + n]
        i += n
    return bytes(out)


def build_miff():
    import bz2
    rnd = random.Random(31)
    w, h = 41, 27
    im = base_image(w, h, 8)
    rgba = im.tobytes()
    rgb = im.convert("RGB").tobytes()
    gray = im.convert("L").tobytes()

    def rgbframe():
        return frame(im.convert("RGB"))

    hd = miff_header(**{"class": "DirectClass", "colors": 0, "alpha_trait": "Undefined", "columns": w, "rows": h, "depth": 8, "colorspace": "sRGB", "compression": "None"})
    add("miff_rgb8_none", "miff", hd + rgb, [rgbframe()], 0, "DirectClass sRGB 8-bit (spec)")
    hd = miff_header(**{"class": "DirectClass", "alpha_trait": "Blend", "columns": w, "rows": h, "depth": 8, "colorspace": "sRGB", "compression": "RLE"})
    flat = posterize(im)
    add("miff_rgba8_rle", "miff", hd + miff_rle(flat.tobytes(), 4), [frame(flat)], 0, "RGBA 8-bit RLE (spec)")
    hd = miff_header(**{"class": "DirectClass", "matte": "True", "columns": w, "rows": h, "depth": 16, "colorspace": "sRGB", "compression": "Zip"})
    add("miff_rgba16_zip", "miff", hd + zip_chunks(samples(rgba, 16), rnd), [frame(im)], 0, "RGBA 16-bit (IM6 matte) Zip, length-prefixed chunks (spec)")
    hd = miff_header(**{"class": "DirectClass", "columns": w, "rows": h, "depth": 16, "colorspace": "Gray", "endian": "LSB", "compression": "BZip"})
    add("miff_gray16_lsb_bzip", "miff", hd + struct.pack(">I", len(bz2.compress(samples(gray, 16, True)))) + bz2.compress(samples(gray, 16, True)),
        [frame(im.convert("L"))], 0, "Gray 16-bit LSB BZip (spec)")
    hd = miff_header(**{"class": "DirectClass", "columns": w, "rows": h, "depth": 8, "colorspace": "Gray", "compression": "None"})
    add("miff_gray8", "miff", hd + gray, [frame(im.convert("L"))], 0, "Gray 8-bit (spec)")
    cmyk = im.convert("CMYK")
    hd = miff_header(**{"class": "DirectClass", "columns": w, "rows": h, "depth": 8, "colorspace": "CMYK", "compression": "None"})
    add("miff_cmyk8", "miff", hd + cmyk.tobytes(), [frame(cmyk)], 1, "CMYK 8-bit; reference Pillow CMYK->RGB, tolerance 1 (rounding of (1-c)(1-k))")
    q = im.convert("RGB").quantize(77)
    pal = q.getpalette()[:77 * 3]
    alpha = [rgba[i + 3] for i in range(0, len(rgba), 4)]
    idxa = bytearray()
    for i, v in enumerate(q.tobytes()):
        idxa += bytes((v, alpha[i]))
    hd = miff_header(**{"class": "PseudoClass", "colors": 77, "matte": "True", "columns": w, "rows": h, "depth": 8, "colorspace": "sRGB", "compression": "None"})
    exp = bytearray()
    qr = q.convert("RGB").tobytes()
    for i in range(w * h):
        exp += qr[i * 3:i * 3 + 3] + bytes((alpha[i],))
    add("miff_pseudo8_alpha", "miff", hd + bytes(pal) + bytes(idxa), [frame_raw(w, h, exp)], 0, "PseudoClass 77 colours + alpha (spec)")
    # 16-bit PseudoClass with 300 colours, profile bytes before the colormap, Zip without version (plain stream)
    w3, h3 = 25, 24
    cols = [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(300)]
    idx = [(x * 12 + y) % 300 for y in range(h3) for x in range(w3)]
    cm = b"".join(samples(c, 16) for c in cols)
    px = b"".join(struct.pack(">H", v) for v in idx)
    hd = ("id=ImageMagick\nclass=PseudoClass  colors=300\ncolumns=%d  rows=%d  depth=16\ncompression=Zip\nprofile:icc=10\n{a comment: here}\n\f\n:\x1a" % (w3, h3)).encode()
    exp = bytearray()
    for v in idx:
        exp += bytes(cols[v]) + b"\xff"
    add("miff_pseudo16_zip_plain", "miff", hd + b"0123456789" + cm + zlib.compress(px), [frame_raw(w3, h3, exp)], 0,
        "PseudoClass 300 colours 16-bit, profile skipped, comment, Zip plain stream (no version) (spec)")
    # two images in one file
    hd1 = miff_header(**{"class": "DirectClass", "columns": w, "rows": h, "depth": 8, "colorspace": "sRGB", "compression": "None"})
    im2 = base_image(19, 13, 9).convert("RGB")
    hd2 = miff_header(**{"class": "DirectClass", "columns": 19, "rows": 13, "depth": 8, "colorspace": "sRGB", "compression": "RLE"})
    add("miff_two_images", "miff", hd1 + rgb + b"\n" + hd2 + miff_rle(im2.tobytes(), 3), [rgbframe(), frame(im2)], 0, "two images (None + RLE) (spec)")


# ---------------------------------------------------------------- WPG

def wpg_len(n):
    if n < 255:
        return bytes((n,))
    if n < 0x8000:
        return b"\xff" + struct.pack("<H", n)
    return b"\xff" + struct.pack("<HH", 0x8000 | (n >> 16), n & 0xFFFF)


def wpg_rec(t, body):
    return bytes((t,)) + wpg_len(len(body)) + body


def wpg_rle(rows):
    out = bytearray()
    prev = None
    i = 0
    while i < len(rows):
        row = rows[i]
        if prev is not None and row == prev:
            n = 1
            while i + n < len(rows) and rows[i + n] == row and n < 255:
                n += 1
            out += bytes((0, n))
            i += n
            continue
        j = 0
        lit = bytearray()
        while j < len(row):
            k = j
            while k < len(row) and row[k] == row[j] and k - j < 255:
                k += 1
            run = k - j
            if run >= 3:
                while lit:
                    out.append(min(len(lit), 127))
                    out += lit[:127]
                    del lit[:127]
                if row[j] == 0xFF:
                    out += bytes((0x80, run))
                else:
                    run = min(run, 127)
                    out += bytes((0x80 | run, row[j]))
                j += run
            else:
                lit += row[j:k]
                j = k
        while lit:
            out.append(min(len(lit), 127))
            out += lit[:127]
            del lit[:127]
        prev = row
        i += 1
    return bytes(out)


def build_wpg():
    rnd = random.Random(41)
    head = b"\xffWPC" + struct.pack("<I", 16) + bytes((1, 0x16, 1, 0)) + struct.pack("<HH", 0, 0)
    recs = [wpg_rec(0x0F, struct.pack("<HHH", 1, 100, 100))]
    frames = []
    pal = [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(256)]
    recs.append(wpg_rec(0x0E, struct.pack("<HH", 0, 256) + b"".join(bytes(c) for c in pal)))

    def bitmap(t, w, h, depth, vals, rot=0):
        if depth == 24:
            rows = [bytes(vals[y * w * 3:(y + 1) * w * 3]) for y in range(h)]
        else:
            rows = [pack_bits(vals[y * w:(y + 1) * w], depth) for y in range(h)]
        hdr = struct.pack("<5H", w, h, depth, 75, 75)
        if t == 0x14:
            hdr = struct.pack("<5H", rot, 0, 0, w, h) + hdr
        return wpg_rec(t, hdr + wpg_rle(rows))

    def expect(w, h, vals, conv, rot=0):
        px = bytearray(w * h * 4)
        for y in range(h):
            for x in range(w):
                ty = h - 1 - y if rot & 0x2000 else y
                tx = w - 1 - x if rot & 0x8000 else x
                c = conv(vals[y * w + x])
                px[(ty * w + tx) * 4:(ty * w + tx) * 4 + 4] = bytes(c) + b"\xff"
        return frame_raw(w, h, px)
    w, h = 63, 40
    v = [((x // 6) * 13 + (y // 5) * 7) % 256 if y % 9 else 255 for y in range(h) for x in range(w)]
    v = [255 if x > 50 else c for i, c in enumerate(v) for x in (i % w,)]
    for y in range(10, 14):  # identical rows -> row repeat opcode
        v[y * w:(y + 1) * w] = v[9 * w:10 * w]
    recs.append(bitmap(0x0B, w, h, 8, v))
    frames.append(expect(w, h, v, lambda k: pal[k]))
    recs.append(wpg_rec(0x05, struct.pack("<H", 2) + struct.pack("<4H", 0, 0, 50, 50)))  # polyline: not rendered
    w, h = 31, 17
    v = [rnd.randrange(16) for _ in range(w * h)]
    recs.append(bitmap(0x14, w, h, 4, v, rot=0x8000))
    frames.append(expect(w, h, v, lambda k: pal[k], 0x8000))
    w, h = 29, 11
    v = list(base_image(w, h, 3).convert("RGB").tobytes())
    recs.append(bitmap(0x0B, w, h, 24, v))
    frames.append(frame_raw(w, h, b"".join(bytes(v[i:i + 3]) + b"\xff" for i in range(0, len(v), 3))))
    w, h = 22, 9
    v = [rnd.randrange(4) for _ in range(w * h)]
    recs.append(bitmap(0x14, w, h, 2, v, rot=0x2000))
    frames.append(expect(w, h, v, lambda k: pal[k], 0x2000))
    recs.append(wpg_rec(0x10, b""))
    add("wpg1_bitmaps_palette", "wpg", head + b"".join(recs), frames, 0,
        "WPG1: 8 bpp (all RLE opcodes), 4 bpp type 2 mirrored, 24 bpp, 2 bpp flipped, palette record, a vector record (spec)")
    # no palette: 1 bpp black/white, 4 bpp EGA
    recs = [wpg_rec(0x0F, struct.pack("<HHH", 1, 10, 10))]
    w, h = 70, 300
    v1 = [(x // 7 + y // 9) & 1 for y in range(h) for x in range(w)]
    recs.append(bitmap(0x0B, w, h, 1, v1))
    ega = [(0, 0, 0), (0, 0, 168), (0, 168, 0), (0, 168, 168), (168, 0, 0), (168, 0, 168), (168, 84, 0), (168, 168, 168),
           (84, 84, 84), (84, 84, 252), (84, 252, 84), (84, 252, 252), (252, 84, 84), (252, 84, 252), (252, 252, 84), (252, 252, 252)]
    w2, h2 = 13, 7
    v4 = [rnd.randrange(16) for _ in range(w2 * h2)]
    recs.append(bitmap(0x0B, w2, h2, 4, v4))
    recs.append(wpg_rec(0x10, b""))
    add("wpg1_default_palettes", "wpg", head + b"".join(recs),
        [expect(w, h, v1, lambda k: (255, 255, 255) if k else (0, 0, 0)), expect(w2, h2, v4, lambda k: ega[k])], 0,
        "WPG1 1 bpp black/white and 4 bpp EGA without a palette record, long record length (spec)")


# ---------------------------------------------------------------- thumbnail caches

def jpeg_bytes(im, q=90):
    bio = io.BytesIO()
    im.convert("RGB").save(bio, "JPEG", quality=q)
    return bio.getvalue()


def img_bytes(im, fmt):
    bio = io.BytesIO()
    im.save(bio, fmt)
    return bio.getvalue()


def cmmm(version, payloads):
    """thumbcache_*.db with one entry per payload (None = empty entry)."""
    hdr = b"CMMM" + struct.pack("<II", version, 1)
    hdr += struct.pack("<III", 24, 0, len(payloads)) if version in (20, 21, 26) else struct.pack("<III", 0, 24, 0)
    out = bytearray(hdr)
    for k, pl in enumerate(payloads):
        ident = ("%016x" % (0x1234 + k)).encode("utf-16-le")
        data = pl or b""
        ident_b = ident if pl else b""
        pad = b"\0" * ((-(len(ident_b))) % 8)
        if version == 21:
            fixed = struct.pack("<IIIIII", len(ident_b), len(pad), len(data), 0, 0, 0) + struct.pack("<Q", 0)
        else:
            fixed = struct.pack("<IIIIII", len(ident_b), len(pad), len(data), 96, 96, 0) + struct.pack("<QQ", 0, 0)
        esz = 48 if version == 21 else 56
        body = fixed[:esz - 16]
        size = esz + len(ident_b) + len(pad) + len(data)
        size += (-size) % 8
        hsh = 0 if pl is None else 0xABCDEF00 + k
        entry = b"CMMM" + struct.pack("<IQ", size, hsh) + body
        entry = entry[:esz]
        entry += ident_b + pad + data
        entry += b"\0" * (size - len(entry))
        out += entry
    return bytes(out)


def cfb(streams):
    """Minimal OLE compound file (v3, 512-byte sectors) with the given
    (name, data) streams; streams below 4096 bytes go to the mini stream."""
    SS, END, FREE, FATSEC = 512, 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD
    small = [(n, d) for n, d in streams if len(d) < 4096]
    mini, minifat, starts = bytearray(), [], {}
    for n, d in small:
        k = max(1, (len(d) + 63) // 64)
        st = len(mini) // 64
        starts[n] = st
        minifat += [st + i + 1 for i in range(k - 1)] + [END]
        mini += d + b"\0" * (k * 64 - len(d))
    nsec = lambda b: (len(b) + SS - 1) // SS
    entries = [("Root Entry", 5, None)] + [(n, 2, d) for n, d in streams]
    dir_n = nsec(b"\0" * (128 * len(entries)))
    mf = b"".join(struct.pack("<I", v) for v in minifat)
    big = [(n, d) for n, d in streams if len(d) >= 4096]
    total = dir_n + nsec(mf) + nsec(mini) + sum(nsec(d) for _, d in big)
    nfat = 1
    while nfat * 128 < total + nfat:
        nfat += 1
    fat = [FATSEC] * nfat
    cur = nfat
    layout = {}

    def chain(count):
        nonlocal cur
        st = cur
        for i in range(count):
            fat.append(cur + 1 if i < count - 1 else END)
            cur += 1
        return st if count else END
    dir_start = chain(dir_n)
    mf_start = chain(nsec(mf))
    mini_start = chain(nsec(mini))
    for n, d in big:
        layout[n] = chain(nsec(d))
    fat += [FREE] * (nfat * 128 - len(fat))
    dirb = bytearray()
    for i, (n, t, d) in enumerate(entries):
        nm = (n + "\0").encode("utf-16-le")
        e = bytearray(128)
        e[0:len(nm)] = nm
        struct.pack_into("<HBB", e, 64, len(nm), t, 1)
        left, right, child = FREE, (i + 1 if 0 < i < len(entries) - 1 else FREE), (1 if i == 0 and len(entries) > 1 else FREE)
        struct.pack_into("<III", e, 68, left, right, child)
        if t == 5:
            struct.pack_into("<II", e, 116, mini_start, len(mini))
        else:
            struct.pack_into("<II", e, 116, starts[n] if len(d) < 4096 else layout[n], len(d))
        dirb += e
    hdr = bytearray(512)
    hdr[0:8] = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
    struct.pack_into("<HHHHH", hdr, 0x18, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<IIIIIIIII", hdr, 0x28, 0, nfat, dir_start, 0, 4096, mf_start if mf else END, nsec(mf), END, 0)
    for i in range(109):
        struct.pack_into("<I", hdr, 0x4C + i * 4, i if i < nfat else FREE)
    pad = lambda b: bytes(b) + b"\0" * ((-len(b)) % SS)
    out = bytes(hdr) + b"".join(struct.pack("<I", v) for v in fat) + pad(dirb) + pad(mf) + pad(mini)
    for n, d in big:
        out += pad(d)
    return out


def build_thumbcache():
    ims = [base_image(96, 64, 1), base_image(64, 96, 2), base_image(32, 32, 3), base_image(120, 90, 4)]
    payloads = [img_bytes(ims[0].convert("RGB"), "BMP"), jpeg_bytes(ims[1]), None, img_bytes(ims[2], "PNG")]
    refs = [frame(Image.open(io.BytesIO(p))) for p in payloads if p]
    add("thumbcache_v21_win7", "db", cmmm(21, payloads), refs, 6, "Win7 layout: BMP, JPEG, empty entry, PNG; ref = Pillow; tol 6 for the JPEG (two IDCTs)")
    add("thumbcache_v30_win10", "db", cmmm(30, payloads), refs, 6, "Win10 layout (width/height fields); ref = Pillow; tol 6 for the JPEG")
    # Thumbs.db: Catalog + streams "1", "2", "3" with the 12-byte XP header
    j = [jpeg_bytes(ims[k], 92) for k in (0, 3, 2)]
    j.append(jpeg_bytes(base_image(16, 16, 5), 50))  # small: mini stream
    streams = [("Catalog", b"\x10\x00\x07\x00" + b"\0" * 60)]
    for k, jb in enumerate(j):
        streams.append((str(k + 1)[::-1], struct.pack("<III", 12, k + 1, len(jb)) + jb))
    data = cfb(streams)
    refs = [frame(Image.open(io.BytesIO(jb))) for jb in j]
    assert any(len(d) < 4096 for _, d in streams[1:]) and any(len(d) >= 4096 for _, d in streams[1:])
    add("thumbs_db_ole", "db", data, refs, 6, "Thumbs.db OLE: Catalog skipped, FAT and mini-stream JPEG streams; ref = Pillow; tol 6")


# ---------------------------------------------------------------- camera raw previews

def build_raw_previews():
    im = base_image(160, 120, 6)
    jb = jpeg_bytes(im, 90)
    ref = frame(Image.open(io.BytesIO(jb)))
    hdr = bytearray(b"FUJIFILMCCD-RAW 0201FF383501" + b"FinePix S5Pro".ljust(32, b"\0") + b"0100" + bytes(20))
    hdr += struct.pack(">II", 160, len(jb))
    hdr += struct.pack(">II", 160 + len(jb), 32) + struct.pack(">II", 192 + len(jb), 64)
    hdr += bytes(160 - len(hdr))
    data = bytes(hdr) + jb + bytes(32) + bytes(range(64))
    add("raf_preview", "raf", data, [ref], 6, "RAF embedded JPEG; ref = Pillow; tol 6")

    # MRW: big-endian TIFF, maker note 0x0088/0x0089, preview with 0x00 first byte
    def ifd(entries, next_off, be=True):
        e = struct.pack(">H" if be else "<H", len(entries))
        for tag, typ, cnt, val in entries:
            e += struct.pack(">HHII" if be else "<HHII", tag, typ, cnt, val)
        return e + struct.pack(">I" if be else "<I", next_off)
    # layout: header 8, IFD0 at 8 (2 entries: 30 bytes), Exif IFD at 38 (1 entry: 18), maker note at 56 (2 entries: 30), jpeg at 86
    ifd0 = ifd([(0x010F, 2, 4, 0x4D494E00), (0x8769, 4, 1, 38)], 0)
    exif = ifd([(0x927C, 7, 30, 56)], 0)
    mn = ifd([(0x0088, 4, 1, 86), (0x0089, 4, 1, len(jb))], 0)
    tiff = b"MM\0\x2a" + struct.pack(">I", 8) + ifd0 + exif + mn
    assert len(tiff) == 86
    tiff += b"\x00" + jb[1:]
    blocks = b"\0PRD" + struct.pack(">I", 24) + bytes(8) + struct.pack(">HHHH", 120, 160, 120, 160) + bytes((12, 12, 0x59, 0, 0, 0, 0, 0))
    blocks += b"\0TTW" + struct.pack(">I", len(tiff)) + tiff
    blocks += b"\0WBG" + struct.pack(">I", 12) + bytes(12)
    blocks += b"\0RIF" + struct.pack(">I", 28) + bytes(28)
    data = b"\0MRM" + struct.pack(">I", len(blocks)) + blocks + bytes(160 * 120 * 3 // 2)
    add("mrw_makernote_preview", "mrw", data, [ref], 6, "MRW maker note 0x0088 preview with 0x00 SOI byte; ref = Pillow; tol 6")
    # little-endian TIFF, IFD1 JPEGInterchangeFormat
    im2 = base_image(64, 48, 7)
    jb2 = jpeg_bytes(im2, 85)
    ifd0 = ifd([(0x010F, 2, 4, 0)], 26, False)   # 8 + 18 = 26
    ifd1 = ifd([(0x0201, 4, 1, 26 + 30), (0x0202, 4, 1, len(jb2))], 0, False)
    tiff = b"II\x2a\0" + struct.pack("<I", 8) + ifd0 + ifd1
    assert len(tiff) == 56
    tiff += jb2
    blocks = b"\0TTW" + struct.pack(">I", len(tiff)) + tiff
    data = b"\0MRM" + struct.pack(">I", len(blocks)) + blocks + bytes(100)
    add("mrw_ifd1_preview", "mrw", data, [frame(Image.open(io.BytesIO(jb2)))], 6, "MRW little-endian TIFF, IFD1 thumbnail; ref = Pillow; tol 6")

    # X3F: JPEG preview, uncompressed RGB preview, a raw section (not decoded)
    rgbim = base_image(37, 21, 8).convert("RGB")
    stride = (37 * 3 + 3) & ~3
    rows = b"".join(rgbim.tobytes()[y * 111:(y + 1) * 111] + bytes(stride - 111) for y in range(21))
    secs = [
        (b"IMA2", b"SECi" + struct.pack("<6I", 0x20000, 2, 18, 160, 120, 0) + jb),
        (b"IMA2", b"SECi" + struct.pack("<6I", 0x20000, 2, 3, 37, 21, stride) + rows),
        (b"IMA2", b"SECi" + struct.pack("<6I", 0x20000, 3, 30, 8, 8, 0) + bytes(64)),
    ]
    head = b"FOVb" + struct.pack("<I", 0x20001) + bytes(16) + struct.pack("<IIII", 0, 160, 120, 0)
    body = bytearray(head)
    dirents = b""
    for t, sec in secs:
        body += bytes((-len(body)) % 4)
        dirents += struct.pack("<II", len(body), len(sec)) + t
        body += sec
    body += bytes((-len(body)) % 4)
    dpos = len(body)
    body += b"SECd" + struct.pack("<II", 0x20000, len(secs)) + dirents + struct.pack("<I", dpos)
    add("x3f_previews", "x3f", body, [ref, frame(rgbim)], 6, "X3F: JPEG preview (tol 6 vs Pillow) + uncompressed RGB preview; raw section skipped (spec)")


# ---------------------------------------------------------------- PICT

def ffmpeg_pict(data, tmpdir):
    """ffmpeg's qdraw decode of a PICT as RGBA bytes, or None."""
    src = os.path.join(tmpdir, "ff_in.pct")
    dst = os.path.join(tmpdir, "ff_out.png")
    with open(src, "wb") as f:
        f.write(data)
    if os.path.exists(dst):
        os.remove(dst)
    r = run([FFMPEG, "-v", "error", "-f", "qdraw_pipe", "-i", src, "-frames:v", "1", "-y", dst], os.path.join(tmpdir, "ff.log"), 60)
    if r.returncode != 0 or not os.path.exists(dst):
        return None
    im = Image.open(dst).convert("RGBA")
    return im.size, im.tobytes()


def pict_rect(t, l, b, r):
    return struct.pack(">hhhh", t, l, b, r)


def pict_v2(frame_rect, ops, header=True, ext_src=None):
    """ops: list of byte strings (opcode + data, even-aligned by the caller)."""
    t, l, b, r = frame_rect
    body = b"\x00\x11\x02\xff"
    if ext_src is None:
        body += b"\x0c\x00" + struct.pack(">hhII", -1, -1, 0, 0) + pict_rect(t, l, b, r) + bytes(4)
    else:
        body += b"\x0c\x00" + struct.pack(">hHII", -2, 0, 72 << 16, 72 << 16) + pict_rect(*ext_src) + bytes(4)
    for op in ops:
        body += op
        if len(body) & 1:
            body += b"\0"
    body += b"\x00\xff"
    pic = struct.pack(">H", (10 + len(body)) & 0xFFFF) + pict_rect(t, l, b, r) + body
    return (bytes(512) if header else b"") + pic


def pict_rows(rows, row_bytes, unit=1):
    out = b""
    for row in rows:
        if row_bytes < 8:
            out += row
            continue
        pb = palm_packbits([row], unit)
        out += (struct.pack(">H", len(pb)) if row_bytes > 250 else bytes((len(pb),))) + pb
    return out


def pixmap(row_bytes, bounds, pack_type, pixel_size, cmp_count, cmp_size, pixel_type=0):
    return struct.pack(">H", row_bytes | 0x8000) + pict_rect(*bounds) + struct.pack(">HHIIIHHHHIII", 0, pack_type, 0, 72 << 16, 72 << 16, pixel_type, pixel_size, cmp_count, cmp_size, 0, 0, 0)


def ctab(colors):
    return struct.pack(">IHH", 0, 0, len(colors) - 1) + b"".join(struct.pack(">HHHH", i, r * 257, g * 257, b * 257) for i, (r, g, b) in enumerate(colors))


def packbits_rect(bounds, bpp, idx, colors, src=None, dst=None, op=0x98):
    t, l, b, r = bounds
    w, h = r - l, b - t
    rb = ((w * bpp + 15) // 16) * 2
    rows = [pack_bits(idx[y * w:(y + 1) * w], bpp).ljust(rb, b"\0") for y in range(h)]
    body = struct.pack(">H", op) + pixmap(rb, bounds, 0, bpp, 1, bpp) + ctab(colors) + pict_rect(*(src or bounds)) + pict_rect(*(dst or bounds)) + struct.pack(">H", 0)
    if op & 1:
        body += struct.pack(">H", 10) + pict_rect(*(dst or bounds))
    rows_b = pict_rows(rows, rb) if op != 0x90 else b"".join(rows)
    return body + rows_b


def direct_rect(bounds, rgb, bpp=32, pack_type=4, cmp_count=3):
    t, l, b, r = bounds
    w, h = r - l, b - t
    rows = []
    if bpp == 32:
        rb = w * 4
        for y in range(h):
            px = rgb[y * w * 3:(y + 1) * w * 3]
            if pack_type == 4:
                planes = b"".join(bytes(px[c::3]) for c in range(3))
                rows.append((bytes([255]) * w if cmp_count == 4 else b"") + planes)
            else:
                rows.append(b"".join(b"\0" + bytes(px[i:i + 3]) for i in range(0, len(px), 3)))
        data = pict_rows(rows, rb, 1) if pack_type == 4 else b"".join(rows)
    else:
        rb = w * 2
        for y in range(h):
            px = rgb[y * w * 3:(y + 1) * w * 3]
            rows.append(b"".join(struct.pack(">H", ((px[i] >> 3) << 10) | ((px[i + 1] >> 3) << 5) | (px[i + 2] >> 3)) for i in range(0, len(px), 3)))
        data = pict_rows(rows, rb, 2)
    return b"\x00\x9a" + struct.pack(">I", 0xFF) + pixmap(rb, bounds, pack_type, bpp, cmp_count, 8 if bpp == 32 else 5, 16) + pict_rect(*bounds) + pict_rect(*bounds) + struct.pack(">H", 0) + data


def build_pict():
    import tempfile
    tmp = tempfile.mkdtemp(prefix="oracle_misc_pict_")
    rnd = random.Random(51)
    for w, h in ((45, 30), (300, 24)):
        q = base_image(w, h, 10).convert("RGB").quantize(120)
        pal = q.getpalette()[:360]
        colors = [tuple(pal[i * 3:i * 3 + 3]) for i in range(120)] + [(0, 0, 0)] * 136
        idx = list(q.tobytes())
        ops = [struct.pack(">H", 0x1E), struct.pack(">HH", 0x01, 10) + pict_rect(0, 0, h, w), packbits_rect((0, 0, h, w), 8, idx, colors)]
        data = pict_v2((0, 0, h, w), ops)
        exp = frame(q)
        ff = ffmpeg_pict(data, tmp)
        note = "PackBitsRect 8 bpp + colour table, %d px wide" % w
        if ff and ff[0] == (w, h):
            check_second_reader("pict_packbits8_%d" % w, ff[1], exp[2])
            note += "; ffmpeg qdraw agrees"
        else:
            note += "; ffmpeg cannot decode it (its qdraw rejects packed rows with rowBytes <= 250)"
        add("pict_v2_packbits8_w%d" % w, "pct", data, [exp], 0, note + " (spec)")

    for w, h, name, kw in ((45, 30, "pict_v2_direct32_pack4", dict(bpp=32, pack_type=4, cmp_count=3)), (300, 20, "pict_v2_direct32_pack4_wide", dict(bpp=32, pack_type=4, cmp_count=3)),
                           (300, 20, "pict_v2_direct32_argb_pack4_wide", dict(bpp=32, pack_type=4, cmp_count=4)), (45, 30, "pict_v2_direct32_unpacked", dict(bpp=32, pack_type=1, cmp_count=3)),
                           (45, 30, "pict_v2_direct16", dict(bpp=16, pack_type=3, cmp_count=3)), (300, 20, "pict_v2_direct16_wide", dict(bpp=16, pack_type=3, cmp_count=3))):
        rgbp = posterize(base_image(w, h, 11).convert("RGB"), 4)
        data = pict_v2((0, 0, h, w), [direct_rect((0, 0, h, w), rgbp.tobytes(), **kw)], header=name != "pict_v2_direct32_unpacked")
        if kw["bpp"] == 16:
            raw = rgbp.tobytes()
            px = bytearray()
            for i in range(0, len(raw), 3):
                px += bytes(((v >> 3) << 3 | (v >> 3) >> 2) for v in raw[i:i + 3]) + b"\xff"
            exp = frame_raw(w, h, px)
        else:
            exp = frame(rgbp)
        ff = ffmpeg_pict(data, tmp)
        note = "DirectBitsRect %d bpp pack type %d cmpCount %d, %d px wide" % (kw["bpp"], kw["pack_type"], kw["cmp_count"], w)
        if ff and ff[0] == (w, h):
            check_second_reader(name, ff[1], exp[2])
            note += "; ffmpeg qdraw agrees"
        else:
            note += "; ffmpeg cannot decode it"
        add(name, "pct", data, [exp], 0, note + " (spec)")

    # composite: white canvas, two pixmaps (4 and 2 bpp, one scaled 2x), vector ops skipped, region variant
    W, H = 60, 40
    canvas = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    c4 = [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(16)]
    i4 = [rnd.randrange(16) for _ in range(10 * 8)]
    c2 = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (20, 20, 20)]
    i2 = [rnd.randrange(4) for _ in range(12 * 6)]
    ops = [struct.pack(">HH", 0x01, 10) + pict_rect(0, 0, H, W),
           struct.pack(">H", 0x20) + struct.pack(">hhhh", 0, 0, 30, 30),                    # line (vector)
           struct.pack(">H", 0x30) + pict_rect(1, 1, 20, 20),                                # frameRect (vector)
           struct.pack(">HHH", 0xA1, 100, 4) + b"abcd",                                      # long comment
           packbits_rect((0, 0, 8, 10), 4, i4, c4, src=(0, 0, 8, 10), dst=(5, 3, 21, 23)),   # scaled 2x
           packbits_rect((100, 200, 106, 212), 2, i2, c2, dst=(30, 40, 36, 52), op=0x99),    # region variant, bounds offset
           struct.pack(">H", 0x50) + pict_rect(2, 2, 9, 9)]                                  # frameOval (vector)
    data = pict_v2((0, 0, H, W), ops)
    px = canvas.load()
    for y in range(16):
        for x in range(20):
            c = c4[i4[(y // 2) * 10 + x // 2]]
            px[3 + x, 5 + y] = c + (255,)
    for y in range(6):
        for x in range(12):
            px[40 + x, 30 + y] = c2[i2[y * 12 + x]] + (255,)
    add("pict_v2_composite", "pct", data, [frame(canvas)], 0, "4 bpp scaled 2x + 2 bpp PackBitsRgn at an offset on a white canvas, vector ops skipped (spec)")

    # version 1: BitsRect (rowBytes < 8, unpacked) and PackBitsRect 1-bit BitMaps
    W, H = 40, 12
    b1 = [rnd.randrange(2) for _ in range(30 * 12)]
    b2 = [(x // 3 + y) & 1 for y in range(4) for x in range(40)]
    rb1 = ((30 + 15) // 16) * 2   # 4: unpacked
    rb2 = ((40 + 15) // 16) * 2   # 6: unpacked too -> use 80 px wide bitmap clipped by dst for packed rows
    b3w = 80
    b3 = [(x // 5 + y) & 1 for y in range(4) for x in range(b3w)]
    rb3 = ((b3w + 15) // 16) * 2  # 10: packed
    ops = b"\x11\x01" + b"\x01" + struct.pack(">H", 10) + pict_rect(0, 0, H, W)
    ops += b"\x90" + struct.pack(">H", rb1) + pict_rect(0, 0, 12, 30) + pict_rect(0, 0, 12, 30) + pict_rect(0, 0, 12, 30) + struct.pack(">H", 0)
    ops += b"".join(pack_bits(b1[y * 30:(y + 1) * 30], 1).ljust(rb1, b"\0") for y in range(12))
    rows3 = [pack_bits(b3[y * b3w:(y + 1) * b3w], 1).ljust(rb3, b"\0") for y in range(4)]
    ops += b"\x98" + struct.pack(">H", rb3) + pict_rect(0, 0, 4, b3w) + pict_rect(0, 0, 4, 10) + pict_rect(8, 30, 12, 40) + struct.pack(">H", 0)
    ops += pict_rows(rows3, rb3)
    ops += b"\xff"
    data = struct.pack(">H", 10 + len(ops)) + pict_rect(0, 0, H, W) + ops
    canvas = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    px = canvas.load()
    for y in range(12):
        for x in range(30):
            px[x, y] = (0, 0, 0, 255) if b1[y * 30 + x] else (255, 255, 255, 255)
    for y in range(4):
        for x in range(10):
            px[30 + x, 8 + y] = (0, 0, 0, 255) if b3[y * b3w + x] else (255, 255, 255, 255)
    add("pict_v1_bitmaps", "pct", data, [frame(canvas)], 0, "PICT v1 (no 512 header): BitsRect unpacked + PackBitsRect 1-bit, src sub-rect (spec)")

    # extended v2 header: drawing coordinates offset by the native source rectangle
    W, H = 30, 20
    q2 = base_image(W, H, 12).convert("RGB").quantize(50)
    p2 = q2.getpalette()[:150]
    col2 = [tuple(p2[i * 3:i * 3 + 3]) for i in range(50)]
    bounds = (70, 100, 70 + H, 100 + W)
    data = pict_v2((0, 0, H, W), [struct.pack(">HH", 0x01, 10) + pict_rect(*bounds), packbits_rect(bounds, 8, list(q2.tobytes()), col2)], ext_src=bounds)
    add("pict_v2_ext_header_origin", "pct", data, [frame(q2)], 0, "version -2 header: native srcRect gives the canvas origin (spec)")

    # CompressedQuickTime JPEG
    W, H = 64, 48
    jim = base_image(W, H, 13)
    jb = jpeg_bytes(jim, 90)
    idsc = struct.pack(">I", 86) + b"jpeg" + bytes(8) + struct.pack(">HH", 0, 0) + b"appl" + struct.pack(">II", 0, 512) + struct.pack(">HH", W, H) + \
        struct.pack(">II", 72 << 16, 72 << 16) + struct.pack(">I", len(jb)) + struct.pack(">H", 1) + bytes(32) + struct.pack(">hh", 24, -1)
    assert len(idsc) == 86
    qt = struct.pack(">H", 0) + struct.pack(">9I", 1 << 16, 0, 0, 0, 1 << 16, 0, 0, 0, 1 << 30) + struct.pack(">I", 0) + bytes(8) + struct.pack(">H", 0) + \
        pict_rect(0, 0, H, W) + struct.pack(">II", 0, 0) + idsc + jb
    data = pict_v2((0, 0, H, W), [struct.pack(">HI", 0x8200, len(qt)) + qt])
    add("pict_v2_quicktime_jpeg", "pct", data, [frame(Image.open(io.BytesIO(jb)))], 6, "CompressedQuickTime 'jpeg'; ref = Pillow; tol 6 (spec)")


BUILDERS = [build_icns, build_ani, build_xcursor, build_palm, build_otb, build_rosprite, build_sixel, build_miff, build_wpg, build_thumbcache, build_raw_previews, build_pict]


# ---------------------------------------------------------------- runner

def read_dump(path):
    frames = []
    with open(path, "rb") as f:
        n = int(f.readline())
        for _ in range(n):
            w, h, delay = (int(v) for v in f.readline().split())
            frames.append((w, h, f.read(w * h * 4), delay))
    return frames


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    fuzz = "--no-fuzz" not in sys.argv
    if len(args) < 2:
        print(__doc__)
        return 1
    dump, work = os.path.abspath(args[0]), os.path.abspath(args[1])
    flt = args[2] if len(args) > 2 else ""
    os.makedirs(work, exist_ok=True)
    for b in BUILDERS:
        b()
    passed = failed = 0
    fuzz_ok = fuzz_bad = 0
    for name, ext, data, frames, tol, note, codec in FIXTURES:
        if flt and flt not in name:
            continue
        path = os.path.join(work, name + "." + ext)
        with open(path, "wb") as f:
            f.write(data)
        raw = os.path.join(work, name + ".raw")
        cmd = [dump, path, raw] + ([codec] if codec else [])
        r = run(cmd, os.path.join(work, name + ".log"), 120)
        out = r.stdout.strip()
        if r.returncode != 0:
            print("FAIL %-32s xxvis: %s %s" % (name, out, r.stderr.strip()))
            failed += 1
            continue
        got = read_dump(raw)
        msg = None
        if len(got) != len(frames):
            msg = "%d frames, expected %d" % (len(got), len(frames))
        worst_all = 0
        for i, (e, g) in enumerate(zip(frames, got)):
            if msg:
                break
            if (e[0], e[1]) != (g[0], g[1]):
                msg = "frame %d size %dx%d, expected %dx%d" % (i, g[0], g[1], e[0], e[1])
                break
            if e[3] is not None and e[3] != g[3]:
                msg = "frame %d delay %d, expected %d" % (i, g[3], e[3])
                break
            bad, worst = same_pixels(e[2], g[2], tol)
            worst_all = max(worst_all, worst)
            if bad:
                first = next(k for k in range(0, len(e[2]), 4) if not (e[2][k + 3] == 0 and g[2][k + 3] == 0) and max(abs(e[2][k + j] - g[2][k + j]) for j in range(4)) > tol)
                msg = "frame %d: %d pixels off (max %d, tolerance %d), first at (%d,%d) expected %s got %s" % (
                    i, bad, worst, tol, (first // 4) % e[0], (first // 4) // e[0], tuple(e[2][first:first + 4]), tuple(g[2][first:first + 4]))
        if msg:
            print("FAIL %-32s %s" % (name, msg))
            failed += 1
        else:
            print("PASS %-32s %s, %d frame(s), max diff %d, tol %d - %s" % (name, out.split()[0], len(got), worst_all, tol, note))
            passed += 1
        if fuzz:
            fc = [dump, "--fuzz", path, str(zlib.crc32(name.encode())), str(FUZZ_COUNT)] + ([codec] if codec else [])
            try:
                r = run(fc, os.path.join(work, name + ".fuzz.log"), 300)
                worst = float(r.stdout.split()[-2]) if r.returncode == 0 and "worst" in r.stdout else -1
                if r.returncode != 0 or worst < 0 or worst > 5.0:
                    print("FUZZ-FAIL %-27s exit %d %s" % (name, r.returncode, r.stdout.strip()))
                    fuzz_bad += 1
                else:
                    fuzz_ok += 1
            except subprocess.TimeoutExpired:
                print("FUZZ-FAIL %-27s timeout" % name)
                fuzz_bad += 1
    print("oracle_misc: %d passed, %d failed; damaged-input: %d ok, %d failed" % (passed, failed, fuzz_ok, fuzz_bad))
    return 1 if failed or fuzz_bad else 0


if __name__ == "__main__":
    sys.exit(main())
