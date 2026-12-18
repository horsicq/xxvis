# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""JPEG 2000 conformance codestreams (ITU-T T.803 p0_* / p1_*) against the reference decodes of the OpenJPEG data
set: baseline/conformance/c1<name>_<component>.pgx holds every component as OpenJPEG decodes it.  xxvis shows
components 0..2 as R, G, B (one component as gray, the last of 2 or 4 as alpha) without a colour transform for
these raw codestreams, so every shown channel can be compared with its component, reduced to 8 bits the way the
codec documents (offset signed samples by half the range, then >> (precision - 8)).

usage: python -I conformance_j2k.py <xxvis_dump> <work dir> <openjpeg_data dir> <report.tsv>"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from hard_run import capped


def read_pgx(path):
    with open(path, "rb") as f:
        head = f.readline().split()
        big = head[1] == b"ML"
        signed = head[2].startswith(b"-")
        rest = [t for t in head[2:] if t not in (b"+", b"-")]
        if head[2] in (b"+", b"-"):
            prec, w, h = int(rest[0]), int(rest[1]), int(rest[2])
        else:
            prec, w, h = abs(int(head[2])), int(head[3]), int(head[4])
        size = 1 if prec <= 8 else 2 if prec <= 16 else 4
        dt = np.dtype(("i" if signed else "u") + str(size)).newbyteorder(">" if big else "<")
        a = np.frombuffer(f.read(w * h * size), dtype=dt).astype(np.int64).reshape(h, w)
    if signed:
        a = a + (1 << (prec - 1))
    a = np.clip(a, 0, (1 << prec) - 1)
    if prec > 8:
        a = a >> (prec - 8)
    elif prec < 8:
        a = (a * 255 + ((1 << prec) - 1) // 2) // ((1 << prec) - 1)
    return a, prec, signed


def other_files(dump, work, src, base, rows, counts):
    """The other conformance files (a1..g4 class files, JP2 files, zoo, subsampling) against the PPM / PGM / TIFF
    reference pictures of the data set, read with Pillow."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 1 << 26
    raw = os.path.join(work, "_conf.raw")
    for nm in sorted(os.listdir(src)):
        stem, ext = os.path.splitext(nm)
        if ext.lower() not in (".j2c", ".jp2", ".j2k") or stem.startswith(("p0_", "p1_")):
            continue
        if len(sys.argv) > 5 and sys.argv[5] not in stem:
            continue
        refs = [os.path.join(base, stem + e) for e in (".ppm", ".tif", ".pgm") if os.path.isfile(os.path.join(base, stem + e))]
        if not refs and stem.startswith("file") and os.path.isfile(os.path.join(base, "jp2_%s.tif" % stem[4:])):
            refs = [os.path.join(base, "jp2_%s.tif" % stem[4:])]
        k = 0
        while not refs and os.path.isfile(os.path.join(base, "%s_%d.pgm" % (stem, k))):
            k += 1
        percomp = k > 0
        if percomp:
            refs = [os.path.join(base, "%s_%d.pgm" % (stem, i)) for i in range(k)]
        with open(os.path.join(src, nm), "rb") as f:
            hd = f.read(1 << 16)
        q = hd.find(b"\xff\x4f\xff\x51") + 2
        X1, Y1, X0, Y0 = [int.from_bytes(hd[q + 6 + 4 * i:q + 10 + 4 * i], "big") for i in range(4)]
        ncomp = int.from_bytes(hd[q + 38:q + 40], "big")
        sub = [(hd[q + 41 + 3 * i], hd[q + 42 + 3 * i]) for i in range(min(ncomp, 4))]
        rc, text = capped([dump, os.path.join(src, nm), raw], timeout=120)
        if rc != 0:
            verdict, detail = "xxvis fails", text.strip()[:80] or "rc %d" % rc
        elif not refs:
            verdict, detail = "decoded, no reference", ""
        else:
            with open(raw, "rb") as f:
                w, h = map(int, f.readline().split()[:2])
                got = np.frombuffer(f.read(), np.uint8).reshape(h, w, 4).astype(np.int64)
            worst, parts = 0, []
            try:
                for ci, path in enumerate(refs[:4]):
                    im = Image.open(path)
                    mode = im.mode
                    if mode in ("I;16", "I;16B", "I"):
                        ref = np.asarray(im).astype(np.int64) >> 8
                        ref = ref[:, :, None]
                    else:
                        ref = np.asarray(im.convert("RGBA" if "A" in mode or "transparency" in im.info else "L" if mode in ("L", "1") else "RGB")).astype(np.int64)
                        if ref.ndim == 2:
                            ref = ref[:, :, None]
                    chans = [(3 if (ncomp in (2, 4) and ci == ncomp - 1) else ci)] if percomp else list(range(ref.shape[2]))
                    dx, dy = sub[ci] if percomp else sub[0]
                    mine = got
                    note = ""
                    if (h, w) != ref.shape[:2]:
                        ox, oy = -(-X0 // dx) * dx - X0, -(-Y0 // dy) * dy - Y0
                        mine = got[oy::dy, ox::dx]
                        note = " on the component grid /%dx%d" % (dx, dy)
                    elif dx > 1 or dy > 1:
                        # before the first sample of a subsampled component the reference is black; xxvis repeats the first sample
                        ox, oy = -(-X0 // dx) * dx - X0, -(-Y0 // dy) * dy - Y0
                        if ox or oy:
                            mine, ref = mine[oy:, ox:], ref[oy:, ox:]
                            note = " without the %d columns / %d rows before the first sample" % (ox, oy)
                    if mine.shape[:2] != ref.shape[:2]:
                        parts.append("size %dx%d vs reference %dx%d" % (w, h, ref.shape[1], ref.shape[0]))
                        worst = 999
                        continue
                    d = np.abs(mine[:, :, chans] - ref)
                    worst = max(worst, int(d.max()))
                    parts.append("%s %s%s: max %d, >1: %.3f%%, >2: %.3f%%" % (os.path.splitext(path)[1][1:], mode, note, d.max(), (d > 1).mean() * 100, (d > 2).mean() * 100))
            except Exception as e:
                parts.append("reference unreadable: %s" % str(e)[:60])
                worst = 998
            verdict = "match" if worst == 0 else "within 1" if worst <= 1 else "within 2" if worst <= 2 else "reference unreadable" if worst == 998 else "MISMATCH"
            detail = "; ".join(parts)
        counts[verdict] = counts.get(verdict, 0) + 1
        rows.append("%s\t%s\t%s" % (verdict, nm, detail))


def main():
    dump, work, data, report = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]), sys.argv[3], sys.argv[4]
    src = os.path.join(data, "input", "conformance")
    base = os.path.join(data, "baseline", "conformance")
    raw = os.path.join(work, "_conf.raw")
    rows = []
    counts = {}
    for nm in sorted(os.listdir(src)):
        stem, ext = os.path.splitext(nm)
        if ext.lower() != ".j2k" or not (stem.startswith("p0_") or stem.startswith("p1_")):
            continue
        if len(sys.argv) > 5 and sys.argv[5] not in stem:
            continue
        with open(os.path.join(src, nm), "rb") as f:
            hd = f.read(4096)
        q = hd.find(b"\xff\x51")
        X1, Y1, X0, Y0 = [int.from_bytes(hd[q + 6 + 4 * i:q + 10 + 4 * i], "big") for i in range(4)]
        ncomp = int.from_bytes(hd[q + 38:q + 40], "big")
        sub = [(hd[q + 41 + 3 * i], hd[q + 42 + 3 * i]) for i in range(min(ncomp, 4))]
        refs = []
        k = 0
        while os.path.isfile(os.path.join(base, "c1%s_%d.pgx" % (stem, k))):
            refs.append(os.path.join(base, "c1%s_%d.pgx" % (stem, k)))
            k += 1
        rc, text = capped([dump, os.path.join(src, nm), raw], timeout=120)
        if rc != 0:
            verdict, detail = "xxvis fails", text.strip()[:80] or "rc %d" % rc
        elif not refs:
            verdict, detail = "decoded, no reference", ""
        else:
            with open(raw, "rb") as f:
                w, h = map(int, f.readline().split())
                got = np.frombuffer(f.read(), np.uint8).reshape(h, w, 4).astype(np.int64)
            ncomp_shown = min(len(refs), 4)
            chan = {1: [0], 2: [0, 3], 3: [0, 1, 2], 4: [0, 1, 2, 3]}[ncomp_shown]
            worst, parts, reduced = 0, [], False
            for ci, path in enumerate(refs[:ncomp_shown]):
                ref, prec, signed = read_pgx(path)
                rh, rw = ref.shape
                dx, dy = sub[ci]
                # component sample i sits at reference grid position ceil(X0 / dx) * dx + i * dx
                ox, oy = -(-X0 // dx) * dx - X0, -(-Y0 // dy) * dy - Y0
                mine = got[oy::dy, ox::dx, chan[ci]]
                if mine.shape != ref.shape and (rw, rh) in [(-(-mine.shape[1] // (1 << k)), -(-mine.shape[0] // (1 << k))) for k in range(1, 6)]:
                    parts.append("c%d: the reference is a reduced-resolution decode (%dx%d), not comparable" % (ci, rw, rh))
                    reduced = True
                    continue
                if mine.shape != ref.shape:
                    parts.append("c%d size %s vs %s" % (ci, mine.shape[::-1], ref.shape[::-1]))
                    worst = 999
                    continue
                d = np.abs(mine - ref)
                worst = max(worst, int(d.max()))
                parts.append("c%d(%d%s) max %d, >1: %.3f%%" % (ci, prec, "s" if signed else "u", d.max(), (d > 1).mean() * 100))
            verdict = "reference at reduced resolution" if reduced and worst == 0 else "match" if worst == 0 else "within 1" if worst <= 1 else "within 2" if worst <= 2 else "MISMATCH"
            detail = "; ".join(parts)
        counts[verdict] = counts.get(verdict, 0) + 1
        rows.append("%s\t%s\t%s" % (verdict, nm, detail))
    other_files(dump, work, src, base, rows, counts)
    with open(report, "w") as f:
        f.write("\n".join(rows) + "\n")
    print("\n".join(rows))
    print(sorted(counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
