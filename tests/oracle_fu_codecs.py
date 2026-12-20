# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Oracle for the codecs that use the shared block decoders through their own
container (dds, blp, ftex) and for the multi-frame encoders (pnm, dds).

usage: python -I oracle_fu_codecs.py <xxvis_dump> <xxvis_save_frames> <work dir> [filter]

  dds   BC1..BC7 random blocks (the generator of oracle_textures.py) in a DX10
        and, where one exists, a FourCC header, odd sizes, and a three-level
        mip chain; reference: Pillow's DDS decoder on the same blocks (BC4
        SNORM through BC5 SNORM, the BC7 reserved mode corrected, BC6H
        tolerance 1: see oracle_textures.py).
  blp   BLP2 DXT1 / DXT3 / DXT5 of random blocks; reference: Pillow's DDS
        decoder on the same blocks.  (Pillow's BLP reader is no reference: it
        has its own Python DXT decoder that expands 5:6:5 with zero low bits,
        up to 7 off the S3TC values.)
  ftex  FTEX DXT1 of random blocks; references: Pillow's DDS decoder on the
        same blocks, and Pillow's FTEX reader on the file.
  pnm   xxvis_save_frames writes a multi-page TIFF (made by Pillow) as one
        Netpbm file with every frame; the decoder under test must give the
        source pages back, Pillow (it has no PAM reader: not for P7) and
        ffmpeg must read the first image.  Plain (ASCII) output must hold
        one image.
  dds   the same for a mip chain and for equal pages (array slices): every
        frame back, Pillow reads the first.

Tolerance 0 unless stated.  Every tool run goes through the capped runner.
Exit 0 when everything matches, 1 on a mismatch, 77 when Pillow is missing.
"""
import io
import os
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I does not add the script folder
import oracle_textures as T  # noqa: E402; Pillow import and exit 77 happen there

from PIL import Image

FFMPEG = os.environ.get("XXVIS_FFMPEG", r"C:\ProgramData\chocolatey\bin\ffmpeg.exe")

DXGI = {"bc1": 71, "bc2": 74, "bc3": 77, "bc4u": 80, "bc4s": 81, "bc5u": 83, "bc5s": 84, "bc6hu": 95, "bc6hs": 96, "bc7": 98}
FOURCC = {"bc1": b"DXT1", "bc2": b"DXT3", "bc3": b"DXT5", "bc4u": [b"ATI1", b"BC4U"], "bc4s": b"BC4S", "bc5u": [b"ATI2", b"BC5U"], "bc5s": b"BC5S"}

g_pass = g_fail = 0
g_work = g_dump = g_save = ""


def result(name, err):
    global g_pass, g_fail
    if err:
        g_fail += 1
        print("FAIL %-34s %s" % (name, err))
    else:
        g_pass += 1


def dds_fourcc(cc, w, h, data, mips=1):
    hdr = b"DDS " + struct.pack("<7I", 124, 0x1007 | (0x20000 if mips > 1 else 0), h, w, 0, 0, mips if mips > 1 else 0) + b"\0" * 44
    hdr += struct.pack("<2I", 32, 4) + cc + struct.pack("<5I", 0, 0, 0, 0, 0) + struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    return hdr + data


def dds_dx10(dxgi, w, h, data, mips=1):
    hdr = b"DDS " + struct.pack("<7I", 124, 0x1007 | (0x20000 if mips > 1 else 0), h, w, 0, 0, mips if mips > 1 else 0) + b"\0" * 44
    hdr += struct.pack("<8I", 32, 4, 0x30315844, 0, 0, 0, 0, 0) + struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    hdr += struct.pack("<5I", dxgi, 3, 0, 1, 0)
    return hdr + data


def decode(path, frame, codec):
    """(error or None, (w, h, rgba)) of one frame through xxvis_dump."""
    raw, txt = os.path.join(g_work, "_run.raw"), os.path.join(g_work, "_run.txt")
    if os.path.exists(raw):
        os.remove(raw)
    rc, text = T.run_capped([g_dump, "--frame", str(frame), path, raw], txt)
    if rc != 0:
        return "decoder exit %d: %s" % (rc, text[:120]), None
    if not text.startswith(codec + " "):
        return "decoded by another codec: %s" % text[:60], None
    with open(raw, "rb") as f:
        head = f.readline(64).split()
        w, h = int(head[0]), int(head[1])
        data = f.read(w * h * 4 + 1)
    return None, (w, h, data)


def frame_count(path):
    txt = os.path.join(g_work, "_run.txt")
    raw = os.path.join(g_work, "_run.raw")
    rc, text = T.run_capped([g_dump, path, raw], txt)
    parts = text.split()
    return int(parts[3]) if rc == 0 and len(parts) > 3 else -1


def check(name, path, codec, w, h, exp, tol=0, frame=0):
    err, got = decode(path, frame, codec)
    if not err:
        fx = dict(w=w, h=h, exp=exp, tol=tol)
        raw = os.path.join(g_work, "_run.raw")
        err = T.compare(fx, raw)
    result(name, err)
    return not err


def write(name, data):
    path = os.path.join(g_work, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


# ---------------------------------------------------------------------------
# block formats through the dds / blp / ftex containers
# ---------------------------------------------------------------------------

def test_dds_blocks(flt):
    for fmt, dxgi in DXGI.items():
        if flt and flt not in ("dds", fmt):
            continue
        tol = 1 if "bc6h" in fmt else 0  # Pillow's BC6H interpolation rounding, see oracle_textures.add
        for (w, h, seed) in ((16, 16, 1), (13, 7, 2), (1, 1, 3), (40, 36, 4)):
            data, exp = T.block_data(fmt, w, h, seed)
            p = write("fu_%s_%dx%d_dx10.dds" % (fmt, w, h), dds_dx10(dxgi, w, h, data))
            check("dds %s %dx%d dx10" % (fmt, w, h), p, "dds", w, h, exp, tol)
            ccs = FOURCC.get(fmt, [])
            for cc in ([ccs] if isinstance(ccs, bytes) else ccs):
                p = write("fu_%s_%dx%d_%s.dds" % (fmt, w, h, cc.decode()), dds_fourcc(cc, w, h, data))
                check("dds %s %dx%d %s" % (fmt, w, h, cc.decode()), p, "dds", w, h, exp, tol)
        # three mip levels: 12x20, 6x10, 3x5
        levels = [T.block_data(fmt, 12 >> k, 20 >> k, 10 + k) for k in range(3)]
        p = write("fu_%s_mips.dds" % fmt, dds_dx10(dxgi, 12, 20, b"".join(d for d, _ in levels), mips=3))
        for k in range(3):
            check("dds %s mip %d" % (fmt, k), p, "dds", 12 >> k, 20 >> k, levels[k][1], tol, frame=k)


def pillow_rgba(data):
    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.size, im.convert("RGBA").tobytes()
    except Exception as e:  # noqa: BLE001 - any Pillow failure is a mismatch
        return (0, 0), ("Pillow: %s" % e).encode()


def test_blp_ftex(flt):
    for (w, h, seed) in ((22, 14, 5), (16, 16, 6), (5, 3, 7)):
        if not flt or flt == "blp":
            for fmt, aenc, depth in (("bc1", 0, 1), ("bc2", 1, 8), ("bc3", 7, 8)):
                data, exp = T.block_data(fmt, w, h, seed)
                hdr = b"BLP2" + struct.pack("<IBBBB", 1, 2, depth, aenc, 0) + struct.pack("<II", w, h)
                hdr += struct.pack("<16I", 148 + 1024, *([0] * 15)) + struct.pack("<16I", len(data), *([0] * 15)) + b"\0" * 1024
                p = write("fu_blp2_%s_%dx%d.blp" % (fmt, w, h), hdr + data)
                check("blp %s %dx%d vs Pillow DDS" % (fmt, w, h), p, "blp", w, h, exp)
        if not flt or flt == "ftex":
            data, exp = T.block_data("bc1", w, h, seed + 100)
            ft = b"FTEX" + struct.pack("<IIIIIII", 1, w, h, 1, 1, 0, 32) + struct.pack("<I", len(data)) + data
            p = write("fu_ftex_%dx%d.ftc" % (w, h), ft)
            if check("ftex dxt1 %dx%d vs Pillow DDS" % (w, h), p, "ftex", w, h, exp):
                size, px = pillow_rgba(ft)
                check("ftex dxt1 %dx%d vs Pillow FTEX" % (w, h), p, "ftex", size[0], size[1], px)


# ---------------------------------------------------------------------------
# multi-frame encoders
# ---------------------------------------------------------------------------

def page(w, h, kind, seed):
    """RGBA page: kind 'bw', 'grey', 'rgb' or 'rgba'."""
    px = bytearray(w * h * 4)
    for y in range(h):
        for x in range(w):
            k = x * 7 + y * 13 + seed * 31
            if kind == "bw":
                c = (255,) * 3 if (x // 2 + y + seed) & 1 else (0,) * 3
            elif kind == "grey":
                c = (k & 255,) * 3
            else:
                c = (k & 255, (k * 3) & 255, (x * 255) // max(1, w - 1))
            a = (k * 5) & 255 if kind == "rgba" else 255
            px[(y * w + x) * 4:(y * w + x) * 4 + 4] = bytes(c + (a,))
    return bytes(px)


def make_tiff(name, pages):
    """Multi-page TIFF written by Pillow from (w, h, rgba) pages."""
    ims = [Image.frombytes("RGBA", (w, h), px) for w, h, px in pages]
    path = os.path.join(g_work, name)
    ims[0].save(path, format="TIFF", save_all=True, append_images=ims[1:], compression="raw")
    return path


def save_frames(src, dst, *opts):
    txt = os.path.join(g_work, "_save.txt")
    if os.path.exists(dst):
        os.remove(dst)
    rc, text = T.run_capped([g_save] + list(opts) + [src, dst], txt)
    return None if rc == 0 else "xxvis_save_frames exit %d: %s" % (rc, text[:120])


def ffmpeg_first(path, w, h):
    """RGBA of the first image ffmpeg decodes from the file (None when ffmpeg is missing or fails)."""
    if not os.path.exists(FFMPEG):
        return None
    out = os.path.join(g_work, "_ff.rgba")
    if os.path.exists(out):
        os.remove(out)
    T.run_capped([FFMPEG, "-v", "error", "-y", "-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", out], os.path.join(g_work, "_ff.txt"))
    try:
        with open(out, "rb") as f:
            data = f.read(w * h * 4 + 1)
    except OSError:
        return None
    return data if len(data) == w * h * 4 else None


def composite_black(px):
    out = bytearray(px)
    for i in range(0, len(out), 4):
        a = out[i + 3]
        out[i], out[i + 1], out[i + 2], out[i + 3] = out[i] * a // 255, out[i + 1] * a // 255, out[i + 2] * a // 255, 255
    return bytes(out)


def round_trip(name, codec, ext, pages, magic=None, pillow_first=True, ffmpeg=False, opts=(), want=None):
    """Pages -> TIFF (Pillow) -> <ext> with every frame (tool under test) -> frames (decoder under test)."""
    src = make_tiff("fu_%s_src.tif" % name, pages)
    dst = os.path.join(g_work, "fu_%s.%s" % (name, ext))
    err = save_frames(src, dst, *opts)
    if err:
        result(name + " save", err)
        return
    with open(dst, "rb") as f:
        blob = f.read(1 << 24)
    if magic is not None:
        # one type for the whole file: every image header starts with the same magic
        result(name + " magic", None if blob[:2] == magic else "file starts with %r, expected %r" % (blob[:2], magic))
    want = pages if want is None else want
    n = frame_count(dst)
    result(name + " frame count", None if n == len(want) else "%d frames, expected %d" % (n, len(want)))
    for i, (w, h, px) in enumerate(want[:max(n, 0)]):
        check("%s frame %d" % (name, i), dst, codec, w, h, px, frame=i)
    w, h, px = want[0]
    if pillow_first:
        size, got = pillow_rgba(blob)
        result(name + " Pillow first image", None if (size == (w, h) and got == px) else "Pillow reads %s, differs from frame 0" % (size,))
    if ffmpeg:
        got = ffmpeg_first(dst, w, h)
        if got is None:
            result(name + " ffmpeg first image", "ffmpeg did not decode a %dx%d image" % (w, h))
        else:
            result(name + " ffmpeg first image", None if got == px else "ffmpeg's first image differs from frame 0")


def test_multiframe(flt):
    if not flt or flt == "pnm":
        sizes = ((9, 5), (3, 7), (16, 1), (1, 1))
        for kind, magic in (("bw", b"P4"), ("grey", b"P5"), ("rgb", b"P6"), ("rgba", b"P7")):
            pages = [(w, h, page(w, h, kind, i)) for i, (w, h) in enumerate(sizes)]
            # ffmpeg's pam decoder is exact for RGB_ALPHA too
            round_trip("pnm_" + kind, "pnm", "pnm", pages, magic=magic, pillow_first=kind != "rgba", ffmpeg=True)
        # mixed contents: the smallest type that holds every frame (P6)
        kinds = ("bw", "grey", "rgb", "bw")
        pages = [(w, h, page(w, h, kinds[i], i)) for i, (w, h) in enumerate(sizes)]
        round_trip("pnm_mixed", "pnm", "pnm", pages, magic=b"P6", ffmpeg=True)
        # plain types hold one image: the selected (default: first) frame only
        round_trip("pnm_plain", "pnm", "pnm", pages, magic=b"P1", opts=("--ascii",), want=pages[:1])
        # one frame asked for: unchanged single-image file
        round_trip("pnm_frame2", "pnm", "pnm", pages, magic=b"P6", opts=("--frame", "2"), want=pages[2:3])
    if not flt or flt == "dds":
        chain = [(12 >> k or 1, 20 >> k or 1, page(12 >> k or 1, 20 >> k or 1, "rgba", k)) for k in range(5)]  # 12x20 .. 1x1
        round_trip("dds_mipchain", "dds", "dds", chain)
        slices = [(8, 6, page(8, 6, "rgba", i)) for i in range(3)]
        round_trip("dds_array", "dds", "dds", slices)
        cube = []
        for s in range(2):
            cube += [(8 >> k, 4 >> k or 1, page(8 >> k, 4 >> k or 1, "rgb", s * 4 + k)) for k in range(4)]  # 8x4 4x2 2x1 1x1, twice
        round_trip("dds_array_mips", "dds", "dds", cube)
        loose = [(8, 8, page(8, 8, "rgb", 1)), (5, 5, page(5, 5, "rgb", 2)), (8, 8, page(8, 8, "rgb", 3))]
        round_trip("dds_loose", "dds", "dds", loose, want=loose[:1])  # not a DDS frame set: the selected frame only


def main():
    global g_work, g_dump, g_save
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) < 3:
        print(__doc__)
        return 1
    g_dump, g_save, g_work = os.path.abspath(args[0]), os.path.abspath(args[1]), os.path.abspath(args[2])
    flt = args[3] if len(args) > 3 else ""
    os.makedirs(g_work, exist_ok=True)
    for name, fn in (("blocks", test_dds_blocks), ("blp/ftex", test_blp_ftex), ("multiframe", test_multiframe)):
        before = (g_pass, g_fail)
        if name == "multiframe" and not os.path.exists(g_save):
            print("multiframe: xxvis_save_frames not found, skipped")
            continue
        fn(flt)
        print("%-10s %d passed, %d failed" % (name, g_pass - before[0], g_fail - before[1]))
        sys.stdout.flush()
    print("oracle_fu_codecs: %d passed, %d failed" % (g_pass, g_fail))
    return 1 if g_fail else 0


if __name__ == "__main__":
    sys.exit(main())
