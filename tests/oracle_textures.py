# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Decoder oracle for the GPU texture codecs (ktx, ktx2, pvr, pkm, astc, vtf,
fsh, tpl, bntx, gvr, pvr2, ctex).

usage: python -I oracle_textures.py <xxvis_dump> <work dir> [filter] [--damage] [--keep]

Every fixture is written by this script from the container specification and
decoded by xxvis_dump; the pixels are compared with a reference that does not
come from the decoder under test:

  BC1..BC7 blocks      Pillow's DDS decoder (the same random blocks wrapped in a DDS file)
                       BC2/BC3 use legacy DXT3/DXT5 when a capability probe rejects DXGI.
  ETC1/ETC2/EAC, ASTC,
  PVRTC1 blocks        the pure-Python decoders in tests/texref (written from the
                       specifications, independently of the C code)
  uncompressed pixels  the known source pixels, quantised to the stored depth
  GX / Dreamcast / FSH the known source pixels (encoders in this script); block
                       variants through Pillow or small Python references here

The tolerance is 0 everywhere except where a fixture says otherwise.
--damage also feeds truncated and bit-flipped copies of every fixture to the
decoder: it must end with a normal exit code within the time limit.

Every decoder run goes through a memory / time / output capped runner.
Exit 0 when everything matches, 1 on a mismatch, 77 when Pillow is missing.
"""
import functools
import io
import os
import random
import struct
import subprocess
import sys
import zlib

try:
    from PIL import Image
except ModuleNotFoundError as exc:
    if exc.name != "PIL":
        raise
    print("Pillow not installed: skipping")
    sys.exit(77)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "texref"))
import astc as ref_astc  # noqa: E402
import etc as ref_etc  # noqa: E402
import pvrtc as ref_pvrtc  # noqa: E402

CAPPED_RUN = os.environ.get("XXVIS_CAPPED_RUN", os.path.join(os.path.dirname(os.path.abspath(__file__)), "capped_run.py"))
TIMEOUT = 20

FIXTURES = []  # dicts: name ext data w h exp tol frame


def add(name, ext, data, w, h, exp, tol=0, frame=0):
    assert len(exp) == w * h * 4, (name, len(exp), w, h)
    if "bc6h" in name:
        # Pillow interpolates BC6H endpoints as (a*(64-w) + b*w) >> 6; the format description (and the
        # decoder under test) adds 32 before the shift.  Proven with tools/dbg_bc6c.py: 300 of 300 probe
        # blocks.  After the reduction to 8 bits that is at most 1.
        tol = max(tol, 1)
    FIXTURES.append(dict(name=name, ext=ext, data=bytes(data), w=w, h=h, exp=bytes(exp), tol=tol, frame=frame))


# ---------------------------------------------------------------------------
# source image and uncompressed layouts
# ---------------------------------------------------------------------------

def source(w, h):
    """RGBA test picture: gradients, a disc, a transparent box, every alpha."""
    px = bytearray(w * h * 4)
    for y in range(h):
        for x in range(w):
            r = (x * 255) // max(1, w - 1)
            g = (y * 255) // max(1, h - 1)
            b = (x * 7 + y * 13) & 255
            a = (x * 29 + y * 17) & 255
            if (x - w // 3) ** 2 + (y - h // 2) ** 2 < (min(w, h) // 4) ** 2:
                r, g, b, a = 255, 32, 0, 255
            if w // 2 <= x < w // 2 + w // 5 and h // 5 <= y < h // 2:
                r, g, b, a = 0, 0, 0, 0
            px[(y * w + x) * 4:(y * w + x) * 4 + 4] = bytes((r, g, b, a))
    return bytes(px)


def chan(order, es=1, kind="unorm", be=False):
    """Channels stored one after another, es bytes each."""
    return dict(type="chan", order=order, es=es, kind=kind, be=be, bytes=len(order) * es)


def packed(nbytes, r=None, g=None, b=None, a=None, be=False, grey=False):
    """Bit fields (shift, bits) of one word."""
    return dict(type="packed", ch=(r, g, b, a), be=be, bytes=nbytes, grey=grey)


def _half(f):
    return struct.unpack("<H", struct.pack("<e", f))[0]


def layout_encode(lay, src, w, h, row_align=1):
    """Returns (stored bytes, expected RGBA) for the source picture."""
    out = bytearray()
    exp = bytearray()
    for y in range(h):
        row = bytearray()
        for x in range(w):
            p = src[(y * w + x) * 4:(y * w + x) * 4 + 4]
            e = [0, 0, 0, 255]
            if lay["type"] == "chan":
                es, kind = lay["es"], lay["kind"]
                for c in lay["order"]:
                    ci = "rgba".find("r" if c == "l" else c)
                    v = p[ci] if c != "x" else 0
                    if kind == "unorm":
                        q = v if es == 1 else v * 257
                        row += q.to_bytes(es, "big" if lay["be"] else "little")
                        ev = v
                    elif kind == "snorm":
                        mx = 127 if es == 1 else 32767
                        q = round(v * 2 * mx / 255) - mx
                        row += (q & (0xFF if es == 1 else 0xFFFF)).to_bytes(es, "big" if lay["be"] else "little")
                        ev = ((q + mx) * 255 + mx) // (2 * mx)
                    elif kind == "half":
                        row += struct.pack(">e" if lay["be"] else "<e", v / 255.0)
                        ev = v
                    else:
                        row += struct.pack(">f" if lay["be"] else "<f", v / 255.0)
                        ev = v
                    if c == "l":
                        e[0] = e[1] = e[2] = ev
                    elif c != "x":
                        e[ci] = ev
            else:
                word = 0
                for ci, f in enumerate(lay["ch"]):
                    if not f:
                        continue
                    shift, bits = f
                    mx = (1 << bits) - 1
                    q = (p[ci] * mx + 127) // 255
                    word |= q << shift
                    e[ci] = (q * 255 + mx // 2) // mx if bits != 8 else q
                if lay["grey"]:
                    e[1] = e[2] = e[0]
                row += word.to_bytes(lay["bytes"], "big" if lay["be"] else "little")
            exp += bytes(e)
        while row_align > 1 and len(row) % row_align:
            row.append(0)
        out += row
    return bytes(out), bytes(exp)


# ---------------------------------------------------------------------------
# block formats: random blocks and their references
# ---------------------------------------------------------------------------

def dds_dx10(dxgi, w, h, data):
    hdr = b"DDS " + struct.pack("<7I", 124, 0x1007, h, w, len(data), 0, 1) + b"\0" * 44
    hdr += struct.pack("<8I", 32, 4, 0x30315844, 0, 0, 0, 0, 0) + struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    hdr += struct.pack("<5I", dxgi, 3, 0, 1, 0)
    return hdr + data


def dds_fourcc(fourcc, w, h, data):
    hdr = b"DDS " + struct.pack("<7I", 124, 0x1007, h, w, len(data), 0, 1) + b"\0" * 44
    hdr += struct.pack("<2I", 32, 4) + fourcc + b"\0" * 20 + struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    return hdr + data


@functools.lru_cache(maxsize=2)
def _pillow_bc_dxgi(dxgi):
    """Probe each valid block once. Only unsupported DXGI references select FourCC."""
    try:
        with Image.open(io.BytesIO(dds_dx10(dxgi, 4, 4, b"\0" * 16))) as im:
            im.convert("RGBA").tobytes()
    except NotImplementedError:
        return False
    return True


def pillow_bc(dxgi, w, h, data):
    fourcc = {74: b"DXT3", 77: b"DXT5"}.get(dxgi)
    blob = dds_fourcc(fourcc, w, h, data) if fourcc and not _pillow_bc_dxgi(dxgi) else dds_dx10(dxgi, w, h, data)
    with Image.open(io.BytesIO(blob)) as im:
        return im.convert("RGBA").tobytes()


def ref_bc1_rgb(data, w, h):
    px = bytearray(pillow_bc(71, w, h, data))
    for i in range(0, len(px), 4):
        if px[i + 3] == 0:
            px[i:i + 4] = b"\0\0\0\xff"
    return bytes(px)


def ref_bc4s(data, w, h):
    """Pillow has no BC4 SNORM: decode the block twice as BC5 SNORM and take red."""
    two = b"".join(data[i:i + 8] * 2 for i in range(0, len(data), 8))
    px = pillow_bc(84, w, h, two)
    return b"".join(bytes((px[i], px[i], px[i], 255)) for i in range(0, len(px), 4))


def ref_bc7(data, w, h):
    """Pillow, except for the reserved mode (first byte 0): the specification
    says such a block is all zero; Pillow returns opaque black."""
    px = bytearray(pillow_bc(98, w, h, data))
    nbx = (w + 3) // 4
    for i in range(0, len(data), 16):
        if data[i] == 0:
            bx, by = (i // 16) % nbx, (i // 16) // nbx
            for y in range(by * 4, min(h, by * 4 + 4)):
                for x in range(bx * 4, min(w, bx * 4 + 4)):
                    px[(y * w + x) * 4:(y * w + x) * 4 + 4] = b"\0\0\0\0"
    return bytes(px)


def ref_pvrtc_min(data, w, h, bpp):
    """Levels smaller than 16x8 (2 bpp) / 8x8 (4 bpp) are stored at that size (PVRTexLib decodes
    the stored size and keeps the top-left part)."""
    sw, sh = max(w, 16 if bpp == 2 else 8), max(h, 8)
    px = ref_pvrtc.decode_pvrtc(data, sw, sh, bpp)
    return b"".join(px[y * sw * 4:y * sw * 4 + w * 4] for y in range(h))


def _eac8(v, signed):
    return ((v + 1023) * 255 + 1023) // 2046 if signed else (v * 255 + 1023) // 2047


def ref_r11(data, w, h, signed):
    out = bytearray()
    for v in ref_etc.decode_eac_r11(data, w, h, signed):
        g = _eac8(v, signed)
        out += bytes((g, g, g, 255))
    return bytes(out)


def ref_rg11(data, w, h, signed):
    out = bytearray()
    for r, g in ref_etc.decode_eac_rg11(data, w, h, signed):
        out += bytes((_eac8(r, signed), _eac8(g, signed), 128 if signed else 0, 255))
    return bytes(out)


# name: (block w, block h, bytes, reference(data, w, h))
BLOCKS = {
    "bc1": (4, 4, 8, lambda d, w, h: pillow_bc(71, w, h, d)),
    "bc1rgb": (4, 4, 8, ref_bc1_rgb),
    "bc2": (4, 4, 16, lambda d, w, h: pillow_bc(74, w, h, d)),
    "bc3": (4, 4, 16, lambda d, w, h: pillow_bc(77, w, h, d)),
    "bc4u": (4, 4, 8, lambda d, w, h: pillow_bc(80, w, h, d)),
    "bc4s": (4, 4, 8, lambda d, w, h: ref_bc4s(d, w, h)),
    "bc5u": (4, 4, 16, lambda d, w, h: pillow_bc(83, w, h, d)),
    "bc5s": (4, 4, 16, lambda d, w, h: pillow_bc(84, w, h, d)),
    "bc6hu": (4, 4, 16, lambda d, w, h: pillow_bc(95, w, h, d)),
    "bc6hs": (4, 4, 16, lambda d, w, h: pillow_bc(96, w, h, d)),
    "bc7": (4, 4, 16, lambda d, w, h: ref_bc7(d, w, h)),
    "etc1": (4, 4, 8, ref_etc.decode_etc1),
    "etc2rgb": (4, 4, 8, ref_etc.decode_etc2_rgb),
    "etc2a1": (4, 4, 8, ref_etc.decode_etc2_rgba1),
    "etc2rgba": (4, 4, 16, ref_etc.decode_etc2_rgba8),
    "r11u": (4, 4, 8, lambda d, w, h: ref_r11(d, w, h, False)),
    "r11s": (4, 4, 8, lambda d, w, h: ref_r11(d, w, h, True)),
    "rg11u": (4, 4, 16, lambda d, w, h: ref_rg11(d, w, h, False)),
    "rg11s": (4, 4, 16, lambda d, w, h: ref_rg11(d, w, h, True)),
    "pvrtc2": (8, 4, 8, lambda d, w, h: ref_pvrtc_min(d, w, h, 2)),
    "pvrtc4": (4, 4, 8, lambda d, w, h: ref_pvrtc_min(d, w, h, 4)),
}
ASTC_FOOTPRINTS = [(4, 4), (5, 4), (5, 5), (6, 5), (6, 6), (8, 5), (8, 6), (8, 8), (10, 5), (10, 6), (10, 8), (10, 10), (12, 10), (12, 12)]
for _bw, _bh in ASTC_FOOTPRINTS:
    BLOCKS["astc%dx%d" % (_bw, _bh)] = (_bw, _bh, 16, (lambda bw, bh: lambda d, w, h: ref_astc.decode_astc(d, w, h, bw, bh, False))(_bw, _bh))
    BLOCKS["astc%dx%ds" % (_bw, _bh)] = (_bw, _bh, 16, (lambda bw, bh: lambda d, w, h: ref_astc.decode_astc(d, w, h, bw, bh, True))(_bw, _bh))

_block_cache = {}


def block_count(fmt, w, h):
    bw, bh, nb, _ = BLOCKS[fmt]
    if fmt.startswith("pvrtc"):
        return (max(w, 2 * bw) // bw) * (max(h, 8) // 4)
    return ((w + bw - 1) // bw) * ((h + bh - 1) // bh)


def block_data(fmt, w, h, seed=1):
    """Random (for ASTC: mostly valid) block data for a w x h level and its reference pixels."""
    key = (fmt, w, h, seed)
    if key in _block_cache:
        return _block_cache[key]
    rng = random.Random("%s/%d/%d/%d" % key)
    bw, bh, nb, ref = BLOCKS[fmt]
    n = block_count(fmt, w, h)
    out = bytearray()
    for i in range(n):
        if fmt.startswith("astc"):
            k = rng.random()
            if k < 0.9:
                blk = ref_astc.random_valid_block(rng, bw, bh)
            else:
                blk = rng.randbytes(16)  # mostly illegal: error colour
        else:
            blk = bytearray(rng.randbytes(nb))
            if fmt == "bc7":  # all eight modes and the reserved one
                m = rng.randrange(9)
                blk[0] = 0 if m == 8 else ((blk[0] << (m + 1)) | (1 << m)) & 255
            elif fmt == "bc6hs":
                # Pillow does not sign-extend transformed endpoints that wrap below zero (DirectXTex and the
                # format description do), so the signed fixture keeps to the modes without that step: the
                # two untransformed ones, 16:4 and the reserved ones.  The other modes share their bit
                # layouts with the unsigned fixture, which covers all of them.
                blk[0] = (blk[0] & 0xE0) | rng.choice((0x03, 0x1E, 0x0F, 0x13, 0x17, 0x1B, 0x1F))
            elif fmt == "etc1" and not ref_etc.is_etc1_valid_block(bytes(blk)):
                blk[3] &= ~2 & 255  # individual mode instead of an overflowing differential block
            elif fmt in ("bc1", "bc1rgb", "bc3", "bc4u", "bc4s", "bc5u", "bc5s", "etc2rgba", "r11u", "r11s") and i % 7 == 0:
                blk[0], blk[1] = blk[1], blk[0]  # more of the other endpoint order
            blk = bytes(blk)
        out += blk
    out = bytes(out)
    exp = ref(out, w, h)
    _block_cache[key] = (out, exp)
    return out, exp


def crop(px, w, h, cw, ch):
    return b"".join(px[y * w * 4:y * w * 4 + cw * 4] for y in range(ch))


# ---------------------------------------------------------------------------
# KTX 1
# ---------------------------------------------------------------------------

KTX1_MAGIC = b"\xABKTX 11\xBB\r\n\x1A\n"
KTX1_BLOCKS = {"bc1rgb": 0x83F0, "bc1": 0x83F1, "bc2": 0x83F2, "bc3": 0x83F3, "bc4u": 0x8DBB, "bc4s": 0x8DBC, "bc5u": 0x8DBD, "bc5s": 0x8DBE,
               "bc7": 0x8E8C, "bc6hs": 0x8E8E, "bc6hu": 0x8E8F, "etc1": 0x8D64, "r11u": 0x9270, "r11s": 0x9271, "rg11u": 0x9272, "rg11s": 0x9273,
               "etc2rgb": 0x9274, "etc2a1": 0x9276, "etc2rgba": 0x9278, "pvrtc4": 0x8C02, "pvrtc2": 0x8C03}
for _i, (_bw, _bh) in enumerate(ASTC_FOOTPRINTS):
    KTX1_BLOCKS["astc%dx%d" % (_bw, _bh)] = 0x93B0 + _i
    KTX1_BLOCKS["astc%dx%ds" % (_bw, _bh)] = 0x93D0 + _i
# name: (glType, glFormat, layout)
KTX1_LAYOUTS = {
    "rgba8": (0x1401, 0x1908, chan("rgba")), "rgb8": (0x1401, 0x1907, chan("rgb")), "bgra8": (0x1401, 0x80E1, chan("bgra")),
    "bgr8": (0x1401, 0x80E0, chan("bgr")), "l8": (0x1401, 0x1909, chan("l")), "la8": (0x1401, 0x190A, chan("la")), "a8": (0x1401, 0x1906, chan("a")),
    "r8": (0x1401, 0x1903, chan("l")), "rg8": (0x1401, 0x8227, chan("rg")), "rgba16": (0x1403, 0x1908, chan("rgba", 2)),
    "rgb16": (0x1403, 0x1907, chan("rgb", 2)), "rgba16f": (0x140B, 0x1908, chan("rgba", 2, "half")), "rgb32f": (0x1406, 0x1907, chan("rgb", 4, "float")),
    "rgba32f": (0x1406, 0x1908, chan("rgba", 4, "float")), "rgba8s": (0x1400, 0x1908, chan("rgba", 1, "snorm")),
    "rgb565": (0x8363, 0x1907, packed(2, (11, 5), (5, 6), (0, 5))), "rgba4444": (0x8033, 0x1908, packed(2, (12, 4), (8, 4), (4, 4), (0, 4))),
    "rgba5551": (0x8034, 0x1908, packed(2, (11, 5), (6, 5), (1, 5), (0, 1))),
    "rgb10a2": (0x8368, 0x1908, packed(4, (0, 10), (10, 10), (20, 10), (30, 2))),
}


def ktx1(gl_type, type_size, gl_format, internal, w, h, images, faces=1, elems=0, depth=0, mips=1, be=False, kv=b"", extra_levels=b""):
    e = ">" if be else "<"
    hdr = KTX1_MAGIC + struct.pack(e + "13I", 0x04030201, gl_type, type_size, gl_format, internal, gl_format or internal, w, h, depth, elems, faces, mips,
                                   len(kv))
    cube = faces == 6 and elems == 0
    body = bytearray()
    if cube:
        body += struct.pack(e + "I", len(images[0]))
        for im in images:
            body += im + b"\0" * (-len(im) % 4)
    else:
        blob = b"".join(images)
        body += struct.pack(e + "I", len(blob)) + blob + b"\0" * (-len(blob) % 4)
    return hdr + kv + bytes(body) + extra_levels


def be_layout(lay):
    lay = dict(lay)
    lay["be"] = True
    return lay


def fixtures_ktx():
    for fmt, code in KTX1_BLOCKS.items():
        w, h = (32, 16) if fmt.startswith("pvrtc") else (22, 13)
        data, exp = block_data(fmt, w, h)
        add("ktx_" + fmt, "ktx", ktx1(0, 1, 0, code, w, h, [data], mips=1), w, h, exp)
    src = source(19, 11)
    for name, (gl_type, gl_format, lay) in KTX1_LAYOUTS.items():
        data, exp = layout_encode(lay, src, 19, 11, 4)
        ts = lay.get("es", lay["bytes"]) if lay["type"] == "chan" else lay["bytes"]
        add("ktx_" + name, "ktx", ktx1(gl_type, ts, gl_format, 0x8058, 19, 11, [data]), 19, 11, exp)
    # big-endian files
    for name in ("rgba16", "rgb565", "rgba16f", "rgb32f", "rgba8"):
        gl_type, gl_format, lay = KTX1_LAYOUTS[name]
        data, exp = layout_encode(be_layout(lay), src, 19, 11, 4)
        add("ktx_be_" + name, "ktx", ktx1(gl_type, 2, gl_format, 0x8058, 19, 11, [data], be=True), 19, 11, exp)
    data, exp = block_data("bc3", 22, 13)
    add("ktx_be_bc3", "ktx", ktx1(0, 1, 0, 0x83F3, 22, 13, [data], be=True), 22, 13, exp)
    # key/value data, two mip levels (the second is ignored)
    kv = struct.pack("<I", 27) + b"KTXorientation\0S=r,T=d,R=i\0" + b"\0"
    add("ktx_kv_mips", "ktx", ktx1(0, 1, 0, 0x83F1, 22, 13, [block_data("bc1", 22, 13)[0]], mips=2, kv=kv,
                                   extra_levels=struct.pack("<I", 48) + block_data("bc1", 11, 6)[0]), 22, 13, block_data("bc1", 22, 13)[1])
    # cube map (6 faces, each padded to 4 bytes) and a 3-element array: every frame
    faces = [layout_encode(chan("rgb"), source(5, 5)[::-1] if i & 1 else source(5, 5), 5, 5, 4) for i in range(6)]
    for i in range(6):
        add("ktx_cube_face%d" % i, "ktx", ktx1(0x1401, 1, 0x1907, 0x8051, 5, 5, [f[0] for f in faces], faces=6), 5, 5, faces[i][1], frame=i)
    layers = [block_data("etc2rgba", 12, 9, seed=s) for s in (1, 2, 3)]
    for i in range(3):
        add("ktx_array_%d" % i, "ktx", ktx1(0, 1, 0, 0x9278, 12, 9, [x[0] for x in layers], elems=3), 12, 9, layers[i][1], frame=i)


# ---------------------------------------------------------------------------
# KTX 2
# ---------------------------------------------------------------------------

KTX2_MAGIC = b"\xABKTX 20\xBB\r\n\x1A\n"
KTX2_BLOCKS = {"bc1rgb": 131, "bc1": 133, "bc2": 135, "bc3": 137, "bc4u": 139, "bc4s": 140, "bc5u": 141, "bc5s": 142, "bc6hu": 143, "bc6hs": 144,
               "bc7": 145, "etc2rgb": 147, "etc2a1": 149, "etc2rgba": 151, "r11u": 153, "r11s": 154, "rg11u": 155, "rg11s": 156,
               "pvrtc2": 1000054000, "pvrtc4": 1000054001}
for _i, (_bw, _bh) in enumerate(ASTC_FOOTPRINTS):
    KTX2_BLOCKS["astc%dx%d" % (_bw, _bh)] = 157 + 2 * _i
    KTX2_BLOCKS["astc%dx%ds" % (_bw, _bh)] = 158 + 2 * _i
KTX2_LAYOUTS = {
    "rg4": (1, packed(1, (4, 4), (0, 4))), "rgba4": (2, packed(2, (12, 4), (8, 4), (4, 4), (0, 4))), "bgra4": (3, packed(2, (4, 4), (8, 4), (12, 4), (0, 4))),
    "r5g6b5": (4, packed(2, (11, 5), (5, 6), (0, 5))), "b5g6r5": (5, packed(2, (0, 5), (5, 6), (11, 5))),
    "rgb5a1": (6, packed(2, (11, 5), (6, 5), (1, 5), (0, 1))), "bgr5a1": (7, packed(2, (1, 5), (6, 5), (11, 5), (0, 1))),
    "a1rgb5": (8, packed(2, (10, 5), (5, 5), (0, 5), (15, 1))), "r8": (9, chan("l")), "r8s": (10, chan("l", 1, "snorm")), "rg8": (16, chan("rg")),
    "rgb8": (23, chan("rgb")), "bgr8": (30, chan("bgr")), "rgba8": (37, chan("rgba")), "rgba8srgb": (43, chan("rgba")), "rgba8s": (38, chan("rgba", 1, "snorm")),
    "bgra8": (44, chan("bgra")), "abgr8pack": (51, chan("rgba")), "a2rgb10": (58, packed(4, (20, 10), (10, 10), (0, 10), (30, 2))),
    "a2bgr10": (64, packed(4, (0, 10), (10, 10), (20, 10), (30, 2))), "r16": (70, chan("l", 2)), "r16f": (76, chan("l", 2, "half")),
    "rg16": (77, chan("rg", 2)), "rg16f": (83, chan("rg", 2, "half")), "rgb16": (84, chan("rgb", 2)), "rgb16f": (90, chan("rgb", 2, "half")),
    "rgba16": (91, chan("rgba", 2)), "rgba16f": (97, chan("rgba", 2, "half")), "r32f": (100, chan("l", 4, "float")), "rg32f": (103, chan("rg", 4, "float")),
    "rgb32f": (106, chan("rgb", 4, "float")), "rgba32f": (109, chan("rgba", 4, "float")),
}


def ktx2(vk, w, h, level0, layers=0, faces=1, depth=0, scheme=0, small=b"\x11" * 24, kv=b""):
    """Two levels: the small one is stored first, as the specification orders them."""
    raw = level0
    if scheme == 2:
        import zstandard
        level0 = zstandard.ZstdCompressor(level=5).compress(raw)
    elif scheme == 3:
        level0 = zlib.compress(raw, 6)
    # data format descriptor: total size, then one basic block without samples (the codec goes by vkFormat)
    dfd = struct.pack("<I", 28) + struct.pack("<IHHBBBB", 0, 2, 24, 1, 1, 1, 0) + bytes(12)
    index_at = 80
    dfd_at = index_at + 2 * 24
    kv_at = dfd_at + len(dfd)
    kv = kv + b"\0" * (-len(kv) % 4)
    at = kv_at + len(kv)
    at += -at % 8
    small_at = at
    big_at = small_at + len(small)
    big_at += -big_at % 8
    hdr = KTX2_MAGIC + struct.pack("<9I", vk, 1, w, h, depth, layers, faces, 2, scheme)
    hdr += struct.pack("<4I2Q", dfd_at, len(dfd), kv_at if kv else 0, len(kv), 0, 0)
    index = struct.pack("<3Q", big_at, len(level0), len(raw)) + struct.pack("<3Q", small_at, len(small), len(small))
    out = hdr + index + dfd + kv
    out += b"\0" * (small_at - len(out)) + small
    out += b"\0" * (big_at - len(out)) + level0
    return out


def fixtures_ktx2():
    for fmt, code in KTX2_BLOCKS.items():
        w, h = (16, 32) if fmt.startswith("pvrtc") else (21, 14)
        data, exp = block_data(fmt, w, h)
        add("ktx2_" + fmt, "ktx2", ktx2(code, w, h, data), w, h, exp)
    src = source(17, 9)
    for name, (code, lay) in KTX2_LAYOUTS.items():
        data, exp = layout_encode(lay, src, 17, 9)
        add("ktx2_" + name, "ktx2", ktx2(code, 17, 9, data), 17, 9, exp)
    kv = struct.pack("<I", 23) + b"KTXwriter\0oracle test\0\0" + b"\0"
    for scheme, tag in ((2, "zstd"), (3, "zlib")):
        data, exp = block_data("bc7", 40, 28)
        add("ktx2_%s_bc7" % tag, "ktx2", ktx2(145, 40, 28, data, scheme=scheme, kv=kv), 40, 28, exp)
        data, exp = layout_encode(chan("rgba"), source(33, 20), 33, 20)
        add("ktx2_%s_rgba8" % tag, "ktx2", ktx2(37, 33, 20, data, scheme=scheme), 33, 20, exp)
    faces = [block_data("astc6x6", 20, 20, seed=s) for s in range(6)]
    for i in range(6):
        add("ktx2_cube_face%d" % i, "ktx2", ktx2(165, 20, 20, b"".join(f[0] for f in faces), faces=6), 20, 20, faces[i][1], frame=i)
        add("ktx2_cube_zstd_face%d" % i, "ktx2", ktx2(165, 20, 20, b"".join(f[0] for f in faces), faces=6, scheme=2), 20, 20, faces[i][1], frame=i)
    layers = [layout_encode(chan("rgb"), source(7, 5)[::-1] if i else source(7, 5), 7, 5) for i in range(2)]
    for i in range(2):
        add("ktx2_layers_%d" % i, "ktx2", ktx2(23, 7, 5, b"".join(x[0] for x in layers), layers=2), 7, 5, layers[i][1], frame=i)


# ---------------------------------------------------------------------------
# PKM and .astc
# ---------------------------------------------------------------------------

def fixtures_pkm():
    types = {"etc1": (b"10", 0), "etc2rgb": (b"20", 1), "etc2rgba": (b"20", 3), "etc2a1": (b"20", 4), "r11u": (b"20", 5), "rg11u": (b"20", 6),
             "r11s": (b"20", 7), "rg11s": (b"20", 8)}
    for fmt, (ver, code) in types.items():
        for w, h in ((24, 16), (21, 13), (3, 2)):
            pw, ph = (w + 3) & ~3, (h + 3) & ~3
            data, exp = block_data(fmt, pw, ph, seed=w)
            hdr = b"PKM " + ver + struct.pack(">5H", code, pw, ph, w, h)
            add("pkm_%s_%dx%d" % (fmt, w, h), "pkm", hdr + data, w, h, crop(exp, pw, ph, w, h))
    # sRGB type codes of ETC2 (9, 10, 11) decode like 1, 3, 4
    for fmt, code in (("etc2rgb", 9), ("etc2rgba", 10), ("etc2a1", 11)):
        data, exp = block_data(fmt, 16, 12)
        add("pkm_%s_srgb" % fmt, "pkm", b"PKM 20" + struct.pack(">5H", code, 16, 12, 16, 12) + data, 16, 12, exp)


def u24(v):
    return struct.pack("<I", v)[:3]


def fixtures_astc():
    for bw, bh in ASTC_FOOTPRINTS:
        for w, h, seed in ((37, 29, 1), (bw, bh, 2), (64, 48, 3)):
            data, exp = block_data("astc%dx%d" % (bw, bh), w, h, seed=seed)
            hdr = b"\x13\xAB\xA1\x5C" + bytes((bw, bh, 1)) + u24(w) + u24(h) + u24(1)
            add("astc_%dx%d_%dx%d" % (bw, bh, w, h), "astc", hdr + data, w, h, exp)


# ---------------------------------------------------------------------------
# PowerVR (v3 and legacy v2)
# ---------------------------------------------------------------------------

def pvr3(fmt, w, h, data, color_space=0, channel_type=0, depth=1, surfaces=1, faces=1, mips=1, meta=b"", flags=0):
    if isinstance(fmt, int):
        pf = struct.pack("<II", fmt, 0)
    else:  # (names, bits)
        names, bits = fmt
        pf = names.encode().ljust(4, b"\0") + bytes(bits).ljust(4, b"\0")
    return struct.pack("<II", 0x03525650, flags) + pf + struct.pack("<9I", color_space, channel_type, h, w, depth, surfaces, faces, mips, len(meta)) + meta + data


def pvr2(ptype, w, h, data, mips=0, flags=0, surfaces=1):
    return struct.pack("<11I", 52, h, w, mips, ptype | flags, len(data), 32, 0, 0, 0, 0) + b"PVR!" + struct.pack("<I", surfaces) + data


def flip_px(px, w, h, fx, fy):
    rows = [px[y * w * 4:(y + 1) * w * 4] for y in range(h)]
    if fy:
        rows.reverse()
    if fx:
        rows = [b"".join(r[x * 4:x * 4 + 4] for x in range(w - 1, -1, -1)) for r in rows]
    return b"".join(rows)


def fixtures_pvr():
    enum = {"pvrtc2": (0, 0), "pvrtc4": (3, 0), "etc1": (6, 0), "bc1": (7, 0), "bc2": (9, 0), "bc3": (11, 0), "bc4u": (12, 0), "bc4s": (12, 1),
            "bc5u": (13, 0), "bc5s": (13, 1), "bc6hu": (14, 13), "bc6hs": (14, 12), "bc7": (15, 0), "etc2rgb": (22, 0), "etc2rgba": (23, 0),
            "etc2a1": (24, 0), "r11u": (25, 0), "r11s": (25, 1), "rg11u": (26, 0), "rg11s": (26, 1)}
    for i, (bw, bh) in enumerate(ASTC_FOOTPRINTS):
        enum["astc%dx%d" % (bw, bh)] = (27 + i, 0)
    for fmt, (code, ct) in enum.items():
        w, h = (64, 32) if fmt.startswith("pvrtc") else (26, 15)
        data, exp = block_data(fmt, w, h, seed=2)
        add("pvr3_" + fmt, "pvr", pvr3(code, w, h, data, channel_type=ct), w, h, exp)
    for code, fmt in ((1, "pvrtc2"), (2, "pvrtc4"), (8, "bc2"), (10, "bc3")):  # RGBA / RGB twins, premultiplied DXT2 / DXT4
        w, h = (16, 16) if fmt.startswith("pvrtc") else (20, 12)
        data, exp = block_data(fmt, w, h, seed=3)
        add("pvr3_enum%d" % code, "pvr", pvr3(code, w, h, data), w, h, exp)
    for w, h in ((8, 8), (4, 4), (16, 8), (8, 32), (128, 64)):  # PVRTC sizes, including levels below the minimum
        for fmt, code in (("pvrtc2", 1), ("pvrtc4", 3)):
            data, exp = block_data(fmt, w, h, seed=4)
            add("pvr3_%s_%dx%d" % (fmt, w, h), "pvr", pvr3(code, w, h, data), w, h, exp)
    data, exp = block_data("astc6x6s", 26, 15)
    add("pvr3_astc6x6_srgb", "pvr", pvr3(31, 26, 15, data, color_space=1), 26, 15, exp)

    src = source(23, 14)
    chans = {
        "rgba8888": (("rgba", (8, 8, 8, 8)), 0, chan("rgba")), "bgra8888": (("bgra", (8, 8, 8, 8)), 0, chan("bgra")),
        "rgb888": (("rgb", (8, 8, 8)), 0, chan("rgb")), "bgr888": (("bgr", (8, 8, 8)), 0, chan("bgr")), "l8": (("l", (8,)), 0, chan("l")),
        "i8": (("i", (8,)), 0, chan("l")), "la88": (("la", (8, 8)), 0, chan("la")), "a8": (("a", (8,)), 0, chan("a")), "r8": (("r", (8,)), 0, chan("r")),
        "rg88": (("rg", (8, 8)), 0, chan("rg")), "rgba8888s": (("rgba", (8, 8, 8, 8)), 1, chan("rgba", 1, "snorm")),
        "rgba16": (("rgba", (16, 16, 16, 16)), 4, chan("rgba", 2)), "rgb16": (("rgb", (16, 16, 16)), 4, chan("rgb", 2)),
        "rgba16f": (("rgba", (16, 16, 16, 16)), 12, chan("rgba", 2, "half")), "rgba32f": (("rgba", (32, 32, 32, 32)), 12, chan("rgba", 4, "float")),
        "rgb32f": (("rgb", (32, 32, 32)), 12, chan("rgb", 4, "float")), "r32f": (("r", (32,)), 12, chan("r", 4, "float")),
        "rgb565": (("rgb", (5, 6, 5)), 4, packed(2, (11, 5), (5, 6), (0, 5))), "rgba4444": (("rgba", (4, 4, 4, 4)), 4, packed(2, (12, 4), (8, 4), (4, 4), (0, 4))),
        "rgba5551": (("rgba", (5, 5, 5, 1)), 4, packed(2, (11, 5), (6, 5), (1, 5), (0, 1))),
        "argb1555": (("argb", (1, 5, 5, 5)), 4, packed(2, (10, 5), (5, 5), (0, 5), (15, 1))),
        "argb4444": (("argb", (4, 4, 4, 4)), 4, packed(2, (8, 4), (4, 4), (0, 4), (12, 4))),
        "abgr2101010": (("abgr", (2, 10, 10, 10)), 10, packed(4, (0, 10), (10, 10), (20, 10), (30, 2))),
        "xrgb1555": (("xrgb", (1, 5, 5, 5)), 4, packed(2, (10, 5), (5, 5), (0, 5))),
    }
    for name, (fmt, ct, lay) in chans.items():
        data, exp = layout_encode(lay, src, 23, 14)
        add("pvr3_" + name, "pvr", pvr3(fmt, 23, 14, data, channel_type=ct), 23, 14, exp)
    # metadata: orientation (key 3) after another block; mip levels after the top level are ignored
    data, exp = layout_encode(chan("rgba"), src, 23, 14)
    for fx, fy in ((0, 1), (1, 0), (1, 1)):
        meta = struct.pack("<III", 0x03525650, 0, 4) + b"abcd" + struct.pack("<III", 0x03525650, 3, 3) + bytes((fx, fy, 0)) + b"\0"
        add("pvr3_orient_%d%d" % (fx, fy), "pvr", pvr3(("rgba", (8, 8, 8, 8)), 23, 14, data + b"\x55" * 600, meta=meta, mips=2), 23, 14,
            flip_px(exp, 23, 14, fx, fy))
    # 2 surfaces x 6 faces, and 3 depth slices
    parts = [block_data("etc2rgba", 16, 16, seed=10 + i) for i in range(12)]
    blob = pvr3(23, 16, 16, b"".join(p[0] for p in parts), surfaces=2, faces=6)
    for i in (0, 1, 5, 6, 11):
        add("pvr3_cube_array_%d" % i, "pvr", blob, 16, 16, parts[i][1], frame=i)
    parts = [layout_encode(chan("rgb"), source(9, 6)[::-1] if i & 1 else source(9, 6), 9, 6) for i in range(3)]
    for i in range(3):
        add("pvr3_depth_%d" % i, "pvr", pvr3(("rgb", (8, 8, 8)), 9, 6, b"".join(p[0] for p in parts), depth=3), 9, 6, parts[i][1], frame=i)

    # legacy version 2
    v2_blocks = {0x0C: "pvrtc2", 0x0D: "pvrtc4", 0x18: "pvrtc2", 0x19: "pvrtc4", 0x20: "bc1", 0x21: "bc2", 0x22: "bc2", 0x23: "bc3", 0x24: "bc3", 0x36: "etc1"}
    for code, fmt in v2_blocks.items():
        w, h = (32, 32) if fmt.startswith("pvrtc") else (20, 12)
        data, exp = block_data(fmt, w, h, seed=5)
        add("pvr2_%02x_%s" % (code, fmt), "pvr", pvr2(code, w, h, data), w, h, exp)
    v2_layouts = {
        0x00: packed(2, (8, 4), (4, 4), (0, 4), (12, 4)), 0x01: packed(2, (10, 5), (5, 5), (0, 5), (15, 1)), 0x02: packed(2, (11, 5), (5, 6), (0, 5)),
        0x03: packed(2, (10, 5), (5, 5), (0, 5)), 0x04: chan("bgr"), 0x05: chan("bgra"), 0x07: chan("l"), 0x08: chan("la"),
        0x10: packed(2, (12, 4), (8, 4), (4, 4), (0, 4)), 0x11: packed(2, (11, 5), (6, 5), (1, 5), (0, 1)), 0x12: chan("rgba"),
        0x13: packed(2, (11, 5), (5, 6), (0, 5)), 0x14: packed(2, (10, 5), (5, 5), (0, 5)), 0x15: chan("rgb"), 0x16: chan("l"), 0x17: chan("la"),
        0x1A: chan("bgra"), 0x1B: chan("a"), 0x2F: chan("rgba", 2), 0x32: chan("rgba", 2, "half"), 0x35: chan("rgba", 4, "float"),
    }
    for code, lay in v2_layouts.items():
        data, exp = layout_encode(lay, src, 23, 14)
        add("pvr2_%02x" % code, "pvr", pvr2(code, 23, 14, data), 23, 14, exp)
    data, exp = layout_encode(chan("rgba"), src, 23, 14)
    add("pvr2_flipped", "pvr", pvr2(0x12, 23, 14, data, flags=0x10000), 23, 14, flip_px(exp, 23, 14, 0, 1))
    # cube map with one extra mip level per face
    faces = [block_data("bc1", 16, 16, seed=20 + i) for i in range(6)]
    blob = pvr2(0x20, 16, 16, b"".join(f[0] + b"\xEE" * 32 for f in faces), mips=1, flags=0x1000 | 0x100)
    for i in (0, 3, 5):
        add("pvr2_cube_%d" % i, "pvr", blob, 16, 16, faces[i][1], frame=i)


# ---------------------------------------------------------------------------
# Valve VTF
# ---------------------------------------------------------------------------

VTF_FORMATS = {
    0: chan("rgba"), 1: chan("abgr"), 2: chan("rgb"), 3: chan("bgr"), 4: packed(2, (0, 5), (5, 6), (11, 5)), 5: chan("l"), 6: chan("la"), 8: chan("a"),
    9: chan("rgb"), 10: chan("bgr"), 11: chan("argb"), 12: chan("bgra"), 13: "bc1rgb", 14: "bc2", 15: "bc3", 16: chan("bgrx"),
    17: packed(2, (11, 5), (5, 6), (0, 5)), 18: packed(2, (10, 5), (5, 5), (0, 5)), 19: packed(2, (8, 4), (4, 4), (0, 4), (12, 4)), 20: "bc1",
    21: packed(2, (10, 5), (5, 5), (0, 5), (15, 1)), 22: chan("rg"), 23: chan("rgba"), 24: chan("rgba", 2, "half"), 25: chan("rgba", 2), 26: chan("rgbx"),
    27: chan("l", 4, "float"), 28: chan("rgb", 4, "float"), 29: chan("rgba", 4, "float"), 37: "bc5u", 38: "bc4u",
}


def vtf_level(fmt, w, h, seed, src=None):
    lay = VTF_FORMATS[fmt]
    if isinstance(lay, str):
        return block_data(lay, w, h, seed=seed)
    if src is None:
        src = source(w, h)
        if seed & 1:
            src = src[::-1]
            src = b"".join(src[i:i + 4][::-1] for i in range(0, len(src), 4))
    data, exp = layout_encode(lay, src, w, h)
    if fmt in (9, 10):  # pure blue is the transparent colour
        e = bytearray(exp)
        for i in range(0, len(e), 4):
            if e[i:i + 3] == b"\0\0\xff":
                e[i + 3] = 0
        exp = bytes(e)
    return data, exp


def vtf_size(fmt, w, h):
    lay = VTF_FORMATS[fmt]
    if isinstance(lay, str):
        return block_count(lay, w, h) * BLOCKS[lay][2]
    return w * h * lay["bytes"]


def vtf(minor, fmt, w, h, tops, frames=1, faces=1, depth=1, mips=1, flags=0, first_frame=0, thumb=True, extra_resource=False):
    """tops: the stored bytes of the largest level of every frame / face / slice, in file order."""
    low = random.Random(7).randbytes(128) if thumb else b""  # 16x16 DXT1
    body = bytearray()
    for m in range(mips - 1, 0, -1):
        mw, mh, md = max(1, w >> m), max(1, h >> m), max(1, depth >> m)
        body += bytes([0x40 + m]) * (vtf_size(fmt, mw, mh) * frames * faces * md)
    body += b"".join(tops)
    hdr = bytearray(b"VTF\0" + struct.pack("<3I", 7, minor, 0) + struct.pack("<HHIHH", w, h, flags, frames, first_frame) + bytes(4) +
                    struct.pack("<3f", 0.5, 0.5, 0.5) + bytes(4) + struct.pack("<f", 1.0) + struct.pack("<iB", fmt, mips) +
                    struct.pack("<iBB", 13 if thumb else -1, 16 if thumb else 0, 16 if thumb else 0))
    if minor >= 2:
        hdr += struct.pack("<H", depth)
    if minor >= 3:
        hdr += bytes(3)
        res = []
        size = 80 + 8 * (2 + (1 if extra_resource else 0)) if thumb else 80 + 8 * (1 + (1 if extra_resource else 0))
        if extra_resource:
            res.append(b"CRC\x02" + struct.pack("<I", 0x12345678))
        pad = b"\x99" * 24  # resources need not follow the header directly
        at = size + len(pad)
        if thumb:
            res.append(b"\x01\0\0\0" + struct.pack("<I", at))
            at += len(low)
        res.append(b"\x30\0\0\0" + struct.pack("<I", at))
        hdr += struct.pack("<I", len(res)) + bytes(8) + b"".join(res)
        assert len(hdr) == size
        struct.pack_into("<I", hdr, 12, size)
        return bytes(hdr) + pad + low + bytes(body)
    size = 80 if minor >= 2 else 64
    hdr += bytes(size - len(hdr))
    struct.pack_into("<I", hdr, 12, size)
    return bytes(hdr) + low + bytes(body)


def fixtures_vtf():
    src = bytearray(source(28, 20))
    for k in (0, 5, 77, 300, 559):
        src[k * 4:k * 4 + 4] = b"\0\0\xff\xff"
    src = bytes(src)
    for fmt in VTF_FORMATS:
        data, exp = vtf_level(fmt, 28, 20, 1, src)
        add("vtf_fmt%d" % fmt, "vtf", vtf(2, fmt, 28, 20, [data], mips=3), 28, 20, exp)
    for minor in (0, 1, 2, 3, 4, 5):
        data, exp = vtf_level(15, 32, 16, minor)
        add("vtf_7_%d" % minor, "vtf", vtf(minor, 15, 32, 16, [data], mips=6), 32, 16, exp)
    data, exp = vtf_level(0, 9, 5, 1)
    add("vtf_nothumb", "vtf", vtf(1, 0, 9, 5, [data], thumb=False), 9, 5, exp)
    add("vtf_73_nothumb_extra", "vtf", vtf(4, 0, 9, 5, [data], thumb=False, extra_resource=True, mips=2), 9, 5, exp)
    # animation: 3 frames
    tops = [vtf_level(13, 16, 16, s) for s in range(3)]
    blob = vtf(2, 13, 16, 16, [t[0] for t in tops], frames=3, mips=5, first_frame=0)
    for i in range(3):
        add("vtf_frames_%d" % i, "vtf", blob, 16, 16, tops[i][1], frame=i)
    # environment maps: 6 faces (7.5; 7.1 with first frame 0xFFFF) and 7 with the sphere map (7.1, first frame 0)
    for name, minor, first, faces in (("cube75", 5, 0, 6), ("cube71", 1, 0xFFFF, 6), ("cube71s", 1, 0, 7)):
        tops = [vtf_level(12, 8, 8, s) for s in range(faces * 2)]
        blob = vtf(minor, 12, 8, 8, [t[0] for t in tops], frames=2, faces=faces, mips=4, flags=0x4000, first_frame=first)
        for i in (0, 1, faces - 1, faces, 2 * faces - 1):
            add("vtf_%s_%d" % (name, i), "vtf", blob, 8, 8, tops[i][1], frame=i)
    # volume: 4 slices
    tops = [vtf_level(2, 8, 4, s) for s in range(4)]
    blob = vtf(2, 2, 8, 4, [t[0] for t in tops], depth=4, mips=3)
    for i in range(4):
        add("vtf_volume_%d" % i, "vtf", blob, 8, 4, tops[i][1], frame=i)


# ---------------------------------------------------------------------------
# GameCube / Wii tiles (TPL, GVR)
# ---------------------------------------------------------------------------

GX_TILES = {0: (8, 8, 32), 1: (8, 4, 32), 2: (8, 4, 32), 3: (4, 4, 32), 4: (4, 4, 32), 5: (4, 4, 32), 6: (4, 4, 64), 8: (8, 8, 32), 9: (8, 4, 32),
            10: (4, 4, 32), 14: (8, 8, 32)}
GX_NAMES = {0: "i4", 1: "i8", 2: "ia4", 3: "ia8", 4: "rgb565", 5: "rgb5a3", 6: "rgba8", 8: "ci4", 9: "ci8", 10: "ci14x2", 14: "cmpr"}


def rep(v, bits):
    """n-bit value to 8 bits by bit replication."""
    out, have = 0, 0
    while have < 8:
        out = (out << bits) | v
        have += bits
    return out >> (have - 8)


def gx_565(v):
    return (rep(v >> 11, 5), rep((v >> 5) & 63, 6), rep(v & 31, 5), 255)


def gx_5a3(v):
    if v & 0x8000:
        return (rep((v >> 10) & 31, 5), rep((v >> 5) & 31, 5), rep(v & 31, 5), 255)
    return (rep((v >> 8) & 15, 4), rep((v >> 4) & 15, 4), rep(v & 15, 4), rep(v >> 12, 3))


def gx_pal_color(pf, v):
    if pf == 0:
        return (v & 255, v & 255, v & 255, v >> 8)
    return gx_565(v) if pf == 1 else gx_5a3(v)


def gx_cmpr_block(b):
    """One 8-byte sub-block: 16 colours (GameCube rules: 3/8 - 5/8 blend, the average and a transparent average)."""
    c0, c1 = struct.unpack(">HH", b[:4])
    a, c = gx_565(c0), gx_565(c1)
    if c0 > c1:
        cols = [a, c, tuple((c[k] * 3 + a[k] * 5) >> 3 for k in range(3)) + (255,), tuple((a[k] * 3 + c[k] * 5) >> 3 for k in range(3)) + (255,)]
    else:
        avg = tuple((a[k] + c[k]) // 2 for k in range(3))
        cols = [a, c, avg + (255,), avg + (0,)]
    return [cols[(b[4 + i // 4] >> (6 - 2 * (i % 4))) & 3] for i in range(16)]


def gx_encode(fmt, w, h, rng, src=None, pal=None, pal_format=0):
    """Returns (tile data, expected RGBA).  Direct formats quantise the source; index formats and CMPR are random."""
    tw, th, tb = GX_TILES[fmt]
    if src is None:
        src = source(w, h)
    out = bytearray()
    exp = bytearray(w * h * 4)

    def put(x, y, c):
        if x < w and y < h:
            exp[(y * w + x) * 4:(y * w + x) * 4 + 4] = bytes(c)

    def px(x, y):
        return src[(y * w + x) * 4:(y * w + x) * 4 + 4] if x < w and y < h else b"\0\0\0\0"

    for ty in range(0, h, th):
        for tx in range(0, w, tw):
            tile = bytearray()
            if fmt == 14:
                for sb in range(4):
                    blk = bytearray(rng.randbytes(8))
                    if (sb + tx) % 3 == 0 and blk[0:2] > blk[2:4]:
                        blk[0:2], blk[2:4] = blk[2:4], blk[0:2]
                    cols = gx_cmpr_block(blk)
                    for i in range(16):
                        put(tx + (sb & 1) * 4 + i % 4, ty + (sb >> 1) * 4 + i // 4, cols[i])
                    tile += blk
            elif fmt == 6:
                ar, gb = bytearray(), bytearray()
                for i in range(16):
                    p = px(tx + i % 4, ty + i // 4)
                    ar += bytes((p[3], p[0]))
                    gb += bytes((p[1], p[2]))
                    put(tx + i % 4, ty + i // 4, p)
                tile = ar + gb
            else:
                nib = []
                for i in range(tw * th):
                    x, y = tx + i % tw, ty + i // tw
                    p = px(x, y)
                    if fmt == 0:
                        v = (p[0] * 15 + 127) // 255
                        nib.append(v)
                        put(x, y, (v * 17, v * 17, v * 17, 255))
                    elif fmt == 1:
                        tile.append(p[0])
                        put(x, y, (p[0], p[0], p[0], 255))
                    elif fmt == 2:
                        i4, a4 = (p[0] * 15 + 127) // 255, (p[3] * 15 + 127) // 255
                        tile.append((a4 << 4) | i4)
                        put(x, y, (i4 * 17, i4 * 17, i4 * 17, a4 * 17))
                    elif fmt == 3:
                        tile += bytes((p[3], p[0]))
                        put(x, y, (p[0], p[0], p[0], p[3]))
                    elif fmt == 4:
                        v = ((p[0] * 31 + 127) // 255 << 11) | ((p[1] * 63 + 127) // 255 << 5) | ((p[2] * 31 + 127) // 255)
                        tile += struct.pack(">H", v)
                        put(x, y, gx_565(v))
                    elif fmt == 5:
                        if p[3] >= 224:
                            v = 0x8000 | ((p[0] * 31 + 127) // 255 << 10) | ((p[1] * 31 + 127) // 255 << 5) | ((p[2] * 31 + 127) // 255)
                        else:
                            v = ((p[3] * 7 + 127) // 255 << 12) | ((p[0] * 15 + 127) // 255 << 8) | ((p[1] * 15 + 127) // 255 << 4) | ((p[2] * 15 + 127) // 255)
                        tile += struct.pack(">H", v)
                        put(x, y, gx_5a3(v))
                    else:  # index formats: random indices, some beyond the palette
                        top = {8: 16, 9: 256, 10: 16384}[fmt]
                        v = rng.randrange(top)
                        if fmt == 8:
                            nib.append(v)
                        elif fmt == 9:
                            tile.append(v)
                        else:
                            tile += struct.pack(">H", v | (rng.randrange(4) << 14))  # the two top bits are not part of the index
                        if pal is None:
                            g = v * 17 if fmt == 8 else (v if fmt == 9 else v >> 6)
                            put(x, y, (g, g, g, 255))
                        else:
                            put(x, y, gx_pal_color(pal_format, pal[v]) if v < len(pal) else (0, 0, 0, 0))
                if nib:
                    tile = bytearray((nib[i] << 4) | nib[i + 1] for i in range(0, len(nib), 2))
            assert len(tile) == tb, (fmt, len(tile))
            out += tile
    return bytes(out), bytes(exp)


def tpl(images):
    """images: list of (fmt, w, h, data, palette or None, palette format)."""
    n = len(images)
    table_at = 12
    at = table_at + 8 * n
    blobs = bytearray()
    table = bytearray()
    out_at = at
    for fmt, w, h, data, pal, pf in images:
        pal_hdr_at = 0
        chunk = bytearray()
        base = out_at
        if pal is not None:
            pal_hdr_at = base
            pal_data_at = base + 12
            chunk += struct.pack(">HBBII", len(pal), 0, 0, pf, pal_data_at) + b"".join(struct.pack(">H", v) for v in pal)
            chunk += bytes(-len(chunk) % 32)
        img_hdr_at = base + len(chunk)
        data_at = img_hdr_at + 36
        data_at += -data_at % 32
        chunk += struct.pack(">HHII", h, w, fmt, data_at) + struct.pack(">4If4B", 0, 0, 1, 1, 0.0, 0, 0, 0, 0)
        chunk += bytes(data_at - (base + len(chunk))) + data
        chunk += bytes(-len(chunk) % 32)
        table += struct.pack(">II", img_hdr_at, pal_hdr_at)
        blobs += chunk
        out_at += len(chunk)
    return struct.pack(">III", 0x0020AF30, n, table_at) + bytes(table) + bytes(blobs)


def gx_palette(rng, count, pf):
    return [rng.randrange(65536) for _ in range(count)]


def fixtures_tpl():
    rng = random.Random("tpl")
    for fmt in (0, 1, 2, 3, 4, 5, 6, 14):
        for w, h in ((40, 24), (13, 7)):
            data, exp = gx_encode(fmt, w, h, rng)
            add("tpl_%s_%dx%d" % (GX_NAMES[fmt], w, h), "tpl", tpl([(fmt, w, h, data, None, 0)]), w, h, exp)
    for fmt, count in ((8, 16), (9, 256), (9, 100), (10, 1000), (10, 16384)):
        for pf in (0, 1, 2):
            pal = gx_palette(rng, count, pf)
            data, exp = gx_encode(fmt, 21, 18, rng, pal=pal, pal_format=pf)
            add("tpl_%s_%d_pal%d" % (GX_NAMES[fmt], count, pf), "tpl", tpl([(fmt, 21, 18, data, pal, pf)]), 21, 18, exp)
    data, exp = gx_encode(9, 16, 8, rng)
    add("tpl_ci8_nopalette", "tpl", tpl([(9, 16, 8, data, None, 0)]), 16, 8, exp)
    # three images in one file
    pal = gx_palette(rng, 16, 2)
    imgs = [(5, 12, 12) + gx_encode(5, 12, 12, rng), (8, 16, 9) + gx_encode(8, 16, 9, rng, pal=pal, pal_format=2), (14, 24, 16) + gx_encode(14, 24, 16, rng)]
    blob = tpl([(imgs[0][0], 12, 12, imgs[0][3], None, 0), (8, 16, 9, imgs[1][3], pal, 2), (14, 24, 16, imgs[2][3], None, 0)])
    for i, im in enumerate(imgs):
        add("tpl_multi_%d" % i, "tpl", blob, im[1], im[2], im[4], frame=i)


def gvr(fmt, w, h, data, flags=0, pal_format=0, palette=None, index=None):
    body = bytearray()
    if palette is not None:
        body += b"".join(struct.pack(">H", v) for v in palette)
    body += data
    out = b""
    if index:
        out = index + struct.pack("<I", 8) + struct.pack(">I", 0x1234) + bytes(4)
    return out + b"GVRT" + struct.pack("<I", len(body) + 8) + bytes(2) + bytes(((pal_format << 4) | flags, fmt)) + struct.pack(">HH", w, h) + bytes(body)


def fixtures_gvr():
    rng = random.Random("gvr")
    for k, fmt in enumerate((0, 1, 2, 3, 4, 5, 6, 14)):
        for w, h in ((32, 32), (20, 12)):
            data, exp = gx_encode(fmt, w, h, rng)
            index = (None, b"GBIX", b"GCIX")[(k + w) % 3]
            add("gvr_%s_%dx%d" % (GX_NAMES[fmt], w, h), "gvr", gvr(fmt, w, h, data, index=index), w, h, exp)
    for fmt, count in ((8, 16), (9, 256)):
        for pf in (0, 1, 2):
            pal = gx_palette(rng, count, pf)
            data, exp = gx_encode(fmt, 24, 16, rng, pal=pal, pal_format=pf)
            add("gvr_%s_pal%d" % (GX_NAMES[fmt], pf), "gvr", gvr(fmt, 24, 16, data, flags=8, pal_format=pf, palette=pal, index=b"GCIX"), 24, 16, exp)
        data, exp = gx_encode(fmt, 24, 16, rng)
        add("gvr_%s_external" % GX_NAMES[fmt], "gvr", gvr(fmt, 24, 16, data, flags=2, pal_format=1, index=b"GBIX"), 24, 16, exp)
    # mipmaps follow the top level
    data, exp = gx_encode(5, 16, 16, rng)
    add("gvr_rgb5a3_mips", "gvr", gvr(5, 16, 16, data + b"\x77" * 170, flags=1), 16, 16, exp)


# ---------------------------------------------------------------------------
# Dreamcast PVR
# ---------------------------------------------------------------------------

def twiddle_order(size):
    """(x, y) of the stored texels of a size x size square: top-left, bottom-left, top-right, bottom-right, recursively."""
    if size == 1:
        return [(0, 0)]
    half = size // 2
    sub = twiddle_order(half)
    out = []
    for qx, qy in ((0, 0), (0, 1), (1, 0), (1, 1)):
        out += [(x + qx * half, y + qy * half) for x, y in sub]
    return out


def twiddle_rect_order(w, h):
    s = min(w, h)
    sub = twiddle_order(s)
    out = []
    for k in range(max(w, h) // s):
        out += [(x + (k * s if w > h else 0), y + (k * s if h > w else 0)) for x, y in sub]
    return out


def dc_pixel(pf, v):
    if pf == 0:
        return (rep((v >> 10) & 31, 5), rep((v >> 5) & 31, 5), rep(v & 31, 5), 255 if v & 0x8000 else 0)
    if pf == 1:
        return gx_565(v)
    return (rep((v >> 8) & 15, 4), rep((v >> 4) & 15, 4), rep(v & 15, 4), rep(v >> 12, 4))


def dc_quant(pf, p):
    q = lambda v, b: (v * ((1 << b) - 1) + 127) // 255
    if pf == 0:
        return (0x8000 if p[3] >= 128 else 0) | (q(p[0], 5) << 10) | (q(p[1], 5) << 5) | q(p[2], 5)
    if pf == 1:
        return (q(p[0], 5) << 11) | (q(p[1], 6) << 5) | q(p[2], 5)
    return (q(p[3], 4) << 12) | (q(p[0], 4) << 8) | (q(p[1], 4) << 4) | q(p[2], 4)


def dc_file(pf, df, w, h, body, gbix=False):
    out = (b"GBIX" + struct.pack("<II", 4, 777)) if gbix else b""
    return out + b"PVRT" + struct.pack("<I", len(body) + 8) + bytes((pf, df, 0, 0)) + struct.pack("<HH", w, h) + body


def dc_levels_before(w, bpp, pad):
    """Bytes of the smaller mip levels stored before the top level."""
    n = pad
    s = 1
    while s < w:
        n += max((s * s * bpp) >> 3, 1)
        s *= 2
    return n


def fixtures_pvr2():
    rng = random.Random("dc")
    for pf in (0, 1, 2):
        name = ("argb1555", "rgb565", "argb4444")[pf]
        for df, w, h in ((1, 32, 32), (1, 1, 1), (2, 16, 16), (0x12, 16, 16), (9, 23, 9), (9, 64, 32), (0x0D, 64, 16), (0x0D, 8, 32), (0x0D, 16, 16)):
            src = source(w, h)
            vals = {}
            exp = bytearray(w * h * 4)
            for y in range(h):
                for x in range(w):
                    v = dc_quant(pf, src[(y * w + x) * 4:(y * w + x) * 4 + 4])
                    vals[(x, y)] = v
                    exp[(y * w + x) * 4:(y * w + x) * 4 + 4] = bytes(dc_pixel(pf, v))
            order = [(x, y) for y in range(h) for x in range(w)] if df == 9 else twiddle_rect_order(w, h)
            body = b"".join(struct.pack("<H", vals[p]) for p in order)
            if df in (2, 0x12):
                body = b"\xAB" * dc_levels_before(w, 16, 2 if df == 2 else 6) + body
            add("dc_%s_df%02x_%dx%d" % (name, df, w, h), "pvr", dc_file(pf, df, w, h, body, gbix=(w + pf) % 2 == 0), w, h, exp)
        # vector quantisation
        for df, w in ((3, 32), (3, 2), (4, 32), (0x10, 16), (0x10, 32), (0x10, 64), (0x10, 128), (0x11, 16), (0x11, 32), (0x11, 64)):
            if df in (3, 4):
                entries = 256
            elif df == 0x10:
                entries = 16 if w <= 16 else (32 if w <= 32 else (128 if w <= 64 else 256))
            else:
                entries = 16 if w <= 16 else (64 if w <= 32 else 256)
            book = [[rng.randrange(65536) for _ in range(4)] for _ in range(entries)]
            half = w // 2
            idx = {p: rng.randrange(entries) for p in twiddle_order(half)}
            exp = bytearray(w * w * 4)
            for (bx, by), e in idx.items():
                # the four texels of an entry: top-left, bottom-left, top-right, bottom-right
                for k, (dx, dy) in enumerate(((0, 0), (0, 1), (1, 0), (1, 1))):
                    o = ((by * 2 + dy) * w + bx * 2 + dx) * 4
                    exp[o:o + 4] = bytes(dc_pixel(pf, book[e][k]))
            body = b"".join(struct.pack("<4H", *b) for b in book)
            if df in (4, 0x11):
                body += b"\xCD" * dc_levels_before(half, 8, 0) if False else b"\xCD" * dc_levels_before(w, 2, 0)
            body += bytes(idx[p] for p in twiddle_order(half))
            add("dc_%s_vq%02x_%d" % (name, df, w), "pvr", dc_file(pf, df, w, w, body, gbix=True), w, w, exp)
    # palette indices (the palette is in a .pvp file): grey levels
    for df, bits, mips in ((5, 4, False), (6, 4, True), (7, 8, False), (8, 8, True)):
        for w in (8, 32):
            order = twiddle_order(w)
            idx = {p: rng.randrange(1 << bits) for p in order}
            exp = bytearray(w * w * 4)
            for (x, y), v in idx.items():
                g = v * 17 if bits == 4 else v
                exp[(y * w + x) * 4:(y * w + x) * 4 + 4] = bytes((g, g, g, 255))
            seq = [idx[p] for p in order]
            body = bytes(seq) if bits == 8 else bytes(seq[i] | (seq[i + 1] << 4) for i in range(0, len(seq), 2))
            if mips:
                body = b"\xEF" * dc_levels_before(w, bits, 0) + body
            add("dc_index%d_df%d_%d" % (bits, df, w), "pvr", dc_file(5 if bits == 4 else 6, df, w, w, body), w, w, exp)


# ---------------------------------------------------------------------------
# Nintendo Switch BNTX
# ---------------------------------------------------------------------------

def tegra_swizzle(linear, ew, eh, bpe, block_height):
    """Places rows of ew elements (bpe bytes each) into the block-linear layout:
    GOBs of 64 x 8 bytes, block_height GOBs per block, 16-byte column runs inside a GOB."""
    pitch = (ew * bpe + 63) // 64 * 64
    rows = (eh + block_height * 8 - 1) // (block_height * 8) * (block_height * 8)
    out = bytearray(b"\xA5" * (pitch * rows))
    gobs_per_row = pitch // 64
    for y in range(eh):
        for x in range(ew):
            xb = x * bpe
            for k in range(bpe):
                bx = xb + k
                block_row, in_block = divmod(y, 8 * block_height)
                gob_in_block, gy = divmod(in_block, 8)
                gob_x, gx = divmod(bx, 64)
                gob = (block_row * gobs_per_row + gob_x) * 512 * block_height + gob_in_block * 512
                # inside a GOB (64 x 8 bytes): bit order from the lowest: x0-3, y0, x4, y1-2, x5
                addr = gob + (gx & 15) + ((gy & 1) << 4) + (((gx >> 4) & 1) << 5) + (((gy >> 1) & 3) << 6) + (((gx >> 5) & 1) << 8)
                out[addr] = linear[(y * ew + x) * bpe + k]
    return bytes(out)


def bntx(textures):
    """textures: list of (format, w, h, linear data, elements w, elements h, bytes per element, tile mode)."""
    n = len(textures)
    table_at = 0x60
    info_at = table_at + 8 * n
    info_size = 0xA0 + 0x20
    data_hdr = info_at + info_size * n
    data_hdr += -data_hdr % 0x1000
    out = bytearray(data_hdr + 16)
    out[0:8] = b"BNTX\0\0\0\0"
    struct.pack_into("<IHBBIHH", out, 8, 0x00400000, 0xFEFF, 12, 0x40, 0, 0, 0x20)
    out[0x20:0x24] = b"NX  "
    struct.pack_into("<IQQQ", out, 0x24, n, table_at, data_hdr, 0)
    out[data_hdr:data_hdr + 4] = b"BRTD"
    blobs = bytearray()
    at = data_hdr + 16
    for i, (fmt, w, h, linear, ew, eh, bpe, tile_mode) in enumerate(textures):
        info = info_at + i * info_size
        struct.pack_into("<Q", out, table_at + 8 * i, info)
        if tile_mode == 1:
            stored, log2 = linear, 0
        else:
            bh = 1
            while bh < eh // 8 and bh < 16:
                bh *= 2
            log2 = bh.bit_length() - 1
            stored = tegra_swizzle(linear, ew, eh, bpe, bh)
        at += -at % 512
        blobs += bytes(at - (data_hdr + 16) - len(blobs)) + stored
        name = ("tex%d" % i).encode()
        name_at = info + 0xA0 + 8
        out[info:info + 4] = b"BRTI"
        struct.pack_into("<II", out, info + 4, info_size, info_size)
        struct.pack_into("<BBHHHHHIIiiiIII", out, info + 0x10, 1, 2, tile_mode, 0, 1, 1, 0, fmt, 0x20, w, h, 1, 1, log2, 0)
        struct.pack_into("<IIIB", out, info + 0x50, len(stored), 512, 0x05040302, 1)
        struct.pack_into("<QQQ", out, info + 0x60, name_at, 0x20, info + 0xA0)
        struct.pack_into("<Q", out, info + 0xA0, at)
        struct.pack_into("<H", out, name_at, len(name))
        out[name_at + 2:name_at + 2 + len(name)] = name
        at += len(stored)
    out += blobs
    struct.pack_into("<I", out, 0x1C, len(out))
    struct.pack_into("<Q", out, data_hdr + 8, len(out) - data_hdr)
    return bytes(out)


BNTX_BLOCKS = {"bc1": 0x1A01, "bc2": 0x1B01, "bc3": 0x1C06, "bc4u": 0x1D01, "bc4s": 0x1D02, "bc5u": 0x1E01, "bc5s": 0x1E02, "bc6hu": 0x1F0A, "bc6hs": 0x1F05,
               "bc7": 0x2001}
for _i, (_bw, _bh) in enumerate(ASTC_FOOTPRINTS):
    BNTX_BLOCKS["astc%dx%d" % (_bw, _bh)] = ((0x2D + _i) << 8) | 1
    BNTX_BLOCKS["astc%dx%ds" % (_bw, _bh)] = ((0x2D + _i) << 8) | 6
BNTX_LAYOUTS = {
    "r8": (0x0201, chan("l")), "rg8": (0x0901, chan("rg")), "rgba8": (0x0B01, chan("rgba")), "rgba8srgb": (0x0B06, chan("rgba")),
    "bgra8": (0x0C01, chan("bgra")), "r4g4": (0x0101, packed(1, (0, 4), (4, 4))), "rgba4": (0x0301, packed(2, (0, 4), (4, 4), (8, 4), (12, 4))),
    "abgr4": (0x0401, packed(2, (12, 4), (8, 4), (4, 4), (0, 4))), "rgb5a1": (0x0501, packed(2, (0, 5), (5, 5), (10, 5), (15, 1))),
    "a1bgr5": (0x0601, packed(2, (11, 5), (6, 5), (1, 5), (0, 1))), "r5g6b5": (0x0701, packed(2, (0, 5), (5, 6), (11, 5))),
    "b5g6r5": (0x0801, packed(2, (11, 5), (5, 6), (0, 5))), "rgb10a2": (0x0E01, packed(4, (0, 10), (10, 10), (20, 10), (30, 2))),
    "r16": (0x0A01, chan("l", 2)), "rgba8s": (0x0B02, chan("rgba", 1, "snorm")),
}


def bntx_entry(name, w, h, tile_mode=0, seed=1):
    if name in BNTX_BLOCKS:
        bw, bh, nb, _ = BLOCKS[name]
        data, exp = block_data(name, w, h, seed=seed)
        return (BNTX_BLOCKS[name], w, h, data, (w + bw - 1) // bw, (h + bh - 1) // bh, nb, tile_mode), exp
    code, lay = BNTX_LAYOUTS[name]
    data, exp = layout_encode(lay, source(w, h), w, h)
    return (code, w, h, data, w, h, lay["bytes"], tile_mode), exp


def fixtures_bntx():
    for name in BNTX_BLOCKS:
        if name.startswith("astc") and name.endswith("s") and name not in ("astc4x4s", "astc8x8s"):
            continue
        w, h = 150, 77
        e, exp = bntx_entry(name, w, h)
        add("bntx_" + name, "bntx", bntx([e]), w, h, exp)
    for name in BNTX_LAYOUTS:
        e, exp = bntx_entry(name, 70, 37)
        add("bntx_" + name, "bntx", bntx([e]), 70, 37, exp)
    # sizes: one GOB, several blocks of every height, wider than one GOB row
    for w, h in ((1, 1), (4, 4), (16, 16), (64, 64), (33, 129), (300, 20), (20, 300), (256, 256), (512, 40), (130, 1100)):
        for name in ("rgba8", "bc3", "r8", "astc8x5"):
            e, exp = bntx_entry(name, w, h, seed=w)
            add("bntx_%s_%dx%d" % (name, w, h), "bntx", bntx([e]), w, h, exp)
    e, exp = bntx_entry("rgba8", 37, 21, tile_mode=1)
    add("bntx_linear_rgba8", "bntx", bntx([e]), 37, 21, exp)
    e, exp = bntx_entry("bc1", 37, 21, tile_mode=1)
    add("bntx_linear_bc1", "bntx", bntx([e]), 37, 21, exp)
    items = [bntx_entry("bc7", 40, 40, seed=7), bntx_entry("rgba8", 9, 30), bntx_entry("astc6x6", 100, 50, seed=8)]
    blob = bntx([i[0] for i in items])
    for k, (e, exp) in enumerate(items):
        add("bntx_multi_%d" % k, "bntx", blob, e[1], e[2], exp, frame=k)


# ---------------------------------------------------------------------------
# Godot
# ---------------------------------------------------------------------------

GODOT4 = {0: chan("l"), 1: chan("la"), 2: chan("l"), 3: chan("rg"), 4: chan("rgb"), 5: chan("rgba"), 6: packed(2, (12, 4), (8, 4), (4, 4), (0, 4)),
          7: packed(2, (0, 5), (5, 6), (11, 5)), 8: chan("l", 4, "float"), 9: chan("rg", 4, "float"), 10: chan("rgb", 4, "float"),
          11: chan("rgba", 4, "float"), 12: chan("l", 2, "half"), 13: chan("rg", 2, "half"), 14: chan("rgb", 2, "half"), 15: chan("rgba", 2, "half"),
          17: "bc1", 18: "bc2", 19: "bc3", 20: "bc4u", 21: "bc5u", 22: "bc7", 23: "bc6hs", 24: "bc6hu", 25: "etc1", 26: "r11u", 27: "r11s", 28: "rg11u",
          29: "rg11s", 30: "etc2rgb", 31: "etc2rgba", 32: "etc2a1", 33: "etc2rgba", 34: "bc3", 35: "astc4x4", 37: "astc8x8"}
GODOT3 = dict((k, v) for k, v in GODOT4.items() if k <= 24)
GODOT3[7] = packed(2, (11, 5), (6, 5), (1, 5), (0, 1))
GODOT3.update({25: "pvrtc2", 26: "pvrtc2", 27: "pvrtc4", 28: "pvrtc4", 29: "etc1", 30: "r11u", 31: "r11s", 32: "rg11u", 33: "rg11s", 34: "etc2rgb",
               35: "etc2rgba", 36: "etc2a1"})


def gst2(data_format, w, h, fmt, payload, mips=0):
    return b"GST2" + struct.pack("<8I", 1, w, h, 0, 0xFFFFFFFF, 0, 0, 0) + struct.pack("<IHHII", data_format, w, h, mips, fmt) + payload


def gdst(w, h, word, payload):
    return b"GDST" + struct.pack("<HHHHII", w, 0, h, 0, 7, word) + payload


def godot_level(lay, w, h):
    if isinstance(lay, str):
        return block_data(lay, w, h, seed=6)
    return layout_encode(lay, source(w, h), w, h)


def png_bytes(px, w, h, mode="RGBA"):
    buf = io.BytesIO()
    Image.frombytes("RGBA", (w, h), px).convert(mode).save(buf, "PNG")
    return buf.getvalue()


def fixtures_ctex():
    for fmt, lay in GODOT4.items():
        w, h = (32, 16) if isinstance(lay, str) and lay.startswith("pvrtc") else (30, 17)
        data, exp = godot_level(lay, w, h)
        add("ctex_fmt%d" % fmt, "ctex", gst2(0, w, h, fmt, data + b"\x31" * 200, mips=2), w, h, exp, tol=1 if lay in ("bc6hu", "bc6hs") else 0)  # BC6H: see add()
    for fmt, lay in GODOT3.items():
        w, h = (32, 16) if isinstance(lay, str) and lay.startswith("pvrtc") else (30, 17)
        data, exp = godot_level(lay, w, h)
        add("stex_fmt%d" % fmt, "stex", gdst(w, h, fmt | (1 << 23), data + b"\x31" * 200), w, h, exp, tol=1 if lay in ("bc6hu", "bc6hs") else 0)  # BC6H: see add()
    src = source(41, 23)
    png = png_bytes(src, 41, 23)
    small = png_bytes(source(20, 11), 20, 11)
    add("ctex_png", "ctex", gst2(1, 41, 23, 5, struct.pack("<I", len(png)) + png + struct.pack("<I", len(small)) + small, mips=1), 41, 23, src)
    opaque = bytes(255 if i % 4 == 3 else v for i, v in enumerate(src))
    png = png_bytes(src, 41, 23, "RGB")
    add("ctex_png_rgb", "ctex", gst2(1, 41, 23, 4, struct.pack("<I", len(png)) + png), 41, 23, opaque)
    add("stex_png", "stex", gdst(41, 23, 4 | (1 << 20), struct.pack("<II", 1, len(png) + 4) + b"PNG " + png), 41, 23, opaque)


# ---------------------------------------------------------------------------
# Electronic Arts FSH
# ---------------------------------------------------------------------------

def refpack(data):
    """RefPack (QFS) container: 0x10 0xFB, 24-bit big-endian size, then literal runs and,
    for repeated bytes, two-byte copy commands (offset 1)."""
    out = bytearray(b"\x10\xFB" + struct.pack(">I", len(data))[1:])
    i, n = 0, len(data)
    lit = bytearray()

    def flush(final=False):
        nonlocal lit
        while len(lit) >= 4:
            k = min(len(lit) // 4, 28)
            out.append(0xE0 + k - 1)
            out.extend(lit[:k * 4])
            lit = lit[k * 4:]
        if final:
            out.append(0xFC + len(lit))
            out.extend(lit)
            lit = bytearray()

    while i < n:
        run = 1
        while i + run < n and data[i + run] == data[i] and run < 11:
            run += 1
        if run >= 4 and (i > 0 or True):
            # one literal, then copy run-1 bytes from offset 1; up to 3 pending literals ride in the command
            lit.append(data[i])
            flush()
            copy = run - 1  # 3..10
            out.append(((copy - 3) << 2) | len(lit))
            out.append(0)  # offset 1
            out.extend(lit)
            lit = bytearray()
            i += run
        else:
            lit.append(data[i])
            i += 1
    flush(True)
    return bytes(out)


FSH_CODES = {0x7D: chan("bgra"), 0x7F: chan("bgr"), 0x7E: packed(2, (10, 5), (5, 5), (0, 5), (15, 1)), 0x78: packed(2, (11, 5), (5, 6), (0, 5)),
             0x6D: packed(2, (8, 4), (4, 4), (0, 4), (12, 4)), 0x60: "bc1", 0x61: "bc2", 0x62: "bc3"}


def fsh_record(code, w, h, payload, next_at=0):
    return bytes((code,)) + struct.pack("<I", next_at)[:3] + struct.pack("<6H", w, h, 0, 0, 0, 0) + payload


def fsh_palette(code, rng, count=256):
    """Returns (record payload, list of RGBA)."""
    data = bytearray()
    cols = []
    for _ in range(count):
        if code == 0x24:
            c = rng.randbytes(3)
            data += c
            cols.append((c[0], c[1], c[2], 255))
        elif code == 0x22:
            c = bytes(rng.randrange(64) for _ in range(3))
            data += c
            cols.append((rep(c[0], 6), rep(c[1], 6), rep(c[2], 6), 255))
        elif code == 0x2A:
            c = rng.randbytes(4)
            data += c
            cols.append((c[2], c[1], c[0], c[3]))
        elif code == 0x2D:
            v = rng.randrange(65536)
            data += struct.pack("<H", v)
            cols.append((rep((v >> 10) & 31, 5), rep((v >> 5) & 31, 5), rep(v & 31, 5), 255 if v & 0x8000 else 0))
        else:
            v = rng.randrange(65536)
            data += struct.pack("<H", v)
            cols.append(gx_565(v))
    return bytes(data), cols


def fsh(entries, dir_id=b"G354"):
    """entries: list of (name, record bytes)."""
    at = 16 + 8 * len(entries)
    table, body = bytearray(), bytearray()
    for name, rec in entries:
        table += name + struct.pack("<I", at + len(body))
        body += rec
    return b"SHPI" + struct.pack("<II", at + len(body), len(entries)) + dir_id + bytes(table) + bytes(body)


def fsh_level(code, w, h, seed=1):
    lay = FSH_CODES[code]
    if isinstance(lay, str):
        return block_data(lay, w, h, seed=seed)
    return layout_encode(lay, source(w, h), w, h)


def fixtures_fsh():
    rng = random.Random("fsh")
    for code in FSH_CODES:
        data, exp = fsh_level(code, 36, 20)
        add("fsh_%02x" % code, "fsh", fsh([(b"0000", fsh_record(code, 36, 20, data))]), 36, 20, exp)
    # 8-bit bitmaps: attached palette of every kind (after another attached record), global palette, none
    for pcode in (0x24, 0x22, 0x2A, 0x2D, 0x29):
        w, h = 19, 11
        idx = rng.randbytes(w * h)
        pdata, cols = fsh_palette(pcode, rng)
        exp = b"".join(bytes(cols[i]) for i in idx)
        comment = fsh_record(0x6F, 8, 0, b"comment!", next_at=24)
        rec = fsh_record(0x7B, w, h, idx, next_at=16 + len(idx)) + comment + fsh_record(pcode, 256, 1, pdata)
        add("fsh_7b_local_%02x" % pcode, "fsh", fsh([(b"abcd", rec)]), w, h, exp)
        add("fsh_7b_global_%02x" % pcode, "fsh", fsh([(b"abcd", fsh_record(0x7B, w, h, idx)), (b"!pal", fsh_record(pcode, 256, 1, pdata))]), w, h, exp)
    idx = rng.randbytes(19 * 11)
    add("fsh_7b_nopalette", "fsh", fsh([(b"abcd", fsh_record(0x7B, 19, 11, idx))], b"GIMX"), 19, 11, b"".join(bytes((i, i, i, 255)) for i in idx))
    pdata, cols = fsh_palette(0x24, rng, 16)  # short palette: the other indices are black
    idx = bytes(rng.randrange(32) for _ in range(19 * 11))
    cols += [(0, 0, 0, 255)] * 240
    add("fsh_7b_short_palette", "fsh", fsh([(b"abcd", fsh_record(0x7B, 19, 11, idx, next_at=16 + len(idx)) + fsh_record(0x24, 16, 1, pdata))]), 19, 11,
        b"".join(bytes(cols[i]) for i in idx))
    # several bitmaps with a palette entry between them; whole-file and per-record RefPack
    items = [(0x7D, 12, 9), (0x61, 16, 16), (0x78, 30, 4)]
    levels = [fsh_level(c, w, h, seed=9) for c, w, h in items]
    pdata, cols = fsh_palette(0x2A, rng)
    entries = [(b"img0", fsh_record(0x7D, 12, 9, levels[0][0])), (b"!pal", fsh_record(0x2A, 256, 1, pdata)), (b"img1", fsh_record(0x61, 16, 16, levels[1][0])),
               (b"img2", fsh_record(0x78, 30, 4, levels[2][0]))]
    plain = fsh(entries)
    for i, (c, w, h) in enumerate(items):
        add("fsh_multi_%d" % i, "fsh", plain, w, h, levels[i][1], frame=i)
        add("fsh_qfs_%d" % i, "fsh", refpack(plain), w, h, levels[i][1], frame=i)
        add("fsh_qfs4_%d" % i, "fsh", struct.pack("<I", len(plain)) + refpack(plain), w, h, levels[i][1], frame=i)
    flat = bytes(source(24, 24)[i] & 0xC0 for i in range(24 * 24 * 4))  # long runs: copy commands
    data, exp = layout_encode(chan("bgra"), flat, 24, 24)
    add("fsh_record_refpack", "fsh", fsh([(b"0000", fsh_record(0x7D | 0x80, 24, 24, refpack(data)))]), 24, 24, exp)
    add("fsh_qfs_runs", "fsh", refpack(fsh([(b"0000", fsh_record(0x7D, 24, 24, data))])), 24, 24, exp)


BUILDERS = [("ktx", fixtures_ktx), ("ktx2", fixtures_ktx2), ("pkm", fixtures_pkm), ("astc", fixtures_astc), ("pvr", fixtures_pvr), ("vtf", fixtures_vtf),
            ("tpl", fixtures_tpl), ("gvr", fixtures_gvr), ("pvr2", fixtures_pvr2), ("bntx", fixtures_bntx), ("ctex", fixtures_ctex), ("fsh", fixtures_fsh)]


# ---------------------------------------------------------------------------
# running
# ---------------------------------------------------------------------------

def run_capped(cmd, out_path):
    """Runs cmd with capped memory / time / output; returns (exit code, first output bytes)."""
    if os.path.exists(CAPPED_RUN):
        full = [sys.executable, "-I", CAPPED_RUN, "--mem-mb", "2048", "--timeout", str(TIMEOUT), "--out", out_path, "--max-out-mb", "4", "--"] + cmd
        rc = subprocess.call(full, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:  # same limits except memory: output to a file, never to a pipe
        with open(out_path, "wb") as f:
            p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT)
            try:
                rc = p.wait(TIMEOUT)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                rc = 124
    try:
        with open(out_path, "rb") as f:
            text = f.read(400).decode("latin-1").strip()
    except OSError:
        text = ""
    return rc, text


def compare(fx, raw_path):
    with open(raw_path, "rb") as f:
        head = f.readline(64).split()
        data = f.read(fx["w"] * fx["h"] * 4 + 16)
    if len(head) != 2 or (int(head[0]), int(head[1])) != (fx["w"], fx["h"]):
        return "size %s, expected %dx%d" % (b" ".join(head).decode(), fx["w"], fx["h"])
    exp = fx["exp"]
    if len(data) != len(exp):
        return "%d pixel bytes, expected %d" % (len(data), len(exp))
    if data == exp:
        return None
    bad = worst = 0
    first = None
    for i in range(0, len(exp), 4):
        d = max(abs(exp[i + k] - data[i + k]) for k in range(4))
        worst = max(worst, d)
        if d > fx["tol"]:
            bad += 1
            if first is None:
                first = (i // 4 % fx["w"], i // 4 // fx["w"], tuple(exp[i:i + 4]), tuple(data[i:i + 4]))
    if bad:
        return "%d of %d pixels off (max %d, tolerance %d), first at %s reference %s decoder %s" % (bad, len(exp) // 4, worst, fx["tol"], first[:2], first[2],
                                                                                                first[3])
    return None


def damaged(data, name):
    """Truncations and seeded byte flips of one fixture."""
    rng = random.Random("damage/" + name)
    n = len(data)
    out = []
    for cut in sorted(set([1, 20, n // 3, n - 1])):
        if 0 <= cut < n:
            out.append(("cut%d" % cut, data[:cut]))
    for k in range(4):
        b = bytearray(data)
        for _ in range(1 + k % 4):
            pos = rng.randrange(min(n, 160)) if k % 2 == 0 else rng.randrange(n)  # half of them in the header area
            b[pos] = rng.randrange(256) if k % 3 else b[pos] ^ (1 << rng.randrange(8))
        out.append(("flip%d" % k, bytes(b)))
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    if len(args) < 2:
        print(__doc__)
        return 1
    dump, work = os.path.abspath(args[0]), os.path.abspath(args[1])
    flt = args[2] if len(args) > 2 else ""
    os.makedirs(work, exist_ok=True)
    out_txt = os.path.join(work, "_run.txt")
    raw = os.path.join(work, "_run.raw")
    total_pass = total_fail = 0
    dmg_runs = dmg_bad = 0
    per_format = {}
    KEYS = [k for k, _ in BUILDERS]
    for fmt, builder in BUILDERS:
        if flt in KEYS and flt != fmt:
            continue
        del FIXTURES[:]
        builder()
        passed = failed = 0
        for fx in FIXTURES:
            if flt and flt not in KEYS and flt not in fx["name"]:
                continue
            path = os.path.join(work, fx["name"] + "." + fx["ext"])
            with open(path, "wb") as f:
                f.write(fx["data"])
            if os.path.exists(raw):
                os.remove(raw)
            rc, text = run_capped([dump, path, raw, str(fx["frame"])], out_txt)
            if rc != 0:
                err = "decoder exit %d: %s" % (rc, text)
            elif not text.startswith(fmt + " "):
                err = "decoded by another codec: %s" % text
            else:
                err = compare(fx, raw)
            if err:
                print("FAIL %-28s %s" % (fx["name"], err))
                failed += 1
            else:
                passed += 1
                if "--verbose" in flags:
                    print("PASS %-28s" % fx["name"])
            if "--damage" in flags and fx["frame"] == 0:
                dpath = os.path.join(work, "_damaged." + fx["ext"])
                for tag, blob in damaged(fx["data"], fx["name"]):
                    with open(dpath, "wb") as f:
                        f.write(blob)
                    rc, text = run_capped([dump, dpath, raw, "0"], out_txt)
                    dmg_runs += 1
                    if rc not in (0, 2, 3):
                        dmg_bad += 1
                        keep = os.path.join(work, "damage_%s_%s.%s" % (fx["name"], tag, fx["ext"]))
                        with open(keep, "wb") as f:
                            f.write(blob)
                        print("DAMAGE %-26s %s: exit %d %s (kept %s)" % (fx["name"], tag, rc, text[:80], keep))
            if "--keep" not in flags and not err:
                os.remove(path)
        print("%-6s %d passed, %d failed" % (fmt, passed, failed))
        sys.stdout.flush()
        per_format[fmt] = (passed, failed)
        total_pass += passed
        total_fail += failed
    print("oracle_textures: %d passed, %d failed" % (total_pass, total_fail))
    if "--damage" in flags:
        print("damaged inputs: %d runs, %d abnormal (crash / hang / cap)" % (dmg_runs, dmg_bad))
    return 1 if (total_fail or dmg_bad) else 0


if __name__ == "__main__":
    sys.exit(main())
