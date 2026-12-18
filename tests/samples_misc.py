# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Real-world sample pass for the lane-misc codecs.

usage: python -I samples_misc.py <xxvis_dump_frames> <samples root> <work dir> [--no-fuzz]

Decodes every sample of the lane's formats under <samples root> (read only)
with xxvis_dump_frames, then compares pixels with an independent decoder
where one exists: ffmpeg (qdraw) for PICT, Pillow for ICNS (each size Pillow
offers against the xxvis frame of the same size).  Also runs the damaged-input
pass on every sample.  Prints per-format counts.
"""
import os
import subprocess
import sys
import zlib

from PIL import Image

FFMPEG = r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"
EXTS = {".pct": "pict", ".pict": "pict", ".icns": "icns", ".ani": "ani", ".xcur": "xcursor", ".palm": "palm", ".otb": "otb",
        ".spr": "rosprite", ".ff9": "rosprite", ".six": "sixel", ".sixel": "sixel", ".miff": "miff", ".wpg": "wpg",
        ".raf": "raf", ".mrw": "mrw", ".x3f": "x3f"}
SKIP_DIRS = {"pictor"}  # .PIC there is PC Paint, not PICT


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


def read_dump(path):
    frames = []
    with open(path, "rb") as f:
        n = int(f.readline())
        for _ in range(n):
            w, h, delay = (int(v) for v in f.readline().split())
            frames.append((w, h, f.read(w * h * 4)))
    return frames


def diff(a, b):
    bad = worst = 0
    for i in range(0, len(a), 4):
        if a[i + 3] == 0 and b[i + 3] == 0:
            continue
        d = max(abs(a[i + k] - b[i + k]) for k in range(4))
        worst = max(worst, d)
        bad += d > 0
    return bad, worst


def reference(fmt, path, work):
    """List of (w, h, rgba) from an independent decoder, or None."""
    try:
        if fmt == "pict":
            out = os.path.join(work, "ref.png")
            if os.path.exists(out):
                os.remove(out)
            r = run([FFMPEG, "-v", "error", "-f", "qdraw_pipe", "-i", path, "-frames:v", "1", "-y", out], os.path.join(work, "ffmpeg.log"), 60)
            if r.returncode != 0 or not os.path.exists(out):
                return None, "ffmpeg: " + (r.stdout.strip().splitlines() or ["failed (exit %d)" % r.returncode])[-1]
            im = Image.open(out).convert("RGBA")
            return [(im.size[0], im.size[1], im.tobytes())], "ffmpeg"
        if fmt == "icns":
            im = Image.open(path)
            refs = []
            for s in im.info.get("sizes", []):
                try:
                    r = im.icns.getimage(s).convert("RGBA")
                    refs.append((r.size[0], r.size[1], r.tobytes()))
                except Exception:
                    pass
            return refs, "Pillow"
    except Exception as e:
        return None, "reference failed: %s" % e
    return None, "no independent decoder"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    fuzz = "--no-fuzz" not in sys.argv
    dump, root, work = (os.path.abspath(a) for a in args[:3])
    os.makedirs(work, exist_ok=True)
    stats = {}
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in SKIP_DIRS]
        for name in sorted(fn):
            fmt = EXTS.get(os.path.splitext(name)[1].lower())
            if not fmt:
                continue
            path = os.path.join(dp, name)
            st = stats.setdefault(fmt, {"files": 0, "decode": 0, "match": 0, "differ": 0, "noref": 0, "fail": 0, "fuzz_bad": 0})
            st["files"] += 1
            raw = os.path.join(work, "out.raw")
            try:
                r = run([dump, path, raw], os.path.join(work, "dump.log"), 60)
            except subprocess.TimeoutExpired:
                print("HANG   %-8s %s" % (fmt, path))
                st["fail"] += 1
                continue
            out = r.stdout.strip()
            ok = r.returncode == 0
            refs, how = reference(fmt, path, work)
            if not ok:
                st["fail"] += 1
                print("FAIL   %-8s %s: %s (exit %d) | reference: %s" % (fmt, os.path.relpath(path, root), out, r.returncode, how if refs is None else "%s decodes it" % how))
            else:
                st["decode"] += 1
                got = read_dump(raw)
                if not refs:
                    st["noref"] += 1
                    print("DECODE %-8s %s: %s | %s" % (fmt, os.path.relpath(path, root), out, how))
                else:
                    msgs, all_ok = [], True
                    for (w, h, px) in refs:
                        cands = [g for g in got if (g[0], g[1]) == (w, h)]
                        if not cands:
                            all_ok = False
                            msgs.append("%dx%d missing" % (w, h))
                            continue
                        best = min((diff(px, g[2]) for g in cands), key=lambda t: (t[0], t[1]))
                        if best[0]:
                            all_ok = False
                        msgs.append("%dx%d %s" % (w, h, "exact" if not best[0] else "%d px differ (max %d)" % best))
                    st["match" if all_ok else "differ"] += 1
                    print("%s %-8s %s: %s | vs %s: %s" % ("MATCH " if all_ok else "DIFFER", fmt, os.path.relpath(path, root), out, how, "; ".join(msgs)))
            if fuzz:
                try:
                    fr = run([dump, "--fuzz", path, str(zlib.crc32(name.encode())), "200"], os.path.join(work, "fuzz.log"), 600)
                    if fr.returncode != 0:
                        st["fuzz_bad"] += 1
                        print("FUZZ-FAIL %s exit %d" % (name, fr.returncode))
                    else:
                        print("   fuzz: %s" % fr.stdout.strip())
                except subprocess.TimeoutExpired:
                    st["fuzz_bad"] += 1
                    print("FUZZ-FAIL %s timeout" % name)
    for fmt, st in sorted(stats.items()):
        print("%-8s files %d decode %d match %d differ %d no-reference %d fail %d damaged-input failures %d" % (
            fmt, st["files"], st["decode"], st["match"], st["differ"], st["noref"], st["fail"], st["fuzz_bad"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
