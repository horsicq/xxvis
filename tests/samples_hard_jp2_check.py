# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Second look at the JPEG 2000 sample files whose 8-bit picture differs from Pillow's or ffmpeg's RGBA conversion in
samples_hard.py.  Those conversions add their own conventions (Pillow wraps samples above 8 bits and maps subsampled
or 2 / 4 component pictures its own way; ffmpeg scales low bit depths by a shift and converts XYZ and YUV with
swscale).  Here ffmpeg's decoder output is taken in its native pixel format, the component samples are brought back
to their SIZ precision, and the picture xx_jp2_codec.c documents is built from them: components shown as gray / gray
+ alpha / RGB / RGBA, each sample repeated over its subsampling cell, sYCC converted with the codec's formula,
samples reduced to 8 bits by v >> (precision - 8) or v * 255 / max.  A zero difference means the decoded samples are
the same and only the presentation differs.

usage: python -I samples_hard_jp2_check.py <xxvis_dump> <work dir> <sample root> <samples_jp2.tsv> <report.tsv>"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from hard_run import capped

FFMPEG = r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"
CHROMA = {"444": (0, 0), "422": (1, 0), "420": (1, 1), "440": (0, 1), "411": (2, 0), "410": (2, 2)}


def siz_of(path):
    with open(path, "rb") as f:
        hd = f.read(1 << 20)
    q = hd.find(b"\xff\x4f\xff\x51")
    if q < 0:
        return None
    q += 2
    X1, Y1, X0, Y0 = [int.from_bytes(hd[q + 6 + 4 * i:q + 10 + 4 * i], "big") for i in range(4)]
    n = int.from_bytes(hd[q + 38:q + 40], "big")
    comps = [((hd[q + 40 + 3 * i] & 0x7f) + 1, hd[q + 41 + 3 * i], hd[q + 42 + 3 * i]) for i in range(min(n, 4))]
    info = {"X0": X0, "Y0": Y0, "X1": X1, "Y1": Y1, "n": n, "comps": comps, "sycc": False, "boxes": ""}
    head = hd[:q]
    k = head.find(b"colr")
    if k >= 0 and head[k + 4] == 1 and int.from_bytes(head[k + 7:k + 11], "big") == 18:
        info["sycc"] = True
    info["boxes"] = " ".join(t.decode() for t in (b"pclr", b"cmap", b"cdef") if t in head)
    return info


def planes_of(raw, fmt, w, h):
    """ffmpeg's native frame as a list of (plane, depth)."""
    m = re.fullmatch(r"gray(\d+)?(le)?", fmt)
    if m:
        d = int(m.group(1) or 8)
        return [(np.fromfile(raw, "u1" if d == 8 else "<u2").reshape(h, w).astype(np.int64), d)]
    if fmt in ("ya8", "ya16le", "rgb24", "rgba", "rgb48le", "rgba64le", "xyz12le"):
        n = {"ya8": 2, "ya16le": 2, "rgb24": 3, "rgba": 4, "rgb48le": 3, "rgba64le": 4, "xyz12le": 3}[fmt]
        d = 8 if fmt in ("ya8", "rgb24", "rgba") else 16
        a = np.fromfile(raw, "u1" if d == 8 else "<u2").reshape(h, w, n).astype(np.int64)
        return [(a[:, :, i], d) for i in range(n)]
    m = re.fullmatch(r"yuvj?(a)?(\d\d\d)p(\d+)?(le)?", fmt)
    if m and m.group(2) in CHROMA:
        d = int(m.group(3) or 8)
        sx, sy = CHROMA[m.group(2)]
        a = np.fromfile(raw, "u1" if d == 8 else "<u2").astype(np.int64)
        cw, ch = -((-w) >> sx), -((-h) >> sy)
        out, at = [], 0
        for pw, ph in [(w, h), (cw, ch), (cw, ch)] + ([(w, h)] if m.group(1) else []):
            out.append((a[at:at + pw * ph].reshape(ph, pw), d))
            at += pw * ph
        return out
    return None


def to8(v, prec):
    mx = (1 << prec) - 1
    v = np.clip(v, 0, mx)
    return v >> (prec - 8) if prec > 8 else v if prec == 8 else (v * 255 + mx // 2) // mx


def main():
    dump, work, root, tsv, report = sys.argv[1:6]
    raw, ffraw = os.path.join(work, "_jp2chk.raw"), os.path.join(work, "_jp2chk_ff.raw")
    counts = {}
    with open(tsv) as rows, open(report, "w") as out:
        for line in rows:
            f = line.rstrip("\n").split("\t")
            if len(f) < 2 or not f[0].startswith(("MISMATCH", "SIZE", "near")):
                continue
            path = os.path.join(root, f[1])
            info = siz_of(path)
            verdict, detail = "", ""
            if os.path.isfile(ffraw):
                os.remove(ffraw)
            rc, log = capped([FFMPEG, "-hide_banner", "-nostdin", "-y", "-c:v", "jpeg2000", "-i", path, "-frames:v", "1", "-f", "rawvideo", ffraw], timeout=120)
            m = re.search(r"Output #0.*?Video: rawvideo.*?\b((?:gray|ya|rgb|bgr|yuv|xyz|pal|gbr)\w*)\b.*?, (\d+)x(\d+)", log, re.S)
            rc2, _ = capped([dump, path, raw], timeout=120)
            if info is None or rc2 != 0:
                verdict = "not checked"
                detail = "no SIZ or xxvis failed"
            elif rc != 0 or not m or not os.path.isfile(ffraw):
                verdict, detail = "ffmpeg does not decode it", ""
            else:
                fmt, w, h = m.group(1), int(m.group(2)), int(m.group(3))
                pl = planes_of(ffraw, fmt, w, h)
                with open(raw, "rb") as fh:
                    mw, mh = map(int, fh.readline().split()[:2])
                    mine = np.frombuffer(fh.read(), np.uint8).reshape(mh, mw, 4).astype(np.int64)
                detail = "ffmpeg %s %dx%d; SIZ %d components %s %s" % (fmt, w, h, info["n"], info["comps"], info["boxes"])
                if pl is None or info["boxes"].startswith("pclr") or len(pl) < min(info["n"], 4) and len(pl) != 3:
                    verdict = "not checked"
                    detail += " (palette or a pixel format this script does not read)"
                else:
                    n = min(info["n"], len(pl), 4)
                    X0, Y0 = info["X0"], info["Y0"]
                    ys, xs = np.arange(mh) + Y0, np.arange(mw) + X0
                    shown, ok = [], True
                    for c in range(n):
                        prec, dx, dy = info["comps"][c]
                        p, depth = pl[c]
                        v = p >> (depth - prec) if depth >= prec else p
                        cw, ch = -(-info["X1"] // dx) - -(-X0 // dx), -(-info["Y1"] // dy) - -(-Y0 // dy)
                        if v.shape != (ch, cw):
                            ok = False
                            detail += "; component %d: ffmpeg plane %dx%d, component %dx%d" % (c, v.shape[1], v.shape[0], cw, ch)
                            break
                        iy = np.clip(ys // dy - -(-Y0 // dy), 0, ch - 1)
                        ix = np.clip(xs // dx - -(-X0 // dx), 0, cw - 1)
                        shown.append(to8(v, prec)[iy][:, ix])
                    if not ok:
                        verdict = "not checked"
                    else:
                        if n >= 3 and (info["sycc"] or fmt.startswith("yuv")):
                            yy, cb, cr = shown[0].astype(np.float64), shown[1] - 128.0, shown[2] - 128.0
                            shown[0] = np.clip(np.floor(yy + 1.402 * cr + 0.5), 0, 255).astype(np.int64)
                            shown[1] = np.clip(np.floor(yy - 0.344136 * cb - 0.714136 * cr + 0.5), 0, 255).astype(np.int64)
                            shown[2] = np.clip(np.floor(yy + 1.772 * cb + 0.5), 0, 255).astype(np.int64)
                        chan = {1: [0, 0, 0], 2: [0, 0, 0, 1], 3: [0, 1, 2], 4: [0, 1, 2, 3]}[n]
                        model = np.stack([shown[c] for c in chan], axis=2)
                        d = np.abs(mine[:, :, :len(chan)] - model)
                        worst = int(d.max())
                        verdict = "same samples" if worst == 0 else "within 1" if worst <= 1 else "DIFFERENT"
                        detail = "max diff %d, %.4f%% above 1; " % (worst, (d > 1).mean() * 100) + detail
            counts[verdict] = counts.get(verdict, 0) + 1
            out.write("%s\t%s\t%s\t%s\n" % (verdict, f[1], f[0], detail))
            out.flush()
    for k in sorted(counts):
        print("%-28s %d" % (k, counts[k]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
