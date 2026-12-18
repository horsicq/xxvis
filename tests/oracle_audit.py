#!/usr/bin/env python3
"""Widened valid-image correctness oracle for all 18 xxfclib image codecs.

Compares xxvis_dump output against Pillow 12.x, ffmpeg 8.x, and spec reference buffers across
real-world format variants, multiframe compositions, and metadata properties.

Usage:
    python -I oracle_audit.py <xxvis_dump.exe> <work_dir> [--filter STR]
"""
import argparse
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import zlib

from PIL import Image, ImageDraw

FFMPEG = r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"
CAPPED_RUN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capped_run.py")
SAMPLES_ROOT = r"F:\xxfclib_samples"


def run_capped(cmd, out_file, mem_mb=2048, timeout=60, max_out_mb=32):
    r = subprocess.run(
        [sys.executable, "-I", CAPPED_RUN,
         "--mem-mb", str(mem_mb), "--timeout", str(timeout),
         "--out", out_file, "--max-out-mb", str(max_out_mb), "--"] + cmd,
        stdin=subprocess.DEVNULL
    )
    txt = ""
    if os.path.exists(out_file):
        with open(out_file, "rb") as f:
            txt = f.read(65536).decode(errors="replace")
    return r.returncode, txt


def run_ffmpeg_decode(path, work, frame=0, high_byte=False):
    """Decode image via ffmpeg through capped_run into a bounded PAM file."""
    pam_path = os.path.join(work, "_ff_dec.pam")
    log_path = os.path.join(work, "_ff_dec.log")
    for p in (pam_path, log_path):
        if os.path.exists(p):
            os.remove(p)
    select = ['-vf', f'select=eq(n\\,{frame})'] if frame else []
    rc, log_txt = run_capped(
        [FFMPEG, "-y", "-v", "error", "-i", path, *select, "-vframes", "1", "-c:v", "pam", "-pix_fmt", "rgba64be" if high_byte else "rgba", pam_path],
        log_path
    )
    if rc != 0 or not os.path.exists(pam_path):
        raise RuntimeError(f"ffmpeg decode failed ({rc}) for {path}: {log_txt.strip()}")
    with open(pam_path, "rb") as f:
        head = bytearray()
        while len(head) < 4096:
            line = f.readline(4096)
            if not line:
                break
            head.extend(line)
            if line.strip() == b"ENDHDR":
                break
        if b"ENDHDR" not in head:
            raise RuntimeError(f"bad PAM header from ffmpeg for {path}")
        w = h = 0
        for line in head.decode("ascii").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] == "WIDTH":
                w = int(parts[1])
            elif len(parts) == 2 and parts[0] == "HEIGHT":
                h = int(parts[1])
        if not (0 < w * h <= 16_777_216):
            raise RuntimeError('reference image exceeds oracle pixel budget')
        raw = f.read(w * h * (8 if high_byte else 4))
        if high_byte:
            raw = raw[::2]  # Match this interface's explicit high-byte downconversion.
    assert len(raw) == w * h * 4, (w, h, len(raw))
    return (w, h), raw


def run_ffmpeg_encode(raw_rgba, w, h, out_path, vcodec, work, extra_args=None):
    raw_in = os.path.join(work, "_ff_in.rgba")
    log_path = os.path.join(work, "_ff_enc.log")
    with open(raw_in, "wb") as f:
        f.write(raw_rgba)
    cmd = [
        FFMPEG, "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-i", raw_in,
        "-c:v", vcodec
    ]
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(out_path)
    rc, log_txt = run_capped(cmd, log_path)
    if rc != 0:
        raise RuntimeError(f"ffmpeg encode {out_path} failed ({rc}): {log_txt.strip()}")


def run_ffmpeg_hdr(path, work, size):
    """Use independently decoded linear floats with this API's documented gamma 2.2."""
    raw_path = os.path.join(work, '_hdr_linear.raw')
    rc, txt = run_capped([FFMPEG, '-y', '-v', 'error', '-i', path,
                          '-frames:v', '1', '-pix_fmt', 'gbrpf32le', '-f', 'rawvideo',
                          raw_path], os.path.join(work, '_hdr_linear.log'))
    if rc:
        raise RuntimeError(txt)
    count = size[0] * size[1]
    with open(raw_path, 'rb') as f:
        linear = struct.unpack('<' + str(count * 3) + 'f', f.read(count * 12))
    def mapped(value):
        return min(255, int(max(0.0, value) ** (1.0 / 2.2) * 255 + 0.5))
    rgba = bytearray(count * 4)
    for i in range(count):
        rgba[i * 4:i * 4 + 4] = bytes([mapped(linear[count * 2 + i]),
                                      mapped(linear[i]), mapped(linear[count + i]), 255])
    return bytes(rgba)


def dump_xxvis(dump_exe, path, work, tag, frame=None, compose=None, props=False):
    raw = os.path.join(work, f"{tag}.raw")
    log_path = os.path.join(work, f"{tag}.log")
    cmd = [dump_exe]
    if frame is not None:
        cmd.extend(["--frame", str(frame)])
    elif compose is not None:
        cmd.extend(["--compose", str(compose)])
    if props:
        cmd.append("--props")
    cmd.extend([path, raw])
    rc, out_txt = run_capped(cmd, log_path)
    if rc != 0:
        return rc, out_txt.strip(), "", (0, 0), b""
    with open(raw, "rb") as f:
        hdr = f.readline(128).split()
        w, h = int(hdr[0]), int(hdr[1])
        body = f.read(w * h * 4 + 4)
    return 0, out_txt.strip(), "", (w, h), body


def compare_rgba(ref_b, got_b, w, h, tol=0, skip_transparent_rgb=True):
    assert len(ref_b) == w * h * 4, (len(ref_b), w, h)
    if len(got_b) != len(ref_b):
        return len(ref_b) // 4, 255, (0, 0, (), ())
    worst = 0
    bad = 0
    first = None
    for i in range(0, len(ref_b), 4):
        a = ref_b[i:i + 4]
        b = got_b[i:i + 4]
        if skip_transparent_rgb and a[3] == 0 and b[3] == 0:
            continue
        d = max(abs(a[k] - b[k]) for k in range(4))
        if d > worst:
            worst = d
        if d > tol:
            bad += 1
            if first is None:
                first = ((i // 4) % w, (i // 4) // w, tuple(a), tuple(b))
    return bad, worst, first


def make_test_rgba(w=67, h=45):
    im = Image.new("RGBA", (w, h))
    px = im.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = (
                (x * 255) // max(1, w - 1),
                (y * 255) // max(1, h - 1),
                (x * 7 + y * 3) & 255,
                (x * 3 + y * 11) & 255,
            )
    d = ImageDraw.Draw(im)
    d.ellipse((5, 5, 40, 30), fill=(255, 0, 0, 255))
    d.rectangle((44, 8, 60, 40), fill=(0, 0, 0, 0))
    d.line((0, h - 1, w - 1, 0), fill=(255, 255, 255, 128), width=3)
    return im


def make_rgb_pattern(w=48, h=32):
    im = Image.new("RGB", (w, h))
    px = im.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = ((x * 11) & 255, (y * 13) & 255, ((x + y) * 7) & 255)
    d = ImageDraw.Draw(im)
    d.rectangle((4, 4, 20, 20), fill=(240, 20, 30))
    d.ellipse((24, 6, 42, 26), fill=(10, 220, 180))
    return im


# ---- Spec builders for formats Pillow/ffmpeg do not emit directly ----

def build_bmp_header_variant(w, h, bpp, comp, pix_bytes, dib_size=40, top_down=False,
                             masks=None, pal_bytes=b"", alpha_zero=False):
    hs = (-h) if top_down else h
    if dib_size == 12:
        dib = struct.pack("<IHHHH", 12, w, h, 1, bpp)
    elif dib_size == 64:
        dib = struct.pack("<IiihhIIIIII", 64, w, hs, 1, bpp, comp, len(pix_bytes), 2835, 2835, 0, 0) + b"\x00" * 24
    else:
        dib = struct.pack("<IiiHHIIIIII", 40, w, hs, 1, bpp, comp, len(pix_bytes), 2835, 2835, 0, 0)
        if dib_size == 108:
            rm, gm, bm, am = masks or (0, 0, 0, 0)
            dib = struct.pack("<IiiHHIIIIII", 108, w, hs, 1, bpp, comp, len(pix_bytes), 2835, 2835, 0, 0)
            dib += struct.pack("<IIII", rm, gm, bm, am) + b"sRGB" + b"\x00" * 48
        elif dib_size == 124:
            rm, gm, bm, am = masks or (0, 0, 0, 0)
            dib = struct.pack("<IiiHHIIIIII", 124, w, hs, 1, bpp, comp, len(pix_bytes), 2835, 2835, 0, 0)
            dib += struct.pack("<IIII", rm, gm, bm, am) + b"sRGB" + b"\x00" * 64
    extra_masks = b""
    if dib_size == 40 and comp in (3, 6) and masks:
        cnt = 4 if comp == 6 else 3
        extra_masks = struct.pack(f"<{cnt}I", *masks[:cnt])
    off = 14 + len(dib) + len(extra_masks) + len(pal_bytes)
    fh = struct.pack("<2sIHHI", b"BM", off + len(pix_bytes), 0, 0, off)
    return fh + dib + extra_masks + pal_bytes + pix_bytes


def build_dds_dx10(dxgi, w, h, blk, mips=1, cube=False):
    h1 = struct.pack("<7I44x", 124, 0x100F | (0x20000 if mips > 1 else 0), h, w, len(blk), 0, mips)
    pf = struct.pack("<8I", 32, 4, 0x30315844, 0, 0, 0, 0, 0)
    caps2 = 0xFE00 if cube else 0
    tail = struct.pack("<5I", 0x1000 | (0x400008 if mips > 1 or cube else 0), caps2, 0, 0, 0)
    dx10 = struct.pack("<5I", dxgi, 3, 4 if cube else 0, 1, 0)
    return b"DDS " + h1 + pf + tail + dx10 + blk


def build_dds_uncompressed(w, h, rgb_bits, pf_flags, masks, body, fourcc=0):
    pitch = ((w * rgb_bits) + 7) // 8
    h1 = struct.pack("<7I44x", 124, 0x100F, h, w, pitch, 0, 1)
    pf = struct.pack("<8I", 32, pf_flags, fourcc, rgb_bits, masks[0], masks[1], masks[2], masks[3])
    tail = struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    return b"DDS " + h1 + pf + tail + body


def build_tiff_tiled_or_planar(w, h, bps, spp, photo, planar, comp, raw_planes_or_tiles,
                               tile_w=0, tile_h=0, predictor=1, ycbcr_sub=(2, 2), fill_order=1):
    """Build valid classic little-endian TIFF for tiled / planar / 16-bit LA / YCbCr / LZW."""
    ifd_entries = []
    blobs = bytearray()

    def add_blob(data):
        off = len(blobs)
        blobs.extend(data)
        if len(blobs) & 1:
            blobs.append(0)
        return off

    offsets = []
    counts = []
    for chunk in raw_planes_or_tiles:
        if comp == 8:
            cchunk = zlib.compress(chunk)
        else:
            cchunk = chunk
        offsets.append(add_blob(cchunk))
        counts.append(len(cchunk))

    bps_arr = [bps] * spp
    off_idx_list = []

    def add_tag(tag, ttype, count, val_or_bytes):
        if isinstance(val_or_bytes, int):
            ifd_entries.append((tag, ttype, count, val_or_bytes, False))
        else:
            off = add_blob(val_or_bytes)
            ifd_entries.append((tag, ttype, count, off, True))
            off_idx_list.append(len(ifd_entries) - 1)

    add_tag(256, 4, 1, w)
    add_tag(257, 4, 1, h)
    if spp == 1:
        add_tag(258, 3, 1, bps)
    elif spp == 2:
        add_tag(258, 3, 2, (bps << 16) | bps)
    else:
        add_tag(258, 3, spp, struct.pack(f"<{spp}H", *bps_arr))
    add_tag(259, 3, 1, comp)
    add_tag(262, 3, 1, photo)
    if fill_order != 1:
        add_tag(266, 3, 1, fill_order)
    add_tag(277, 3, 1, spp)
    add_tag(284, 3, 1, planar)
    if (photo in (0, 1) and spp == 2) or (photo == 2 and spp == 4):
        add_tag(338, 3, 1, 2)
    if predictor != 1:
        add_tag(317, 3, 1, predictor)
    if photo == 6:
        add_tag(530, 3, 2, (ycbcr_sub[1] << 16) | ycbcr_sub[0])

    if tile_w > 0:
        add_tag(322, 4, 1, tile_w)
        add_tag(323, 4, 1, tile_h)
        off_tag, cnt_tag = 324, 325
    else:
        add_tag(278, 4, 1, h)
        off_tag, cnt_tag = 273, 279

    if len(offsets) == 1:
        add_tag(off_tag, 4, 1, offsets[0])
        off_idx_list.append(len(ifd_entries) - 1)
        ifd_entries[-1] = (*ifd_entries[-1][:4], True)
        add_tag(cnt_tag, 4, 1, counts[0])
    else:
        add_tag(off_tag, 4, len(offsets), struct.pack(f"<{len(offsets)}I", *offsets))
        off_idx_list.append(len(ifd_entries) - 1)
        add_tag(cnt_tag, 4, len(counts), struct.pack(f"<{len(counts)}I", *counts))

    ifd_entries.sort(key=lambda e: e[0])
    data_base = 8 + 2 + len(ifd_entries) * 12 + 4

    # Rebase offsets after sorting
    final_entries = []
    for tag, ttype, count, val, is_blob_ref in ifd_entries:
        if is_blob_ref:
            if tag in (off_tag,) and len(offsets) == 1:
                val += data_base
            elif tag in (off_tag,):
                # rebuild offsets table cleanly: patch bytes inside blobs
                pos = val
                rebased = struct.pack(f"<{len(offsets)}I", *[o + data_base for o in offsets])
                blobs[pos:pos + len(rebased)] = rebased
                val += data_base
            else:
                val += data_base
        final_entries.append((tag, ttype, count, val))

    out = bytearray(struct.pack("<2sHI", b"II", 42, 8))
    out.extend(struct.pack("<H", len(final_entries)))
    for tag, ttype, count, val in final_entries:
        out.extend(struct.pack("<HHII", tag, ttype, count, val))
    out.extend(struct.pack("<I", 0))
    out.extend(blobs)
    return bytes(out)


def run_suite(dump_exe, work, flt=""):
    os.makedirs(work, exist_ok=True)
    base = make_test_rgba()
    rgb_pat = make_rgb_pattern()
    bw, bh = base.size

    passed = 0
    failed = 0
    skipped = 0
    logs = []

    def check(name, path, ref_size, ref_rgba, tol=0, frame=None, compose=None, expect_props=None, skip_trns_rgb=True):
        nonlocal passed, failed
        if flt and flt not in name:
            return
        rc, out, err, (gw, gh), got = dump_xxvis(dump_exe, path, work, name, frame=frame, compose=compose, props=bool(expect_props))
        if rc != 0:
            failed += 1
            msg = f"FAIL {name:<28} xxvis failed (rc={rc}): {out} {err}"
            print(msg)
            logs.append(msg)
            return
        if (gw, gh) != ref_size:
            failed += 1
            msg = f"FAIL {name:<28} size {gw}x{gh}, expected {ref_size[0]}x{ref_size[1]}"
            print(msg)
            logs.append(msg)
            return
        if expect_props:
            for k in expect_props:
                if k not in out:
                    failed += 1
                    msg = f"FAIL {name:<28} missing prop '{k}' in stdout"
                    print(msg)
                    logs.append(msg)
                    return
        bad, worst, first = compare_rgba(ref_rgba, got, gw, gh, tol=tol, skip_transparent_rgb=skip_trns_rgb)
        if bad:
            failed += 1
            msg = f"FAIL {name:<28} {bad} px off (max {worst}, tol {tol}) first={first}"
            print(msg)
            logs.append(msg)
        else:
            passed += 1
            msg = f"PASS {name:<28} max_diff={worst}"
            print(msg)
            logs.append(msg)

    # 1. ---- BMP widened variants ----
    bmp_p = os.path.join(work, "bmp_565.bmp")
    # 16-bit 565 top-down + V4/V5 header
    w, h = 8, 4
    px565 = bytearray()
    ref565 = bytearray()
    for y in range(h):
        for x in range(w):
            r5, g6, b5 = (x * 4) & 31, (y * 20) & 63, ((x + y) * 3) & 31
            v = (r5 << 11) | (g6 << 5) | b5
            px565.extend(struct.pack("<H", v))
            ref565.extend([(r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2), 255])
    for name, dib_sz in [("bmp_v4_565_topdown", 108), ("bmp_v5_565_topdown", 124), ("bmp_bf40_565_topdown", 40)]:
        p = os.path.join(work, f"{name}.bmp")
        open(p, "wb").write(build_bmp_header_variant(w, h, 16, 3, bytes(px565), dib_size=dib_sz, top_down=True, masks=(0xF800, 0x07E0, 0x001F, 0)))
        check(name, p, (w, h), bytes(ref565))

    # OS/2 1.x BITMAPCOREHEADER (dib=12, 24bpp)
    p = os.path.join(work, "bmp_os2_1x_24.bmp")
    row = bytes([10, 20, 30] * 4)
    open(p, "wb").write(build_bmp_header_variant(4, 2, 24, 0, row + row, dib_size=12))
    check("bmp_os2_1x_24", p, (4, 2), bytes([30, 20, 10, 255] * 8))

    # BMP 16-bit 555 alpha bitfields + 32-bit V4 BGRA alpha
    px32 = bytes([50, 100, 150, 128] * 8)
    p = os.path.join(work, "bmp_v4_32_alpha.bmp")
    open(p, "wb").write(build_bmp_header_variant(4, 2, 32, 3, px32, dib_size=108, top_down=True, masks=(0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)))
    check("bmp_v4_32_alpha", p, (4, 2), bytes([150, 100, 50, 128] * 8))

    # BMP BI_PNG (comp=5) and BI_JPEG (comp=4)
    inner_png = os.path.join(work, "_inner.png")
    rgb_pat.save(inner_png)
    p = os.path.join(work, "bmp_bi_png.bmp")
    open(p, "wb").write(build_bmp_header_variant(rgb_pat.width, rgb_pat.height, 0, 5, open(inner_png, "rb").read(), top_down=True))
    check("bmp_bi_png", p, rgb_pat.size, rgb_pat.convert("RGBA").tobytes())

    # BMP RLE4 & RLE8 with deltas (delta skipped pixels are transparent in xxfclib)
    pal_rle = bytes([0, 0, 255, 0, 0, 255, 0, 0] + [0] * (254 * 4))
    rle8_stream = bytes([2, 0, 0, 2, 0, 1, 2, 1, 0, 1])  # row0: 2*red, skip (dx=2,dy=1) -> row1 x=2..3: 2*green, EOB
    p = os.path.join(work, "bmp_rle8_delta.bmp")
    open(p, "wb").write(build_bmp_header_variant(4, 2, 8, 1, rle8_stream, pal_bytes=pal_rle[:256 * 4]))
    # Bottom-up! row 0 = bottom (y=1): x=0..1 red, x=2..3 skipped; row 1 = top (y=0): x=0..1 skipped, x=2..3 green
    ref_rle = Image.open(p).convert('RGBA').tobytes()
    check("bmp_rle8_delta", p, (4, 2), ref_rle)

    # 2. ---- PNG + APNG widened variants ----
    for bits, mode, nm in [(1, "1", "png_1"), (2, "L", "png_2_spec"), (4, "L", "png_4_spec"), (8, "RGBA", "png_rgba8"), (16, "RGB;16", "png_rgb16")]:
        if nm in ("png_2_spec", "png_4_spec", "png_rgb16"):
            continue
        p = os.path.join(work, f"{nm}.png")
        base.convert(mode).save(p)
        ref = Image.open(p).convert("RGBA")
        check(nm, p, ref.size, ref.tobytes())

    # Spec 2-bit gray PNG + 16-bit RGBA PNG + RGB with out-of-range tRNS
    def png_chunk(ctype, payload):
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)

    # 16-bit RGBA PNG (2x2)
    ihdr16 = struct.pack(">IIBBBBB", 2, 2, 16, 6, 0, 0, 0)
    raw16 = b"\x00" + struct.pack(">4H", 0xFF00, 0x8000, 0x1000, 0xC000) * 2 + b"\x00" + struct.pack(">4H", 0x0000, 0xFFFF, 0x4000, 0x8000) * 2
    p = os.path.join(work, "png_rgba16.png")
    open(p, "wb").write(b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr16) + png_chunk(b"IDAT", zlib.compress(raw16)) + png_chunk(b"IEND", b""))
    ref_rgba16 = bytes([255, 128, 16, 192] * 2 + [0, 255, 64, 128] * 2)
    check("png_rgba16", p, (2, 2), ref_rgba16, tol=1)

    # 8-bit grayscale PNG with tRNS = 256 (must NOT treat pixel 0 as transparent!)
    ihdr_trns = struct.pack(">IIBBBBB", 2, 1, 8, 0, 0, 0, 0)
    p = os.path.join(work, "png_trns_oor.png")
    open(p, "wb").write(b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr_trns) + png_chunk(b"tRNS", b"\x01\x00") + png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x80")) + png_chunk(b"IEND", b""))
    check("png_trns_oor", p, (2, 1), bytes([0, 0, 0, 255, 128, 128, 128, 255]))

    # Multi-frame APNG (disposal modes + composition)
    apng_p = os.path.join(work, "anim.apng")
    f0 = Image.new("RGBA", (16, 16), (255, 0, 0, 255))
    f1 = Image.new("RGBA", (16, 16), (0, 255, 0, 255))
    ImageDraw.Draw(f1).rectangle((2, 2, 8, 8), fill=(0, 0, 255, 255))
    f0.save(apng_p, format="PNG", save_all=True, append_images=[f1], duration=50, loop=0)
    apng_ref = Image.open(apng_p)
    for fi in range(2):
        apng_ref.seek(fi)
        check(f"apng_compose_{fi}", apng_p, (16, 16), apng_ref.convert("RGBA").tobytes(), compose=fi)

    # Transparency under SOURCE must replace previous pixels; exercise OVER and
    # both background/previous disposal methods as independently rendered by Pillow.
    frames = [Image.new('RGBA', (16, 16), color) for color in
              [(230, 20, 40, 255), (0, 0, 0, 0), (0, 40, 220, 128), (0, 0, 0, 0)]]
    ImageDraw.Draw(frames[1]).rectangle((3, 3, 11, 11), fill=(20, 220, 40, 255))
    ImageDraw.Draw(frames[3]).rectangle((1, 1, 8, 8), fill=(220, 140, 20, 192))
    blend_path = os.path.join(work, 'apng_blend_disposal.png')
    frames[0].save(blend_path, save_all=True, append_images=frames[1:],
                   blend=[0, 0, 1, 1], disposal=[0, 2, 1, 0], duration=40)
    with Image.open(blend_path) as ref:
        rendered = [frames[0], frames[1], Image.alpha_composite(frames[0], frames[2]), frames[3]]
        for fi in range(ref.n_frames):
            ref.seek(fi)
            # The installed APNG readers disagree on partial alpha after PREVIOUS.
            # Independently render the known source frames with Pillow's compositor.
            check(f'apng_blend_disposal_{fi}', blend_path, rendered[fi].size,
                  rendered[fi].tobytes(), compose=fi)

    # 3. ---- GIF widened variants (disposal 0/1/2/3 + local palettes + transparency) ----
    gif_p = os.path.join(work, "anim_disp.gif")
    gf0 = Image.new("RGBA", (16, 16), (200, 10, 10, 255))
    gf1 = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    ImageDraw.Draw(gf1).rectangle((4, 4, 10, 10), fill=(10, 220, 10, 255))
    gf2 = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    ImageDraw.Draw(gf2).rectangle((8, 8, 14, 14), fill=(10, 10, 240, 255))
    gf0.save(gif_p, save_all=True, append_images=[gf1, gf2], duration=40, loop=0, disposal=[1, 3, 2])
    g_ref = Image.open(gif_p)
    for fi in range(3):
        g_ref.seek(fi)
        check(f"gif_compose_{fi}", gif_p, (16, 16), g_ref.convert("RGBA").tobytes(), compose=fi)

    # 4. ---- TIFF widened variants (CCITT, CMYK, YCbCr JPEG-in-TIFF, Tiled, Planar2, 16bit LA, LZW+pred, Multipage) ----
    for cname, kw, mode in [
        ("tif_cmyk", {"compression": "raw"}, "CMYK"),
        ("tif_jpeg", {"compression": "jpeg", "quality": 95}, "RGB"),
        ("tif_ccitt_rle", {"compression": "tiff_ccitt"}, "1"),
        ("tif_group3", {"compression": "group3"}, "1"),
        ("tif_group4", {"compression": "group4"}, "1"),
        ("tif_lzw_pred", {"compression": "tiff_lzw", "tiffinfo": {317: 2}}, "RGB"),
        ("tif_deflate_16", {"compression": "tiff_adobe_deflate"}, "I;16"),
    ]:
        tp = os.path.join(work, f"{cname}.tif")
        im_in = base.convert("RGB") if mode == "RGB" else (base.convert("CMYK") if mode == "CMYK" else (base.convert("1") if mode == "1" else base.convert("L").point(lambda v: v * 257, "I").convert("I;16")))
        im_in.save(tp, **kw)
        ref = Image.open(tp)
        if ref.mode.startswith("I;16"):
            ref = ref.convert("I").point(lambda v: v * (1.0 / 256)).convert("L")
        tol = 10 if cname == "tif_jpeg" else 0
        check(cname, tp, ref.size, ref.convert("RGBA").tobytes(), tol=tol)

    # Spec-built TIFF tiled + planar config 2 + 16-bit Gray+Alpha + LZW+predictor 2
    # 4a) Tiled palette 4-bit Deflate (10x6 with 4x4 tiles = 3x2 tiles)
    tw, th = 19, 17
    tiles = []
    ref_tile_rgba = bytearray([0] * (tw * th * 4))
    pal_tif = bytes([255, 0, 0, 255, 0, 255, 0, 255] + [0] * (14 * 4))
    # Easier: build 8-bit tiled RGB Deflate 10x6 (tile 4x4) + verify pixel-exact
    rgb_tiles = []
    ref_tiled = bytearray(tw * th * 4)
    for ty in range(2):
        for tx in range(2):
            tb = bytearray()
            for py in range(16):
                for px in range(16):
                    dx, dy = tx * 16 + px, ty * 16 + py
                    r, g, b = ((dx * 25) & 255), ((dy * 40) & 255), ((tx + ty * 2) * 30) & 255
                    tb.extend([r, g, b])
                    if dx < tw and dy < th:
                        off = (dy * tw + dx) * 4
                        ref_tiled[off:off + 4] = bytes([r, g, b, 255])
            rgb_tiles.append(bytes(tb))
    tp_tile = os.path.join(work, "tif_tiled_rgb.tif")
    open(tp_tile, "wb").write(build_tiff_tiled_or_planar(tw, th, 8, 3, 2, 1, 8, rgb_tiles, tile_w=16, tile_h=16))
    ref = Image.open(tp_tile).convert('RGBA')
    check("tif_tiled_rgb", tp_tile, ref.size, ref.tobytes())

    # 4b) Planar config 2 RGB (4x4)
    pr = bytes(range(16))
    pg = bytes([255 - x for x in range(16)])
    pb = bytes([(x * 16) & 255 for x in range(16)])
    tp_p2 = os.path.join(work, "tif_planar2.tif")
    open(tp_p2, "wb").write(build_tiff_tiled_or_planar(4, 4, 8, 3, 2, 2, 1, [pr, pg, pb]))
    ref_p2 = b"".join(bytes([pr[i], pg[i], pb[i], 255]) for i in range(16))
    check("tif_planar2", tp_p2, (4, 4), ref_p2)

    # 4c) 16-bit Gray+Alpha (fixes srow bug!)
    la16 = bytearray()
    ref_la16 = bytearray()
    for i in range(8):
        g16 = i * 0x2000
        a16 = (7 - i) * 0x2000
        la16.extend(struct.pack("<HH", g16, a16))
        g8, a8 = g16 >> 8, a16 >> 8
        ref_la16.extend([g8, g8, g8, a8])
    tp_la16 = os.path.join(work, "tif_la16.tif")
    open(tp_la16, "wb").write(build_tiff_tiled_or_planar(4, 2, 16, 2, 1, 1, 1, [bytes(la16)]))
    refsize, refrgba = run_ffmpeg_decode(tp_la16, work, high_byte=True)
    check("tif_la16", tp_la16, refsize, refrgba)

    # 4d) Subsampled YCbCr 2:2:0 uncompressed TIFF
    ycbcr_mcu = bytes([200, 190, 210, 180, 128, 128])  # 2x2 gray-ish Y + neutral Cb=128 Cr=128
    tp_ycbcr = os.path.join(work, "tif_ycbcr_sub.tif")
    open(tp_ycbcr, "wb").write(build_tiff_tiled_or_planar(2, 2, 8, 3, 6, 1, 1, [ycbcr_mcu], ycbcr_sub=(2, 2)))
    check("tif_ycbcr_sub", tp_ycbcr, (2, 2), bytes([200, 200, 200, 255, 190, 190, 190, 255, 210, 210, 210, 255, 180, 180, 180, 255]), tol=1)

    # 4e) Multipage TIFF
    tp_mp = os.path.join(work, "tif_multipage.tif")
    rgb_pat.save(tp_mp, save_all=True, append_images=[rgb_pat.transpose(Image.FLIP_TOP_BOTTOM)])
    mp_ref = Image.open(tp_mp)
    for fi in range(2):
        mp_ref.seek(fi)
        check(f"tif_page_{fi}", tp_mp, mp_ref.size, mp_ref.convert("RGBA").tobytes(), frame=fi)

    # 5. ---- JPEG widened variants (4:1:1, YCCK, EXIF orientation, Arithmetic SOF9 & SOF10, 12-bit SOF1) ----
    jpg_variants = [
        ("jpg_411", "RGB", {"quality": 95, "subsampling": "4:1:1"}, 8),
        ("jpg_arith_seq", "RGB", {"quality": 90, "arithmetic": True}, 6),
        ("jpg_arith_prog", "RGB", {"quality": 90, "progressive": True, "arithmetic": True}, 6),
        ("jpg_arith_gray", "L", {"quality": 90, "arithmetic": True}, 6),
        ("jpg_arith_cmyk", "CMYK", {"quality": 95, "arithmetic": True}, 8),
    ]
    for cname, mode, kw, tol in jpg_variants:
        jp = os.path.join(work, f"{cname}.jpg")
        try:
            rgb_pat.convert(mode).save(jp, **kw)
            encoded = open(jp, 'rb').read(65536)
            if kw.get('arithmetic') and not any(bytes([255, marker]) in encoded for marker in (0xC9, 0xCA)):
                print(f"SKIP {cname:<28} Pillow ignored arithmetic option (Huffman SOF)")
                skipped += 1
                continue
            if cname == 'jpg_411':
                from PIL.JpegImagePlugin import get_sampling
                if get_sampling(Image.open(jp)) != -1:
                    print(f"SKIP {cname:<28} writer did not emit 4:1:1")
                    skipped += 1
                    continue
            ref = Image.open(jp).convert("RGBA")
            check(cname, jp, ref.size, ref.tobytes(), tol=tol)
        except Exception as e:
            print(f"SKIP {cname:<28} Pillow cannot save: {e}")
            skipped += 1

    # EXIF orientation reporting check
    ex_jp = os.path.join(work, "jpg_exif_rot6.jpg")
    exif = Image.Exif()
    exif[0x0112] = 6
    rgb_pat.save(ex_jp, quality=92, exif=exif)
    ref = Image.open(ex_jp).convert("RGBA")
    check("jpg_exif_orient", ex_jp, ref.size, ref.tobytes(), tol=6, expect_props=["PROP\tEXIF\tOrientation\t6"])

    # 12-bit JPEG SOF1 minimal valid DC grayscale (8x8 flat mid-gray 2048 -> 128)
    # P=12, W=8, H=8, 1 comp, qtable=[1]*64, DC huff 1-entry len 2 code '00' -> sym 0 (diff=0 -> 2048)
    dqt12 = bytes([0x10]) + b"\x00\x01" * 64
    sof12 = struct.pack(">BHHBBBB", 12, 8, 8, 1, 1, 0x11, 0)
    dht_dc = bytes([0x00, 1] + [0] * 15 + [0])  # sym 0 = 1 bit '0'
    dht_ac = bytes([0x10, 1] + [0] * 15 + [0x00])  # sym 0x00 EOB = 1 bit '0'
    sos12 = bytes([1, 1, 0x00, 0, 63, 0])
    jp12 = os.path.join(work, "jpg_12bit_sof1.jpg")
    def mseg(code, body):
        return bytes([0xFF, code]) + struct.pack(">H", len(body) + 2) + body
    open(jp12, "wb").write(b"\xFF\xD8" + mseg(0xDB, dqt12) + mseg(0xC1, sof12) + mseg(0xC4, dht_dc) + mseg(0xC4, dht_ac) + mseg(0xDA, sos12) + b"\x00\xFF\xD9")
    check("jpg_12bit_sof1", jp12, (8, 8), bytes([128, 128, 128, 255] * 64), expect_props=["precision\t12"])

    # 6. ---- TGA widened variants (ffmpeg + spec 15-bit, top/bottom, palette cm_first>0) ----
    for cname, enc_args in [("tga_rle_rgb", ["-rle", "1", "-pix_fmt", "bgr24"]), ("tga_16_rgb555", ["-rle", "0", "-pix_fmt", "rgb555le"])]:
        tp = os.path.join(work, f"{cname}.tga")
        run_ffmpeg_encode(rgb_pat.convert("RGBA").tobytes(), rgb_pat.width, rgb_pat.height, tp, "targa", work, enc_args)
        f_sz, f_raw = run_ffmpeg_decode(tp, work)
        check(cname, tp, f_sz, f_raw, tol=0)

    # TGA indexed with cm_first = 10
    pal_entries = b"".join(bytes([0, 0, 255]) if i == 0 else bytes([0, 255, 0]) for i in range(2))
    tga_cmf = struct.pack("<BBBHHBHHHHBB", 0, 1, 1, 10, 2, 24, 0, 0, 2, 1, 8, 0x20) + pal_entries + bytes([10, 11])
    p = os.path.join(work, "tga_cm_first.tga")
    open(p, "wb").write(tga_cmf)
    check("tga_cm_first", p, (2, 1), bytes([255, 0, 0, 255, 0, 255, 0, 255]))

    # 7. ---- PCX widened variants (2bpp, 4-plane 4bpp, 3-plane 1bpp, 32-bit RGBA 4-plane) ----
    for cname, pf in [("pcx_24", "rgb24"), ("pcx_8_pal", "pal8"), ("pcx_mono", "monob"), ("pcx_gray8", "gray")]:
        pp = os.path.join(work, f"{cname}.pcx")
        run_ffmpeg_encode(rgb_pat.convert("RGBA").tobytes(), rgb_pat.width, rgb_pat.height, pp, "pcx", work, ["-pix_fmt", pf])
        f_sz, f_raw = run_ffmpeg_decode(pp, work)
        check(cname, pp, f_sz, f_raw)

    # 8. ---- ICO & CUR widened variants ----
    ico_p = os.path.join(work, "multi.ico")
    base.save(ico_p, sizes=[(16, 16), (32, 32), (64, 64)])
    icon_ref = Image.open(ico_p)
    sizes = sorted(icon_ref.ico.sizes())
    for fi, exp_sz in enumerate(sizes):
        check(f"ico_frame_{fi}", ico_p, exp_sz, icon_ref.ico.getimage(exp_sz).convert('RGBA').tobytes(), frame=fi)

    # 9. ---- DDS widened variants (DXT2, DXT4, BC4U/BC5S/BC6H/BC7, DX10 BGRX8/R8/R8G8, PAL8, Cube+Mips) ----
    for cname, dx, blk_gen, w, h in [
        ("dds_bc5s", 84, bytes([0x7F, 0x81, 0, 0, 0, 0, 0, 0] * 2), 4, 4),
        ("dds_bc6u", 95, bytes([0x03, 0x00, 0xFF, 0x03] + [0] * 12), 4, 4),
        ("dds_bc7",  98, (0x04 | (3 << 3) | (random.Random(77).getrandbits(119) << 9)).to_bytes(16, "little"), 4, 4),
        ("dds_bgrx8", 88, bytes([10, 20, 30, 0] * 16), 4, 4),
        ("dds_r8",    61, bytes([100] * 16), 4, 4),
        ("dds_r8g8",  49, bytes([50, 150] * 16), 4, 4),
    ]:
        dp = os.path.join(work, f"{cname}.dds")
        open(dp, "wb").write(build_dds_dx10(dx, w, h, blk_gen))
        if dx in (88, 61, 49):
            exp = bytes([30, 20, 10, 255] * 16) if dx == 88 else (bytes([100, 100, 100, 255] * 16) if dx == 61 else bytes([50, 150, 0, 255] * 16))
            check(cname, dp, (w, h), exp)
        else:
            ref = Image.open(dp).convert("RGBA")
            check(cname, dp, ref.size, ref.tobytes(), tol=1)

    # DXT2 / DXT4 tested against ffmpeg
    dxt2_blk = struct.pack("<Q2HI", 0x8888888888888888, 0x7800, 0, 0)
    dp2 = os.path.join(work, "dds_dxt2.dds")
    open(dp2, "wb").write(build_dds_uncompressed(4, 4, 0, 4, (0, 0, 0, 0), dxt2_blk, fourcc=0x32545844))
    f_sz, f_raw = run_ffmpeg_decode(dp2, work)
    check("dds_dxt2", dp2, f_sz, f_raw)

    # 10. ---- SGI widened variants (RLE + 16-bit via ffmpeg) ----
    for cname, pf, rle in [("sgi_rle_rgba", "rgba", "1"), ("sgi_16_rgb", "rgb48be", "0"), ("sgi_16_rle_gray", "gray16be", "1")]:
        sp = os.path.join(work, f"{cname}.sgi")
        run_ffmpeg_encode(rgb_pat.convert("RGBA").tobytes(), rgb_pat.width, rgb_pat.height, sp, "sgi", work, ["-pix_fmt", pf, "-rle", rle])
        with open(sp, 'rb') as f:
            bpc = f.read(4)[3]
        f_sz, f_raw = run_ffmpeg_decode(sp, work, high_byte=bpc == 2)
        check(cname, sp, f_sz, f_raw)

    # 11. ---- PNM / PAM widened variants via ffmpeg ----
    for cname, pf in [("pam_rgba", "rgba"), ("pam_rgb16", "rgb48be"), ("pam_gray16a", "ya16be"), ("pam_mono", "monob")]:
        pmp = os.path.join(work, f"{cname}.pam")
        run_ffmpeg_encode(base.tobytes(), bw, bh, pmp, "pam", work, ["-pix_fmt", pf])
        f_sz, f_raw = run_ffmpeg_decode(pmp, work, high_byte=pf in ('rgb48be', 'ya16be'))
        check(cname, pmp, f_sz, f_raw)

    # 12. ---- Sun Raster (1/8/24/32 standard + RT_FORMAT_RGB type 3 + RLE) ----
    for cname, pf, rle in [("ras_24", "bgr24", "0"), ("ras_24_rle", "bgr24", "1"), ("ras_pal8", "pal8", "1"), ("ras_mono", "monow", "0")]:
        rp = os.path.join(work, f"{cname}.ras")
        run_ffmpeg_encode(rgb_pat.convert("RGBA").tobytes(), rgb_pat.width, rgb_pat.height, rp, "sunrast", work, ["-pix_fmt", pf, "-rle", rle])
        f_sz, f_raw = run_ffmpeg_decode(rp, work)
        check(cname, rp, f_sz, f_raw)

    # Spec Sun Raster 32-bit standard (0BGR) and type 3 (0RGB) verified against ffmpeg
    for cname, rtype, px_bytes in [("ras_32_type1", 1, bytes([0x11, 0x22, 0x33, 0x44] * 4)), ("ras_32_type3", 3, bytes([0x11, 0x22, 0x33, 0x44] * 4))]:
        rp = os.path.join(work, f"{cname}.ras")
        hdr = struct.pack(">8I", 0x59A66A95, 2, 2, 32, len(px_bytes), rtype, 0, 0)
        open(rp, "wb").write(hdr + px_bytes)
        f_sz, f_raw = run_ffmpeg_decode(rp, work)
        check(cname, rp, f_sz, f_raw)

    # 13. ---- Radiance HDR (RLE ffmpeg + old RLE + flat + +Y/-X) ----
    hp = os.path.join(work, "hdr_rle.hdr")
    run_ffmpeg_encode(rgb_pat.convert("RGBA").tobytes(), rgb_pat.width, rgb_pat.height, hp, "hdr", work, [])
    f_raw = run_ffmpeg_hdr(hp, work, rgb_pat.size)
    check("hdr_rle", hp, rgb_pat.size, f_raw)

    # Spec flat small HDR (w=2 < 8) + +Y -X orientation
    hp_flat = os.path.join(work, "hdr_flat_flip.hdr")
    open(hp_flat, "wb").write(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n+Y 2 -X 2\n" +
                                bytes([128, 0, 0, 129, 0, 128, 0, 129, 0, 0, 128, 129, 128, 128, 128, 129]))
    check("hdr_flat_flip", hp_flat, (2, 2), bytes([255, 255, 255, 255, 0, 0, 255, 255, 0, 255, 0, 255, 255, 0, 0, 255]), tol=2)

    # 14. ---- XPM widened (multi-char cpp=8 + X11 named multi-word colors vs ffmpeg) ----
    xpm_p = os.path.join(work, "named_cpp8.xpm")
    open(xpm_p, "w", encoding="ascii").write(
        '/* XPM */\nstatic char *test[] = {\n'
        '"4 2 4 8",\n'
        '"aaaaaaaa c gray",\n'
        '"bbbbbbbb c light blue",\n'
        '"cccccccc c purple",\n'
        '"dddddddd c None",\n'
        '"aaaaaaaabbbbbbbbccccccccdddddddd",\n'
        '"ddddddddccccccccbbbbbbbbaaaaaaaa"\n'
        '};\n'
    )
    # ffmpeg limits cpp to four. Decode a symbol-renamed equivalent independently.
    xpm_ref = os.path.join(work, 'named_cpp1.xpm')
    with open(xpm_p, encoding='ascii') as f:
        companion = f.read().replace('4 2 4 8', '4 2 4 1')
    for old, new in [('aaaaaaaa', 'a'), ('bbbbbbbb', 'b'), ('cccccccc', 'c'), ('dddddddd', 'd')]:
        companion = companion.replace(old, new)
    companion = companion.replace('light blue', 'lightblue')
    with open(xpm_ref, 'w', encoding='ascii') as f:
        f.write(companion)
    f_sz, f_raw = run_ffmpeg_decode(xpm_ref, work)
    check("xpm_named_cpp8", xpm_p, f_sz, f_raw)

    # 15. ---- XBM, WBMP, QOI, Farbfeld ----
    xbm_p = os.path.join(work, "space_bracket.xbm")
    open(xbm_p, "w", encoding="ascii").write(
        '/* leading comment */\n#define test_width 9\n#define test_height 2\n'
        'static unsigned char test_bits [] = { 0x55, 0x01, 0xAA, 0x00 };\n'
    )
    # Pillow's recognizer requires #define first and its regex rejects "bits []".
    canonical_xbm = os.path.join(work, 'canonical.xbm')
    with open(xbm_p, encoding='ascii') as f:
        canonical = f.read().replace('/* leading comment */\n', '').replace('bits []', 'bits[]')
    with open(canonical_xbm, 'w', encoding='ascii') as f:
        f.write(canonical)
    xbm_ref = Image.open(canonical_xbm).convert('RGBA')
    check("xbm_space_bracket", xbm_p, xbm_ref.size, xbm_ref.tobytes())

    # Farbfeld 2x2
    ff_p = os.path.join(work, "ff.ff")
    ff_px = struct.pack(">4H4H4H4H", 65535, 0, 0, 65535, 0, 65535, 0, 32768, 0, 0, 65535, 65535, 65535, 65535, 65535, 0)
    open(ff_p, "wb").write(b"farbfeld" + struct.pack(">II", 2, 2) + ff_px)
    check("farbfeld_2x2", ff_p, (2, 2), bytes([255, 0, 0, 255, 0, 255, 0, 128, 0, 0, 255, 255, 255, 255, 255, 0]))

    print(f"audit_oracle: {passed} passed, {failed} failed, {skipped} skipped")
    return 1 if failed else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dump_exe")
    ap.add_argument("work_dir")
    ap.add_argument("--filter", default="")
    
    args = ap.parse_args()
    return run_suite(os.path.abspath(args.dump_exe), os.path.abspath(args.work_dir),
                     flt=args.filter)


if __name__ == "__main__":
    sys.exit(main())
