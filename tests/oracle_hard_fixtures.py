# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Fixture generators for oracle_hard.py.  Each generator returns Fixture
objects whose `expect` pixels come from an independent decoder."""
import os
import struct
from hard_run import capped

import numpy as np
from PIL import Image

import oracle_hard_exr as xw
from oracle_hard import FFMPEG, Fixture, base_rgba, noise_rgba, photo_rgba

GENERATORS = []


def generator(*tags):
    def deco(fn):
        fn.tags = tags
        GENERATORS.append(fn)
        return fn
    return deco


def ffmpeg(args, timeout=120):
    """args ending in "-": the raw output goes to a temporary file and comes back as .stdout (at most 64 MB)."""
    import tempfile
    args = list(args)
    tmp = None
    if args and args[-1] == "-":
        tmp = os.path.join(tempfile.gettempdir(), "xx_hard_ff_%d.raw" % os.getpid())
        args[-1] = tmp
    rc, text = capped([FFMPEG, "-hide_banner", "-loglevel", "error", "-y"] + args, timeout=timeout)
    if rc != 0:
        raise RuntimeError("ffmpeg %s: %s" % (" ".join(args), text[:400]))
    r = _FFResult()
    if tmp:
        with open(tmp, "rb") as f:
            r.stdout = f.read(64 << 20)
        os.remove(tmp)
    return r


class _FFResult(object):
    stdout = b""


def pil_rgba(path, frame=0):
    def load():
        im = Image.open(path)
        im.seek(frame)
        if im.mode.startswith("I;16") or im.mode == "I":
            im = im.convert("I").point(lambda v: v * (1.0 / 256)).convert("L")  # keep the high byte
        return np.asarray(im.convert("RGBA"))
    return load


# =========================================================================== OpenEXR

def exr_tonemap(rgb, a):
    """What the codec documents: straight alpha, clamp(v ^ (1 / 2.2)) * 255."""
    rgb = rgb.astype(np.float32).copy()
    h, w = rgb.shape[:2]
    out = np.zeros((h, w, 4), np.uint8)
    if a is None:
        out[:, :, 3] = 255
    else:
        a = a.astype(np.float32).copy()
        a[~(a >= 0)] = 0
        a[a > 1] = 1
        m = (a > 0) & (a < 1)
        rgb[m] = rgb[m] / a[m][:, None]
        out[:, :, 3] = (a * np.float32(255) + np.float32(0.5)).astype(np.uint8)
    v = rgb.astype(np.float64)
    with np.errstate(invalid="ignore"):
        pos = v > 0
        t = np.zeros_like(v)
        t[pos] = np.floor(np.power(np.minimum(v[pos], 1.0), 1.0 / 2.2) * 255.0 + 0.5)
        t[v >= 1] = 255
    out[:, :, :3] = t.astype(np.uint8)
    return out


def exr_ref_cv2(path):
    """Reference pixels: OpenCV's OpenEXR decodes the floats, then the documented tone map."""
    def load():
        import cv2
        m = cv2.imread(path, cv2.IMREAD_UNCHANGED)
        if m is None:
            raise RuntimeError("OpenCV cannot read " + path)
        if m.ndim == 2:
            return exr_tonemap(np.stack([m, m, m], axis=2), None)
        if m.shape[2] == 4:
            return exr_tonemap(m[:, :, 2::-1], m[:, :, 3])
        return exr_tonemap(m[:, :, 2::-1], None)
    return load


def exr_ref_ffmpeg(path, w, h):
    """Reference pixels from ffmpeg's EXR decoder (used where OpenCV refuses the file)."""
    def load():
        r = ffmpeg(["-i", path, "-f", "rawvideo", "-pix_fmt", "gbrapf16le", "-"])  # its native format for HALF: no conversion
        a = np.frombuffer(r.stdout, dtype="<f2").reshape(4, h, w).astype(np.float32)
        return exr_tonemap(np.stack([a[2], a[0], a[1]], axis=2), a[3])
    return load


def exr_float_image(w, h, seed=5):
    """RGBA float picture: smooth areas, flat blocks, noise, values above 1, zeros, negatives."""
    rng = np.random.RandomState(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    r = 0.5 + 0.5 * np.sin(x / 9.0) * np.cos(y / 7.0)
    g = (x + y) / (w + h) * 1.6
    b = 0.4 + 0.4 * np.cos(x / 5.0 + y / 17.0)
    a = 0.5 + 0.5 * np.sin(x / 11.0) * np.sin(y / 9.0)
    img = np.stack([r, g, b, a], axis=2).astype(np.float32)
    img[: h // 3, : w // 3, :3] += rng.normal(0, 0.08, (h // 3, w // 3, 3)).astype(np.float32)
    img[h // 2: h // 2 + 12, w // 4: w // 4 + 17, :3] = (0.25, 0.5, 2.5)  # flat block (B44A 3-byte blocks)
    img[2:6, 2:9, :3] = 0.0
    img[8:11, 3:7, 0] = -0.25
    img[h - 9: h - 3, w - 20: w - 4, 3] = 0.0
    img[h - 18: h - 10, w - 20: w - 4, 3] = 1.0
    img[:, :, 3] = np.clip(img[:, :, 3], 0, 1)
    return img


@generator("exr")
def gen_exr(work):
    import cv2
    out = []
    why = "pow() rounding at .5 boundaries"
    img = exr_float_image(71, 53)
    big = exr_float_image(203, 131, seed=9)
    bgra = np.ascontiguousarray(img[:, :, [2, 1, 0, 3]])
    comps = [("none", 0), ("rle", 1), ("zips", 2), ("zip", 3), ("piz", 4), ("pxr24", 5), ("b44", 6), ("b44a", 7)]
    for cname, cid in comps:
        for tname, tid in (("half", 1), ("float", 2)):
            p = os.path.join(work, "exr_cv_%s_%s.exr" % (cname, tname))
            if not cv2.imwrite(p, bgra, [cv2.IMWRITE_EXR_TYPE, tid, cv2.IMWRITE_EXR_COMPRESSION, cid]):
                raise RuntimeError("OpenCV cannot write " + p)
            out.append(Fixture("exr_cv_%s_%s_rgba" % (cname, tname), p, exr_ref_cv2(p), 1, why))
    # RGB without alpha, gray (Y), a larger picture (more wavelet levels, several 32-line blocks)
    for cname, cid in (("zip", 3), ("piz", 4), ("b44", 6), ("pxr24", 5)):
        p = os.path.join(work, "exr_cv_%s_rgb_big.exr" % cname)
        cv2.imwrite(p, np.ascontiguousarray(big[:, :, [2, 1, 0]]), [cv2.IMWRITE_EXR_TYPE, 1, cv2.IMWRITE_EXR_COMPRESSION, cid])
        out.append(Fixture("exr_cv_%s_half_rgb_big" % cname, p, exr_ref_cv2(p), 1, why))
        p = os.path.join(work, "exr_cv_%s_gray.exr" % cname)
        cv2.imwrite(p, np.ascontiguousarray(big[:, :, 1]), [cv2.IMWRITE_EXR_TYPE, 1, cv2.IMWRITE_EXR_COMPRESSION, cid])
        out.append(Fixture("exr_cv_%s_half_gray" % cname, p, exr_ref_cv2(p), 1, why))
    p = os.path.join(work, "exr_cv_piz_float_big.exr")
    cv2.imwrite(p, np.ascontiguousarray(big[:, :, [2, 1, 0]]), [cv2.IMWRITE_EXR_TYPE, 2, cv2.IMWRITE_EXR_COMPRESSION, 4])
    out.append(Fixture("exr_cv_piz_float_rgb_big", p, exr_ref_cv2(p), 1, why))
    # 8-bit-like content: few distinct values, so the PIZ bitmap / LUT and the 14-bit wavelet path are used
    q = (np.round(big[:, :, :3] * 16) / 16).astype(np.float32)
    p = os.path.join(work, "exr_cv_piz_quant.exr")
    cv2.imwrite(p, np.ascontiguousarray(q[:, :, ::-1]), [cv2.IMWRITE_EXR_TYPE, 1, cv2.IMWRITE_EXR_COMPRESSION, 4])
    out.append(Fixture("exr_cv_piz_half_quantized", p, exr_ref_cv2(p), 1, why))
    flat = np.full((40, 50, 3), 0.375, np.float32)
    p = os.path.join(work, "exr_cv_piz_flat.exr")
    cv2.imwrite(p, flat, [cv2.IMWRITE_EXR_TYPE, 1, cv2.IMWRITE_EXR_COMPRESSION, 4])
    out.append(Fixture("exr_cv_piz_half_flat", p, exr_ref_cv2(p), 1, why))

    # ffmpeg's own EXR encoder (a second, independent writer)
    rawp = os.path.join(work, "exr_src.gbrapf32le")
    with open(rawp, "wb") as f:
        for c in (1, 2, 0, 3):
            f.write(img[:, :, c].astype("<f4").tobytes())
    for cname in ("none", "rle", "zip1", "zip16"):
        for fmt in ("half", "float"):
            p = os.path.join(work, "exr_ff_%s_%s.exr" % (cname, fmt))
            ffmpeg(["-f", "rawvideo", "-pix_fmt", "gbrapf32le", "-s", "71x53", "-i", rawp, "-frames:v", "1", "-c:v", "exr", "-compression", cname, "-format", fmt, p])
            out.append(Fixture("exr_ff_%s_%s_rgba" % (cname, fmt), p, exr_ref_cv2(p), 1, why))

    # written from the specification (oracle_hard_exr.py), decoded by OpenCV for the reference
    h, w = img.shape[:2]
    R, G, B, A = (img[:, :, i] for i in range(4))

    def chans(typ, alpha=True):
        c = [("R", typ, 1, 1, R), ("G", typ, 1, 1, G), ("B", typ, 1, 1, B)]
        if alpha:
            c.append(("A", typ, 1, 1, A))
        return c
    dw = (0, 0, w - 1, h - 1)
    spec = [
        ("exr_py_tiled_none_half", [xw.Part(chans(xw.HALF), xw.NONE, dw, tiled=(16, 16))]),
        ("exr_py_tiled_zip_float", [xw.Part(chans(xw.FLOAT), xw.ZIP, dw, tiled=(32, 24))]),
        ("exr_py_tiled_rle_half", [xw.Part(chans(xw.HALF, False), xw.RLE, dw, tiled=(20, 64))]),
        ("exr_py_tiled_pxr24_half", [xw.Part(chans(xw.HALF), xw.PXR24, dw, tiled=(64, 13))]),
        ("exr_py_tiled_onetile", [xw.Part(chans(xw.HALF), xw.ZIP, dw, tiled=(128, 128))]),
        ("exr_py_offset_window_zip", [xw.Part(chans(xw.HALF), xw.ZIP, (-13, 7, -13 + w - 1, 7 + h - 1), display_window=(0, 0, 99, 99))]),
        ("exr_py_offset_window_tiled", [xw.Part(chans(xw.HALF), xw.ZIPS, (5, -9, 5 + w - 1, -9 + h - 1), tiled=(16, 16), display_window=(0, 0, 99, 99))]),
        ("exr_py_decreasing_y_rle", [xw.Part(chans(xw.HALF), xw.RLE, dw, line_order=1)]),
        ("exr_py_mixed_types_zip", [xw.Part([("R", xw.HALF, 1, 1, R), ("G", xw.FLOAT, 1, 1, G), ("B", xw.HALF, 1, 1, B), ("A", xw.FLOAT, 1, 1, A)], xw.ZIP, dw)]),
        ("exr_py_mixed_types_pxr24", [xw.Part([("R", xw.HALF, 1, 1, R), ("G", xw.HALF, 1, 1, G), ("B", xw.HALF, 1, 1, B), ("Z", xw.UINT, 1, 1, (G * 1000).astype(np.uint32))], xw.PXR24, dw)]),
        ("exr_py_extra_channels", [xw.Part(chans(xw.HALF) + [("Z", xw.FLOAT, 1, 1, G * 100), ("diffuse.R", xw.HALF, 1, 1, B), ("AA", xw.HALF, 1, 1, R)], xw.ZIPS, dw)]),
    ]
    for name, parts in spec:
        p = os.path.join(work, name + ".exr")
        xw.write_exr(p, parts)
        out.append(Fixture(name, p, exr_ref_cv2(p), 1, why))

    # UINT channels: 0 and 1 survive the tone map, so use a 0/1 pattern plus large values
    u = ((np.mgrid[0:h, 0:w][0] // 5 + np.mgrid[0:h, 0:w][1] // 7) % 3).astype(np.uint32)
    for cname, cid in (("none", xw.NONE), ("zip", xw.ZIP), ("rle", xw.RLE), ("pxr24", xw.PXR24)):
        name = "exr_py_uint_%s" % cname
        p = os.path.join(work, name + ".exr")
        xw.write_exr(p, [xw.Part([("R", xw.UINT, 1, 1, u), ("G", xw.UINT, 1, 1, (u == 1).astype(np.uint32)), ("B", xw.UINT, 1, 1, u * 70000)], cid, dw)])
        out.append(Fixture(name, p, exr_ref_cv2(p), 1, why))

    # multi-part: OpenCV refuses multi-part files, ffmpeg decodes the first part (frame 0); the second part has no independent reader here, so its
    # reference is the tone map of the source floats (weaker: it proves the part walk, not a second decoder)
    p = os.path.join(work, "exr_py_multipart.exr")
    img2 = exr_float_image(40, 30, seed=11)
    xw.write_exr(p, [xw.Part(chans(xw.HALF), xw.ZIP, dw, name="first"),
                     xw.Part([("R", xw.FLOAT, 1, 1, img2[:, :, 0]), ("G", xw.FLOAT, 1, 1, img2[:, :, 1]), ("B", xw.FLOAT, 1, 1, img2[:, :, 2])], xw.ZIPS, (0, 0, 39, 29), tiled=(16, 16), name="second")])
    out.append(Fixture("exr_py_multipart_part0", p, exr_ref_ffmpeg(p, w, h), 1, why, meta={"frames": 2}))
    out.append(Fixture("exr_py_multipart_part1_src", p, exr_tonemap(img2[:, :, :3], None), 1, why + "; reference = source floats", frame=1))
    return out


# =========================================================================== PGX

def write_pgx(path, arr, prec, signed, big):
    h, w = arr.shape
    nbytes = 1 if prec <= 8 else 2 if prec <= 16 else 4
    dt = (">" if big else "<") + ("i" if signed else "u") + str(nbytes)
    with open(path, "wb") as f:
        f.write(("PG %s %s%d %d %d\n" % ("ML" if big else "LM", "-" if signed else "+", prec, w, h)).encode())
        f.write(arr.astype(dt).tobytes())


@generator("pgx")
def gen_pgx(work):
    out = []
    w, h = 37, 29
    y, x = np.mgrid[0:h, 0:w]
    for prec, signed, big in ((8, False, True), (8, True, True), (1, False, True), (4, False, True), (12, False, True), (12, True, False), (16, False, False),
                              (16, True, True), (10, False, False)):
        full = 1 << prec
        v = ((x * 37 + y * 101 + (x * y)) % full).astype(np.int64)
        if signed:
            v -= full // 2
        name = "pgx_%s%d_%s" % ("s" if signed else "u", prec, "be" if big else "le")
        p = os.path.join(work, name + ".pgx")
        write_pgx(p, v, prec, signed, big)

        def ref(p=p, prec=prec):
            # ffmpeg's pgx decoder: samples offset to unsigned and shifted up to 8 / 16 bits
            fmt = "gray" if prec <= 8 else "gray16le"
            r = ffmpeg(["-f", "pgx_pipe", "-i", p, "-f", "rawvideo", "-pix_fmt", fmt, "-"])
            a = np.frombuffer(r.stdout, dtype=np.uint8 if prec <= 8 else "<u2").astype(np.int64).reshape(h, w)
            s = a >> ((8 if prec <= 8 else 16) - prec)
            mx = (1 << prec) - 1
            g = ((s * 255 + mx // 2) // mx).astype(np.uint8)
            return np.stack([g, g, g, np.full_like(g, 255)], axis=2)
        if big or prec <= 8:
            out.append(Fixture(name, p, ref, 0, "exact: v * 255 / max of ffmpeg's samples"))
        else:
            # ffmpeg's decoder reads "LM" files as big endian (checked: it returns the byte-swapped samples), so
            # the little-endian files have no independent reader: reference = source samples
            u = v + (full // 2 if signed else 0)
            mx = full - 1
            g = ((u * 255 + mx // 2) // mx).astype(np.uint8)
            out.append(Fixture(name + "_src", p, np.stack([g, g, g, np.full_like(g, 255)], axis=2), 0, "exact; reference = source samples"))
    # 24-bit precision: no independent reader (ffmpeg stops at 16); reference from the source samples
    v = ((x * 3700001 + y * 1010101) % (1 << 24)).astype(np.int64)
    p = os.path.join(work, "pgx_u24_be.pgx")
    write_pgx(p, v, 24, False, True)
    mx = (1 << 24) - 1
    g = ((v * 255 + mx // 2) // mx).astype(np.uint8)
    out.append(Fixture("pgx_u24_be_src", p, np.stack([g, g, g, np.full_like(g, 255)], axis=2), 0, "exact; reference = source samples"))
    return out


# =========================================================================== JPEG 2000

@generator("jp2", "j2k")
def gen_jp2(work):
    out = []
    base = base_rgba()
    photo = photo_rgba()
    noise = noise_rgba(53, 41)
    big = photo_rgba(301, 233, seed=8)

    def add(name, im, tol, why, ext="jp2", **kw):
        p = os.path.join(work, "%s.%s" % (name, ext))
        try:
            im.save(p, **kw)
        except Exception as e:  # an option combination OpenJPEG refuses: say so, it is not a codec result
            print("NOTE  Pillow cannot write %s: %s" % (name, str(e)[:80]))
            return
        out.append(Fixture(name, p, pil_rgba(p), tol, why))
    ex = "lossless 5/3: exact"
    lossy = "9/7 float arithmetic and rounding differ from OpenJPEG"
    # reversible, every Pillow mode
    add("jp2_lossless_rgb", base.convert("RGB"), 0, ex)
    add("jp2_lossless_rgba", base, 0, ex)
    add("jp2_lossless_gray", base.convert("L"), 0, ex)
    add("jp2_lossless_la", base.convert("LA"), 0, ex)
    add("jp2_lossless_noise_rgba", noise, 0, ex)
    add("jp2_lossless_gray16", Image.fromarray((np.asarray(photo.convert("L")).astype(np.uint16) * 257 ^ 0x1234), "I;16"), 0, ex + " (high byte)")
    add("jp2_lossless_nomct", base.convert("RGB"), 0, ex, mct=0)
    add("jp2_lossless_big", big.convert("RGB"), 0, ex)
    add("j2k_lossless_rgb_codestream", base.convert("RGB"), 0, ex, ext="j2k", no_jp2=True)
    add("j2k_lossless_rgba_codestream", base, 0, ex, ext="j2k", no_jp2=True)
    add("j2k_lossless_la_codestream", base.convert("LA"), 0, ex, ext="j2k", no_jp2=True)
    for name, size in (("1x1", (1, 1)), ("1x9", (1, 9)), ("9x1", (9, 1)), ("2x3", (2, 3)), ("5x5", (5, 5)), ("33x17", (33, 17))):
        add("jp2_lossless_tiny_" + name, noise.crop((0, 0) + size).convert("RGB"), 0, ex)
    # resolutions, code-blocks, precincts
    for nres in (1, 2, 3, 6, 8):
        add("jp2_lossless_res%d" % nres, big.convert("RGB"), 0, ex, num_resolutions=nres)
    for cb in ((4, 4), (8, 64), (64, 8), (16, 16), (32, 32), (64, 64), (1024, 4), (4, 1024)):
        add("jp2_lossless_cblk%dx%d" % cb, big.convert("RGB"), 0, ex, codeblock_size=cb)
    for ps, cb in (((64, 64), (32, 32)), ((128, 32), (16, 16)), ((32, 32), (16, 16)), ((256, 256), (64, 64))):
        add("jp2_lossless_prec%dx%d" % ps, big.convert("RGB"), 0, ex, precinct_size=ps, codeblock_size=cb)
    # tiles, offsets
    for ts in ((64, 64), (100, 50), (37, 41), (301, 233), (300, 232)):
        add("jp2_lossless_tile%dx%d" % ts, big, 0, ex, tile_size=ts)
    add("jp2_lossless_offset", big.convert("RGB"), 0, ex, offset=(13, 7), tile_offset=(5, 3), tile_size=(64, 48))
    add("jp2_lossless_offset_odd", big.convert("RGB"), 0, ex, offset=(1, 1), num_resolutions=5)
    add("jp2_lossless_offset_notile", noise.convert("L"), 0, ex, offset=(3, 5))
    # progression orders with precincts, layers and tiles
    for prog in ("LRCP", "RLCP", "RPCL", "PCRL", "CPRL"):
        add("jp2_lossless_%s" % prog.lower(), big, 0, ex, progression=prog, precinct_size=(64, 64), codeblock_size=(16, 16), tile_size=(128, 128),
            quality_mode="rates", quality_layers=[40, 10, 0])
        add("jp2_lossless_%s_notile" % prog.lower(), big.convert("RGB"), 0, ex, progression=prog, precinct_size=(32, 32), codeblock_size=(16, 16),
            quality_mode="rates", quality_layers=[30, 5, 0], num_resolutions=4)
        add("jp2_lossy_%s" % prog.lower(), big, 2, lossy, irreversible=True, progression=prog, precinct_size=(128, 128), tile_size=(160, 120),
            quality_mode="rates", quality_layers=[60, 20, 8])
    # irreversible
    add("jp2_lossy_rgb_q10", photo.convert("RGB"), 2, lossy, irreversible=True, quality_mode="rates", quality_layers=[10])
    add("jp2_lossy_rgb_q40", big.convert("RGB"), 2, lossy, irreversible=True, quality_mode="rates", quality_layers=[40])
    add("jp2_lossy_rgba_db", big, 2, lossy, irreversible=True, quality_mode="dB", quality_layers=[30, 38, 46])
    add("jp2_lossy_gray", big.convert("L"), 2, lossy, irreversible=True, quality_mode="rates", quality_layers=[15])
    add("jp2_lossy_nomct", big.convert("RGB"), 2, lossy, irreversible=True, mct=0, quality_mode="rates", quality_layers=[12])
    add("jp2_lossy_max", photo.convert("RGB"), 2, lossy, irreversible=True)
    add("jp2_lossy_gray16", Image.fromarray((np.asarray(big.convert("L")).astype(np.uint16) * 200 + 77), "I;16"), 2, lossy + " (high byte)", irreversible=True,
        quality_mode="rates", quality_layers=[4])
    add("jp2_lossy_res1", photo.convert("RGB"), 2, lossy, irreversible=True, num_resolutions=1, quality_mode="rates", quality_layers=[5])
    add("jp2_lossy_tiles_odd", big.convert("RGB"), 2, lossy, irreversible=True, tile_size=(37, 41), quality_mode="rates", quality_layers=[8])
    add("jp2_lossy_offset", big.convert("RGB"), 2, lossy, irreversible=True, offset=(13, 7), tile_offset=(5, 3), tile_size=(64, 48), quality_mode="rates", quality_layers=[8])
    add("j2k_lossy_codestream", big.convert("RGB"), 2, lossy, ext="j2k", no_jp2=True, irreversible=True, quality_mode="rates", quality_layers=[20])
    # lossy truncation of a reversible stream (quality layers end before the last bit-plane)
    add("jp2_reversible_truncated_layers", big.convert("RGB"), 1, "5/3 with truncated bit-planes: integer, should be exact", quality_mode="rates", quality_layers=[30, 12])
    for mode in ("CMYK", "YCbCr", "P"):
        try:
            src = base.convert("RGB").quantize(64) if mode == "P" else base.convert(mode)
            add("jp2_lossless_mode_%s" % mode.lower(), src, 3 if mode != "P" else 0, "colour conversion rounding" if mode != "P" else ex)
        except Exception as e:
            print("NOTE  Pillow cannot write JPEG 2000 mode %s: %s" % (mode, str(e)[:80]))
    try:
        add("jp2_lossless_signed16", Image.fromarray((np.asarray(photo.convert("L")).astype(np.uint16) * 100), "I;16"), 0, ex, signed=True)
    except Exception as e:
        print("NOTE  Pillow cannot write signed JPEG 2000: %s" % str(e)[:80])

    # ffmpeg's native encoder: SOP / EPH markers, its own tile and layer structure, subsampled chroma
    srcp = os.path.join(work, "j2k_src.png")
    big.convert("RGB").save(srcp)
    srca = os.path.join(work, "j2k_src_alpha.png")
    big.save(srca)

    def ff(name, pix, args, ext="j2k", ref=None, tol=0, why=ex):
        p = os.path.join(work, "%s.%s" % (name, ext))
        ffmpeg(["-i", srca if pix in ("ya8", "rgba") else srcp, "-frames:v", "1", "-c:v", "jpeg2000", "-pix_fmt", pix] + args + [p])
        out.append(Fixture(name, p, ref(p) if ref else pil_rgba(p), tol, why))

    def yuv_ref(pix, sx, sy):
        def make(p):
            def load():
                # ffmpeg's own decoder gives the component samples; replicate the chroma and convert like the codec documents
                r = ffmpeg(["-c:v", "jpeg2000", "-i", p, "-f", "rawvideo", "-pix_fmt", pix, "-"])
                w, h = big.size
                cw, ch = (w + sx - 1) // sx, (h + sy - 1) // sy
                a = np.frombuffer(r.stdout, dtype=np.uint8)
                Y = a[:w * h].reshape(h, w).astype(np.float64)
                U = a[w * h:w * h + cw * ch].reshape(ch, cw).astype(np.float64)
                V = a[w * h + cw * ch:w * h + 2 * cw * ch].reshape(ch, cw).astype(np.float64)
                yy, xx = np.mgrid[0:h, 0:w]
                U = U[yy // sy, xx // sx] - 128
                V = V[yy // sy, xx // sx] - 128
                rgb = np.stack([Y + 1.402 * V, Y - 0.344136 * U - 0.714136 * V, Y + 1.772 * U], axis=2)
                rgb = np.clip(np.floor(rgb + 0.5), 0, 255).astype(np.uint8)
                return np.dstack([rgb, np.full((h, w), 255, np.uint8)])
            return load
        return make
    ff("j2k_ff_rgb_53", "rgb24", ["-pred", "dwt53"])
    ff("j2k_ff_rgb_53_sop_eph", "rgb24", ["-pred", "dwt53", "-sop", "1", "-eph", "1"])
    ff("j2k_ff_gray_53_tiles", "gray", ["-pred", "dwt53", "-tile_width", "64", "-tile_height", "48"])
    ff("j2k_ff_rgb_97", "rgb24", ["-pred", "dwt97int", "-q:v", "4"], tol=2, why=lossy)
    ff("j2k_ff_rgb_97_layers", "rgb24", ["-pred", "dwt97int", "-layer_rates", "100,10,1", "-sop", "1", "-eph", "1", "-prog", "rpcl"], tol=2, why=lossy)
    ff("jp2_ff_rgb_53_jp2", "rgb24", ["-pred", "dwt53", "-format", "jp2"], ext="jp2")
    for pix, sx, sy in (("yuv420p", 2, 2), ("yuv422p", 2, 1), ("yuv444p", 1, 1), ("yuv410p", 4, 4), ("yuv411p", 4, 1), ("yuv440p", 1, 2)):
        ff("j2k_ff_%s_53" % pix, pix, ["-pred", "dwt53"], ref=yuv_ref(pix, sx, sy), tol=1 if sx * sy > 1 else 255,
           why="YCbCr to RGB rounding" if sx * sy > 1 else "yuv444 without a colour box is shown as RGB: only decodability is checked")
    ff("j2k_ff_yuv420p_97_sop", "yuv420p", ["-pred", "dwt97int", "-q:v", "3", "-sop", "1", "-eph", "1"], ref=yuv_ref("yuv420p", 2, 2), tol=3, why=lossy + " + YCbCr rounding")
    def deep_ref(pix, ncomp, prec):
        def make(p):
            def load():
                # ffmpeg's decoder gives the samples at full precision; the codec documents v >> (precision - 8)
                r = ffmpeg(["-c:v", "jpeg2000", "-i", p, "-f", "rawvideo", "-pix_fmt", pix, "-"])
                w, h = big.size
                a = (np.frombuffer(r.stdout, dtype="<u2").reshape(h, w, ncomp) >> (prec - 8)).astype(np.uint8)
                if ncomp == 1:
                    a = np.repeat(a, 3, axis=2)
                return np.dstack([a, np.full((h, w), 255, np.uint8)])
            return load
        return make
    # 16-bit RGB: Pillow rounds when it reduces to 8 bits, so ffmpeg's samples are the reference there;
    # 10 / 12-bit gray: ffmpeg's own decoder is one off against OpenJPEG on these lossless files (checked), so Pillow
    # (OpenJPEG, I;16 scaled to 16 bits, high byte) is the reference
    for pix, ncomp, prec, use_ff in (("gray16le", 1, 16, True), ("rgb48le", 3, 16, True), ("gray10le", 1, 10, False), ("gray12le", 1, 12, False)):
        ff("j2k_ff_%s_53" % pix, pix, ["-pred", "dwt53"], ref=deep_ref(pix, ncomp, prec) if use_ff else None)
        ff("j2k_ff_%s_97" % pix, pix, ["-pred", "dwt97int", "-q:v", "3"], ref=deep_ref(pix, ncomp, prec) if use_ff else None, tol=2, why=lossy)
    def rgba_ref(p):
        def load():
            r = ffmpeg(["-c:v", "jpeg2000", "-i", p, "-f", "rawvideo", "-pix_fmt", "rgba", "-"])
            return np.frombuffer(r.stdout, dtype=np.uint8).reshape(big.size[1], big.size[0], 4)
        return load
    for pix in ("ya8", "rgba"):  # Pillow refuses ffmpeg's gray + alpha code-stream; ffmpeg's decoder is the reference
        ff("j2k_ff_%s_53" % pix, pix, ["-pred", "dwt53"], ref=rgba_ref)
    return out


# =========================================================================== WebP

@generator("webp")
def gen_webp(work):
    """Written by Pillow's libwebp encoder, compared with Pillow's libwebp decoder.  Lossless must be exact; the lossy
    decoder follows RFC 6386 bit-exactly and uses the reference upsampling / colour conversion, so 0 is expected too."""
    out = []
    exact = "lossless (VP8L): bit-exact"
    lossy = "lossy VP8: bit-exact reconstruction and the reference's integer upsampling / YUV->RGB, so exact"
    pics = {"base": base_rgba(), "noise": noise_rgba(61, 47), "photo": photo_rgba(150, 113), "big": photo_rgba(403, 291, seed=5)}

    def add(name, im, why, **kw):
        p = os.path.join(work, "webp_%s.webp" % name)
        try:
            im.save(p, "WEBP", **kw)
        except Exception as e:  # a variant this Pillow build cannot write
            print("NOTE webp_%s not written: %s" % (name, str(e)[:80]))
            return
        out.append(Fixture("webp_" + name, p, pil_rgba(p), 0, why))

    for pn, im in pics.items():
        for method in (0, 3, 6):
            add("ll_%s_m%d" % (pn, method), im, exact, lossless=True, method=method, quality=40 + method * 10, exact=True)
        add("ll_%s_rgb" % pn, im.convert("RGB"), exact, lossless=True)
        add("ll_%s_notexact" % pn, im, exact, lossless=True, exact=False)
    # palette images (colour indexing transform, pixel packing for 2 / 4 / 16 colours)
    for ncol in (2, 3, 4, 9, 16, 17, 200):
        im = pics["photo"].convert("RGB").quantize(ncol).convert("RGB")
        add("ll_pal%d" % ncol, im, exact, lossless=True, method=4)
    add("ll_gray", pics["photo"].convert("L"), exact, lossless=True)
    add("ll_flat", Image.new("RGBA", (40, 30), (10, 200, 30, 128)), exact, lossless=True, exact=True)
    for name, size in (("1x1", (1, 1)), ("1x9", (1, 9)), ("9x1", (9, 1)), ("2x3", (2, 3)), ("17x33", (17, 33)), ("600x5", (600, 5))):
        add("ll_" + name, photo_rgba(size[0], size[1], seed=3), exact, lossless=True, exact=True)
        add("ly_" + name, photo_rgba(size[0], size[1], seed=3).convert("RGB"), lossy, quality=70)
    # lossy: qualities, methods, segments / filters / partitions through the encoder's options
    for pn in ("base", "noise", "photo", "big"):
        rgb = pics[pn].convert("RGB")
        for q in (1, 20, 50, 75, 90, 100):
            add("ly_%s_q%d" % (pn, q), rgb, lossy, quality=q)
        for method in (0, 2, 4, 6):
            add("ly_%s_m%d" % (pn, method), rgb, lossy, quality=60, method=method)
        add("ly_%s_alpha" % pn, pics[pn], lossy + "; ALPH lossless", quality=80)
        add("ly_%s_alpha_q50" % pn, pics[pn], lossy + "; ALPH quantized levels", quality=60, alpha_quality=50)
        add("ly_%s_alpha_m0" % pn, pics[pn], lossy + "; ALPH", quality=60, method=0)
    return out


@generator("webp", "webp_anim")
def gen_webp_anim(work):
    out = []
    why = "animation: frames composed as the reference animation decoder does"
    w, h = 96, 64
    frames = []
    for k in range(6):
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        src = photo_rgba(40, 30, seed=k)
        im.paste(src, (4 + k * 8, 2 + k * 5))
        frames.append(im)
    opaque = [photo_rgba(w, h, seed=20 + k).convert("RGB") for k in range(4)]
    moving = []
    bg = photo_rgba(w, h, seed=9).convert("RGB")
    for k in range(5):
        im = bg.copy()
        im.paste((250, 10 * k, 20), (10 + 12 * k, 20, 30 + 12 * k, 40))
        moving.append(im)
    sets = {"alpha": frames, "opaque": opaque, "moving": moving}
    variants = (("ll", dict(lossless=True)), ("ly", dict(quality=70)), ("ll_min", dict(lossless=True, minimize_size=True)), ("ly_min", dict(quality=70, minimize_size=True)),
                ("mixed", dict(allow_mixed=True, quality=60)), ("ll_k", dict(lossless=True, kmin=2, kmax=3)))
    for sn, fr in sets.items():
        for vn, kw in variants:
            p = os.path.join(work, "webp_anim_%s_%s.webp" % (sn, vn))
            try:
                fr[0].save(p, "WEBP", save_all=True, append_images=fr[1:], duration=[40 + 10 * i for i in range(len(fr))], loop=3, **kw)
            except Exception as e:
                print("NOTE %s not written: %s" % (os.path.basename(p), str(e)[:80]))
                continue
            for k in range(len(fr)):
                meta = {"frames": len(fr), "canvas": (w, h), "delay": 40 + 10 * k}
                out.append(Fixture("webp_anim_%s_%s_f%d" % (sn, vn, k), p, pil_rgba(p, k), 0, why, frame=k, meta=meta))
    return out


# =========================================================================== JBIG2

def _jb_rgba(bits):
    out = np.zeros(bits.shape + (4,), np.uint8)
    out[:, :, :3] = np.where(bits[:, :, None] != 0, 0, 255)
    out[:, :, 3] = 255
    return out


def _jb_compose(page, bm, x, y, op):
    h, w = bm.shape
    H, W = page.shape
    for yy in range(h):
        for xx in range(w):
            X, Y = x + xx, y + yy
            if 0 <= X < W and 0 <= Y < H:
                a, b = int(page[Y, X]), int(bm[yy, xx])
                page[Y, X] = (a | b, a & b, a ^ b, 1 - (a ^ b), b)[op]


def _jb_pictures():
    rng = np.random.RandomState(77)
    w, h = 83, 61
    y, x = np.mgrid[0:h, 0:w]
    shapes = (((x - 30) ** 2 + (y - 25) ** 2 < 300) | ((x // 6 + y // 5) % 3 == 0) & (x > 45)).astype(np.uint8)
    shapes[40:44, :] = 1
    shapes[50:55, 10:70] = 0
    noise = (rng.rand(h, w) < 0.5).astype(np.uint8)
    sparse = (rng.rand(h, w) < 0.04).astype(np.uint8)
    rows = np.zeros((h, w), np.uint8)
    rows[5:20:3, 8:60] = 1
    rows[30:50, 20:22] = 1
    return {"shapes": shapes, "noise": noise, "sparse": sparse, "rows": rows}


@generator("jbig2")
def gen_jbig2(work):
    """Arithmetic-coded fixtures come from the lane's own encoder written from T.88 (oracle_hard_jbig2.py): there is no
    JBIG2 encoder or other decoder on this PC.  They prove the decoder against an independent *implementation* of the
    same reading of the standard, not against another reading.  The MMR fixtures are independent: libtiff's Group 4
    encoder (through Pillow) writes the data."""
    import oracle_hard_jbig2 as jb
    out = []
    own = "bi-level, exact; written by the oracle's own T.88 encoder"
    pics = _jb_pictures()

    def emit(name, segs, expect, why=own, frame=0, meta=None, sequential=True, pages=1):
        p = os.path.join(work, "jbig2_%s.jb2" % name)
        with open(p, "wb") as f:
            f.write(jb.file_bytes(segs, sequential, pages))
        out.append(Fixture("jbig2_" + name, p, _jb_rgba(expect), 0, why, frame=frame, meta=meta))
        return p

    def one_page(regions, w, h, default_pixel=0):
        segs = [jb.segment(0, 48, 1, jb.page_info(w, h, default_pixel))]
        for k, (typ, data, refs) in enumerate(regions):
            segs.append(jb.segment(k + 1, typ, 1 if typ != 0 else 0, data, refs))
        segs.append(jb.segment(len(regions) + 1, 49, 1, b""))
        segs.append(jb.segment(len(regions) + 2, 51, 0, b""))
        return segs

    # generic regions: templates, typical prediction
    for pn, bm in pics.items():
        h, w = bm.shape
        for templ in range(4):
            for tp in (False, True):
                emit("gen_%s_t%d%s" % (pn, templ, "_tp" if tp else ""), one_page([(38, jb.generic_region(bm, templ=templ, tpgdon=tp), ())], w, h), bm)
    bm = pics["shapes"]
    h, w = bm.shape
    # adaptive template pixels away from their nominal places
    for templ, at in ((0, [(-5, 0), (4, -1), (-4, -2), (3, -2)]), (0, [(-8, -5), (7, -3), (0, -7), (-6, 0)]), (1, [(-4, -1)]), (2, [(-3, 0)]), (3, [(4, -1)])):
        emit("gen_at_t%d_%d" % (templ, abs(at[0][0])), one_page([(38, jb.generic_region(bm, templ=templ, at=at, tpgdon=True), ())], w, h), bm)
    # region placement and the combination operators, default pixel 0 and 1
    for op in range(5):
        for dp in (0, 1):
            page = np.full((70, 100), dp, np.uint8)
            a, b = pics["rows"][:40, :60], pics["noise"][:35, :50]
            _jb_compose(page, a, 5, 3, 0 if dp == 0 else 1)
            _jb_compose(page, b, 30, 20, op)
            _jb_compose(page, pics["sparse"], 60, 40, 2)  # partly outside the page
            segs = one_page([(38, jb.generic_region(a, 5, 3, combop=0 if dp == 0 else 1), ()), (39, jb.generic_region(b, 30, 20, templ=2, combop=op), ()),
                             (38, jb.generic_region(pics["sparse"], 60, 40, templ=1, combop=2), ())], 100, 70, dp)
            emit("combine_op%d_dp%d" % (op, dp), segs, page)
    for name, sz in (("1x1", (1, 1)), ("1x40", (1, 40)), ("40x1", (40, 1)), ("3x2", (3, 2))):
        t = (np.random.RandomState(5).rand(sz[1], sz[0]) < 0.5).astype(np.uint8)
        emit("gen_" + name, one_page([(38, jb.generic_region(t, templ=0, tpgdon=True), ())], sz[0], sz[1]), t)
    # random-access organisation, two pages, a striped page of unknown height, unknown data length
    emit("random_access", one_page([(38, jb.generic_region(bm), ())], w, h), bm, sequential=False)
    b2 = pics["rows"]
    segs = [jb.segment(0, 48, 1, jb.page_info(w, h)), jb.segment(1, 38, 1, jb.generic_region(bm)), jb.segment(2, 49, 1, b""), jb.segment(3, 48, 2, jb.page_info(w, h)),
            jb.segment(4, 38, 2, jb.generic_region(b2, templ=3)), jb.segment(5, 49, 2, b""), jb.segment(6, 51, 0, b"")]
    emit("two_pages_p0", segs, bm, meta={"frames": 2}, pages=2)
    emit("two_pages_p1", segs, b2, frame=1, meta={"frames": 2}, pages=2)
    segs = [jb.segment(0, 48, 1, jb.page_info(w, 0xFFFFFFFF, striped=32)), jb.segment(1, 38, 1, jb.generic_region(bm[:32])), jb.segment(2, 50, 1, struct.pack(">I", 31)),
            jb.segment(3, 38, 1, jb.generic_region(bm[32:], 0, 32, templ=1)), jb.segment(4, 50, 1, struct.pack(">I", h - 1)), jb.segment(5, 49, 1, b""), jb.segment(6, 51, 0, b"")]
    emit("striped_unknown_height", segs, bm)
    data = jb.generic_region(bm, tpgdon=True) + struct.pack(">I", h)
    segs = [jb.segment(0, 48, 1, jb.page_info(w, h)), jb.segment(1, 38, 1, data, unknown_length=True), jb.segment(2, 49, 1, b""), jb.segment(3, 51, 0, b"")]
    emit("unknown_length", segs, bm)
    # generic refinement of the page
    target = bm.copy()
    rng = np.random.RandomState(8)
    flips = rng.rand(h, w) < 0.03
    target[flips] ^= 1
    for templ in (0, 1):
        for tp in (False, True):
            segs = one_page([(38, jb.generic_region(bm), ()), (42, jb.refinement_region(target, bm, templ=templ, tpgron=tp), ())], w, h)
            emit("refine_t%d%s" % (templ, "_tp" if tp else ""), segs, target)
    # symbol dictionaries and text regions
    rng = np.random.RandomState(21)
    glyphs = []
    for gh in (5, 5, 7, 7, 7, 9, 12, 12):
        gw = 3 + len(glyphs)
        g = (rng.rand(gh, gw) < 0.6).astype(np.uint8)
        g[0, 0] = g[-1, -1] = 1
        glyphs.append(g)
    glyphs.sort(key=lambda g: (g.shape[0], g.shape[1]))
    W, H = 120, 90
    inst = []
    for row in range(5):
        s = 4 + row
        for col in range(9):
            sid = int(rng.randint(len(glyphs)))
            inst.append((sid, s, 14 + row * 15 + int(rng.randint(3))))
            s += glyphs[sid].shape[1] + int(rng.randint(4))
    for templ in range(4):
        sd = jb.symbol_dict(glyphs, templ=templ)
        tr, drawn = jb.text_region(W, H, 0, 0, glyphs, inst)
        emit("text_sd_t%d" % templ, one_page([(0, sd, ()), (6, tr, (1,))], W, H), drawn)
    sd = jb.symbol_dict(glyphs)
    for corner in range(4):
        for transposed in (False, True):
            for log_strips in (0, 2):
                tr, drawn = jb.text_region(W, H, 0, 0, glyphs, inst, refcorner=corner, transposed=transposed, log_strips=log_strips, dsoffset=(corner - 1))
                emit("text_c%d%s_s%d" % (corner, "_tr" if transposed else "", 1 << log_strips), one_page([(0, sd, ()), (7, tr, (1,))], W, H), drawn)
    for op in range(4):
        tr, drawn = jb.text_region(60, 50, 0, 0, glyphs, inst[:20], combop=op, defpixel=op & 1)
        page = np.zeros((H, W), np.uint8)
        _jb_compose(page, pics["rows"], 0, 0, 0)
        _jb_compose(page, drawn, 30, 25, 2)
        tr2 = jb.region_info(60, 50, 30, 25, 2) + tr[17:]
        emit("text_op%d" % op, one_page([(38, jb.generic_region(pics["rows"]), ()), (0, sd, ()), (6, tr2, (2,))], W, H), page)
    # two dictionaries; the second imports the first and re-exports everything
    sd1 = jb.symbol_dict(glyphs[:4], templ=1)
    sd2 = jb.symbol_dict(glyphs[4:], templ=2)
    tr, drawn = jb.text_region(W, H, 0, 0, glyphs, inst)
    emit("text_two_dicts", one_page([(0, sd1, ()), (0, sd2, ()), (6, tr, (1, 2))], W, H), drawn)
    sd2 = jb.symbol_dict(glyphs[4:], n_input=4, input_symbols=glyphs[:4])
    emit("text_dict_imports", one_page([(0, sd1, ()), (0, sd2, (1,)), (6, tr, (2,))], W, H), drawn)
    # a dictionary whose symbols are refinements of the first one's; refined instances in a text region
    variants = []
    for g in glyphs[:4]:
        v = g.copy()
        v[rng.randint(v.shape[0]), rng.randint(v.shape[1])] ^= 1
        variants.append(v)
    for rtempl in (0, 1):
        sdr = jb.symbol_dict(variants, n_input=4, input_symbols=glyphs[:4], refined={k: (k, 0, 0) for k in range(4)}, rtempl=rtempl)
        allg = glyphs[:4] + variants
        inst2 = [(int(rng.randint(8)), 5 + 13 * (k % 8), 15 + 20 * (k // 8)) for k in range(24)]
        tr, drawn = jb.text_region(W, H, 0, 0, allg, inst2)
        emit("text_refagg_rt%d" % rtempl, one_page([(0, sd1, ()), (0, sdr, (1,)), (6, tr, (2,))], W, H), drawn)
        refine = {}
        for k in (1, 4, 7, 10):
            sid = inst[k][0]
            g = glyphs[sid]
            big = np.zeros((g.shape[0] + 2, g.shape[1] + 1), np.uint8)
            big[1:-1, :-1] = g
            big[0, :] = 1
            refine[k] = (big, 1, 2, 0, 0)
        tr, drawn = jb.text_region(W, H, 0, 0, glyphs, inst[:14], refine=refine, rtempl=rtempl)
        emit("text_refine_rt%d" % rtempl, one_page([(0, sd, ()), (6, tr, (1,))], W, H), drawn)
    return out


@generator("jbig2", "jbig2_mmr")
def gen_jbig2_mmr(work):
    import oracle_hard_jbig2 as jb
    out = []
    why = "MMR data written by libtiff's Group 4 encoder (Pillow), reference = the picture given to it: independent, exact"
    rng = np.random.RandomState(31)
    pics = dict(_jb_pictures())
    wide = np.zeros((40, 2700), np.uint8)  # long runs: make-up and extended make-up codes of both colours
    for y in range(40):
        pos = 0
        col = y & 1
        while pos < 2700:
            run = int(rng.choice([1, 2, 3, 7, 30, 63, 64, 65, 127, 128, 200, 640, 1000, 1728, 1791, 1792, 1800, 2560, 2600]))
            wide[y, pos:pos + run] = col
            pos += run
            col ^= 1
    pics["wide"] = wide
    runs = np.zeros((130, 400), np.uint8)  # every run length 0..63 of both colours in horizontal mode
    for y in range(130):
        pos = 0
        col = 0
        k = y
        while pos < 400:
            run = 1 + (k * 7 + pos) % 70
            runs[y, pos:pos + run] = col
            pos += run
            col ^= 1
            k += 3
    pics["runs"] = runs
    pics["blank"] = np.zeros((20, 50), np.uint8)
    pics["black"] = np.ones((20, 50), np.uint8)
    for pn, bm in pics.items():
        h, w = bm.shape
        tif = os.path.join(work, "jbig2_mmr_%s.tif" % pn)
        Image.fromarray(np.where(bm != 0, 0, 255).astype(np.uint8), "L").convert("1").save(tif, compression="group4")
        im = Image.open(tif)
        tags = im.tag_v2
        offs, counts, rps, photo = tags[273], tags[279], tags.get(278, h), tags.get(262, 0)
        if tags.get(266, 1) != 1:
            print("NOTE jbig2_mmr_%s: unexpected fill order" % pn)
            continue
        ref = (np.asarray(im.convert("L")) < 128).astype(np.uint8)  # what libtiff's own decoder shows as black
        if photo == 1:
            ref = 1 - ref  # MinIsBlack: the coded 1 bits are the white pixels of the TIFF
        raw = open(tif, "rb").read()
        segs = [jb.segment(0, 48, 1, jb.page_info(w, h))]
        y = 0
        for k in range(len(offs)):
            rows = min(rps, h - y)
            segs.append(jb.segment(k + 1, 38, 1, jb.mmr_region(w, rows, 0, y, raw[offs[k]:offs[k] + counts[k]])))
            y += rows
        segs.append(jb.segment(len(offs) + 1, 49, 1, b""))
        segs.append(jb.segment(len(offs) + 2, 51, 0, b""))
        p = os.path.join(work, "jbig2_mmr_%s.jb2" % pn)
        with open(p, "wb") as f:
            f.write(jb.file_bytes(segs))
        out.append(Fixture("jbig2_mmr_" + pn, p, _jb_rgba(ref), 0, why))
        if len(offs) == 1:
            data = jb.mmr_region(w, h, 0, 0, raw[offs[0]:offs[0] + counts[0]]) + struct.pack(">I", h)
            segs = [jb.segment(0, 48, 1, jb.page_info(w, h)), jb.segment(1, 38, 1, data, unknown_length=True), jb.segment(2, 49, 1, b""), jb.segment(3, 51, 0, b"")]
            p = os.path.join(work, "jbig2_mmr_%s_unknown_length.jb2" % pn)
            with open(p, "wb") as f:
                f.write(jb.file_bytes(segs))
            out.append(Fixture("jbig2_mmr_%s_unknown_length" % pn, p, _jb_rgba(ref), 0, why))
    return out
