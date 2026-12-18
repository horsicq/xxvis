# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Damaged-input pass of lane hard: every input file is cut at 14 places and damaged 40 times with a seeded
generator (bit flips and random bytes, every third variant in the first 96 bytes); the decoder (best: the
AddressSanitizer build) must end with 0 (decoded) or 2 (clean error) within 5 s and without a sanitizer report.
The decoded picture goes to NUL, so that the time is the decoder's and not the disk's.

usage: python -I damage_hard.py <xxvis_dump> <work dir> <report.tsv> <max file bytes> <max files per kind and folder> <folder>..."""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hard_run import capped

KIND = {".exr": "exr", ".jp2": "jp2", ".j2k": "jp2", ".j2c": "jp2", ".jpc": "jp2", ".pgx": "pgx", ".webp": "webp", ".jb2": "jbig2", ".jbig2": "jbig2"}


def variants(data, rng):
    n = len(data)
    for cut in sorted(set([0, 1, 4, 11, 16, 33, n // 7, n // 3, n // 2, (n * 2) // 3, (n * 9) // 10, n - 9, n - 2, n - 1])):
        if 0 <= cut < n:
            yield "cut%d" % cut, data[:cut]
    for k in range(40):
        b = bytearray(data)
        for _ in range(1 + (k % 4) * 3):
            pos = rng.randrange(n) if k % 3 else rng.randrange(min(n, 96))
            b[pos] = rng.randrange(256) if k % 2 else b[pos] ^ (1 << rng.randrange(8))
        yield "flip%d" % k, bytes(b)


def main():
    dump, work, report = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]), sys.argv[3]
    max_bytes, max_files = int(sys.argv[4]), int(sys.argv[5])
    os.makedirs(work, exist_ok=True)
    rng = random.Random(20261218)
    only = [k for k in os.environ.get("XX_DAMAGE_KINDS", "").split(",") if k]  # e.g. jp2,jbig2: only these kinds
    stats = {}
    with open(report, "w") as out:
        for folder in sys.argv[6:]:
            found = {}
            for root, dirs, names in os.walk(folder):
                dirs.sort()
                for nm in sorted(names):
                    ext = os.path.splitext(nm)[1].lower()
                    kind = KIND.get(ext)
                    path = os.path.join(root, nm)
                    if not kind or nm.startswith(("_", "bad_", "crash_", "hang_")) or (only and kind not in only):
                        continue
                    size = os.path.getsize(path)
                    if size == 0 or size > max_bytes or len(found.setdefault(kind, [])) >= 20000:
                        continue
                    found[kind].append(path)
            for kind in sorted(found):
                paths = found[kind]
                if len(paths) > max_files:  # evenly spaced, so that every group of names is taken
                    paths = [paths[(i * len(paths)) // max_files] for i in range(max_files)]
                for path in paths:
                    ext = os.path.splitext(path)[1].lower()
                    with open(path, "rb") as f:
                        data = f.read()
                    st = stats.setdefault(kind, [0, 0, 0, 0, 0])  # files, variants, decoded, clean error, bad
                    st[0] += 1
                    tmp = os.path.join(work, "_damaged" + ext)
                    for label, blob in variants(data, rng):
                        with open(tmp, "wb") as f:
                            f.write(blob)
                        rc, text = capped([dump, tmp, "NUL"], timeout=5)  # the picture is not kept: no disk time for huge canvases
                        st[1] += 1
                        if rc == 0 and "Sanitizer" not in text:
                            st[2] += 1
                        elif rc == 2 and "Sanitizer" not in text:
                            st[3] += 1
                        else:
                            st[4] += 1
                            what = "HANG" if rc == 124 else "MEMCAP" if rc == 126 else "SANITIZER" if "Sanitizer" in text else "rc=%d" % rc
                            keep = os.path.join(work, "bad_%s_%d_%s%s" % (kind, st[4], label, ext))
                            if st[4] <= 40:
                                with open(keep, "wb") as f:
                                    f.write(blob)
                            first = ""
                            for line in text.splitlines():
                                if "ERROR: AddressSanitizer" in line or "SUMMARY" in line:
                                    first += line.strip()[:200] + " | "
                            out.write("%s\t%s\t%s\t%s\t%s\t%s\n" % (kind, what, path, label, os.path.basename(keep), first))
                            out.flush()
        out.write("# kind files variants decoded clean_error bad\n")
        for kind in sorted(stats):
            out.write("# %s %d %d %d %d %d\n" % tuple([kind] + stats[kind]))
    for kind in sorted(stats):
        print("%s: files %d, variants %d, decoded %d, clean error %d, BAD %d" % tuple([kind] + stats[kind]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
