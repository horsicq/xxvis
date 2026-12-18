# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Runs xxvis_dump over real-world sample folders for the hard codecs and
compares with Pillow / OpenCV / ffmpeg where they decode the file.

usage: python -I samples_hard.py <xxvis_dump> <work dir> <report.tsv> <kind> <folder> [<folder> ...]
kind: exr | jp2 | webp | pgx | jbig2

Per file: xxvis status (ok / error text / CRASH / HANG), the reference decoder
used, the maximum channel difference and the share of pixels above the
tolerance.  The sample folders are only read.
"""
import os
import sys

os.environ["OPENCV_IO_ENABLE_OPENEXR"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from PIL import Image
from hard_run import capped

Image.MAX_IMAGE_PIXELS = 1 << 26
MAX_COMPARE_PIXELS = 1 << 26  # bigger images are run for crash/hang only: the comparison would need gigabytes
FFMPEG = os.environ.get("XX_FFMPEG", r"C:\ProgramData\chocolatey\bin\ffmpeg.exe")
EXT = {"exr": (".exr",), "jp2": (".jp2", ".j2k", ".j2c", ".jpc", ".jpx", ".jpf", ".jph", ".jhc"), "webp": (".webp",), "pgx": (".pgx",),
       "jbig2": (".jb2", ".jbig2")}
TOL = {"exr": 1, "jp2": 2, "webp": 3, "pgx": 0, "jbig2": 0}
TIMEOUT = 60
FF_RAW = "_ff.raw"  # set in main


def ff_probe_size(path, extra=()):
    import re
    rc, text = capped([FFMPEG, "-hide_banner"] + list(extra) + ["-i", path], timeout=60)
    m = re.search(r"Video: .*? (\d+)x(\d+)[, ]", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def ref_pillow(path):
    im = Image.open(path)
    im.seek(0)
    if im.mode.startswith("I;16") or im.mode == "I":
        im = im.convert("I").point(lambda v: v * (1.0 / 256)).convert("L")
    return np.asarray(im.convert("RGBA")), "Pillow"


def ref_ffmpeg_rgba(path, extra=()):
    size = ff_probe_size(path, extra)
    if not size:
        raise RuntimeError("ffmpeg cannot open")
    if size[0] * size[1] > MAX_COMPARE_PIXELS:
        raise RuntimeError("too big to compare")
    rc, text = capped([FFMPEG, "-hide_banner", "-loglevel", "error", "-y"] + list(extra) + ["-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", FF_RAW],
                      timeout=120)
    need = size[0] * size[1] * 4
    if rc != 0 or not os.path.isfile(FF_RAW) or os.path.getsize(FF_RAW) < need:
        raise RuntimeError("ffmpeg cannot decode")
    with open(FF_RAW, "rb") as f:
        return np.frombuffer(f.read(need), dtype=np.uint8).reshape(size[1], size[0], 4), "ffmpeg"


def ref_exr(path):
    import cv2
    from oracle_hard_fixtures import exr_tonemap
    m = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if m is None:
        raise RuntimeError("OpenCV cannot read")
    if m.ndim == 2:
        return exr_tonemap(np.stack([m, m, m], axis=2), None), "OpenCV"
    if m.shape[2] == 4:
        return exr_tonemap(m[:, :, 2::-1], m[:, :, 3]), "OpenCV"
    return exr_tonemap(m[:, :, 2::-1], None), "OpenCV"


def reference(kind, path):
    errs = []
    if kind == "exr":
        try:
            return ref_exr(path)
        except Exception as e:
            errs.append("OpenCV: %s" % str(e)[:60])
    elif kind in ("jp2", "webp"):
        try:
            return ref_pillow(path)
        except Exception as e:
            errs.append("Pillow: %s" % str(e)[:60])
        if kind == "jp2":
            try:
                return ref_ffmpeg_rgba(path, ("-c:v", "jpeg2000"))
            except Exception as e:
                errs.append("ffmpeg: %s" % str(e)[:60])
    elif kind == "pgx":
        try:
            return ref_ffmpeg_rgba(path, ("-f", "pgx_pipe"))
        except Exception as e:
            errs.append("ffmpeg: %s" % str(e)[:60])
    return None, "; ".join(errs) if errs else "no reference decoder"


def judge(kind, data, w, h, ref):
    if (h, w) != ref.shape[:2]:
        return "SIZE MISMATCH", "xxvis %dx%d reference %dx%d" % (w, h, ref.shape[1], ref.shape[0])
    got = data.reshape(h, w, 4).astype(np.int16)
    rf = ref.astype(np.int16)
    diff = np.abs(got - rf).max(axis=2)
    diff[(got[:, :, 3] == 0) & (rf[:, :, 3] == 0)] = 0
    worst = int(diff.max())
    share = float((diff > TOL[kind]).mean())
    detail = "max diff %d, %.4f%% of pixels above %d" % (worst, share * 100, TOL[kind])
    return ("match" if worst <= TOL[kind] else ("near (max diff <= 8)" if worst <= 8 else "MISMATCH")), detail


def main():
    dump, work, report, kind = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]), sys.argv[3], sys.argv[4]
    os.makedirs(work, exist_ok=True)
    files = []
    for folder in sys.argv[5:]:
        for root, _, names in os.walk(folder):
            for nm in sorted(names):
                if nm.lower().endswith(EXT[kind]):
                    files.append(os.path.join(root, nm))
    global FF_RAW
    raw = os.path.join(work, "_sample_%s.raw" % kind)
    FF_RAW = os.path.join(work, "_sample_%s_ff.raw" % kind)
    counts = {}
    out = open(report, "w", encoding="utf-8")
    out.write("verdict\tfile\txxvis\treference\tdetail\n")
    for path in files:
        rc, text = capped([dump, path, raw], timeout=TIMEOUT)
        dims = (0, 0)
        if rc == 0:
            xx = "ok"
            fl = text.split()
            if len(fl) >= 3 and fl[1].isdigit() and fl[2].isdigit():
                dims = (int(fl[1]), int(fl[2]))
        elif rc == 2:
            xx = text.strip()[:200] or "ERROR"
        elif rc == 124:
            xx = "HANG"
        elif rc == 126 or "0xC0000017" in text or "MemoryError" in text:
            xx = "MEMCAP"
        else:
            xx = "CRASH rc=%d" % rc
        refname = ""
        detail = ""
        if dims[0] * dims[1] > MAX_COMPARE_PIXELS:
            ref, refname = None, "too big to compare"
        else:
            try:
                ref, refname = reference(kind, path)
            except Exception as e:
                ref, refname = None, "reference failed: %s" % str(e)[:60]
        if xx == "ok":
            if ref is None:
                verdict = "decoded, no reference"
            else:
                with open(raw, "rb") as f:
                    head = f.readline().split()
                    w, h = int(head[0]), int(head[1])
                    data = np.frombuffer(f.read(), dtype=np.uint8)
                verdict, detail = judge(kind, data, w, h, ref)
                if kind == "jp2" and refname == "Pillow" and verdict != "match":
                    # Pillow wraps out-of-range samples and mishandles some subsampled layouts: ask ffmpeg too
                    try:
                        ref2, _ = ref_ffmpeg_rgba(path, ("-c:v", "jpeg2000"))
                        v2, d2 = judge(kind, data, w, h, ref2)
                        if v2 == "SIZE MISMATCH":
                            # ffmpeg shows a picture whose components are all subsampled at component resolution
                            with open(path, "rb") as f:
                                hd = f.read(1 << 16)
                            q = hd.find(b"\xff\x4f\xff\x51") + 2
                            if q >= 2:
                                X0, Y0 = int.from_bytes(hd[q + 14:q + 18], "big"), int.from_bytes(hd[q + 18:q + 22], "big")
                                dx, dy = max(1, hd[q + 41]), max(1, hd[q + 42])
                                sub = np.ascontiguousarray(data.reshape(h, w, 4)[-(-Y0 // dy) * dy - Y0::dy, -(-X0 // dx) * dx - X0::dx])
                                if (dx > 1 or dy > 1) and sub.shape == ref2.shape:
                                    v2, d2 = judge(kind, sub.reshape(-1), sub.shape[1], sub.shape[0], ref2)
                                    d2 += " on the component grid /%dx%d" % (dx, dy)
                        if v2 == "match":
                            verdict, detail, refname = "match", d2 + " (Pillow differs: " + detail + ")", "ffmpeg"
                    except Exception:
                        pass
        elif xx.startswith("CRASH") or xx in ("HANG", "MEMCAP"):
            verdict = xx.split()[0]
        else:
            verdict = "xxvis fails, reference decodes" if ref is not None else "both fail"
        counts[verdict] = counts.get(verdict, 0) + 1
        ref = None
        out.write("\t".join([verdict, os.path.relpath(path, os.path.commonpath(sys.argv[5:]) if len(sys.argv) > 6 else sys.argv[5]), xx.replace("\n", " "), refname, detail]) + "\n")
        out.flush()
    out.close()
    print("%s: %d files" % (kind, len(files)))
    for k in sorted(counts):
        print("  %-34s %d" % (k, counts[k]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
