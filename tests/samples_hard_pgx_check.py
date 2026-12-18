# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""PGX files whose 8-bit picture differs from ffmpeg's 8-bit conversion in samples_hard.py: ffmpeg's exact samples
(gray16le; its pgx decoder left-aligns the offset sample in 8 or 16 bits) are reduced the way xx_pgx_codec.c
documents (v * 255 / max, rounded) and compared again.  A zero difference shows that only the 8-bit scaling
convention differs.

usage: python -I samples_hard_pgx_check.py <xxvis_dump> <work dir> <sample root> <samples_pgx.tsv>"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from hard_run import capped

FFMPEG = r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"


def main():
    dump, work, root, tsv = sys.argv[1:5]
    raw, raw16 = os.path.join(work, "_pgxchk.raw"), os.path.join(work, "_pgxchk16.raw")
    res = {}
    with open(tsv) as rows:
        for line in rows:
            f = line.rstrip("\n").split("\t")
            if len(f) < 2 or f[0] in ("verdict", "match"):
                continue
            path = os.path.join(root, f[1])
            with open(path, "rb") as fh:
                toks = fh.readline().split()[2:]
            signed = toks[0].startswith(b"-")
            if toks[0] in (b"+", b"-"):
                toks = toks[1:]
            prec = abs(int(toks[0]))
            rc, _ = capped([dump, path, raw])
            rc2, _ = capped([FFMPEG, "-v", "error", "-y", "-i", path, "-f", "rawvideo", "-pix_fmt", "gray16le", raw16])
            if rc or rc2:
                key = ("decoder failed", prec, signed, -1)
            else:
                with open(raw, "rb") as fh:
                    w, h = map(int, fh.readline().split()[:2])
                    mine = np.frombuffer(fh.read(), np.uint8).reshape(h, w, 4)[:, :, 0].astype(np.int64)
                ff = np.fromfile(raw16, "<u2").reshape(h, w).astype(np.int64)
                v = (ff // 257) >> (8 - prec) if prec <= 8 else ff >> (16 - prec)
                mx = (1 << prec) - 1
                key = (f[0], prec, signed, int(np.abs((v * 255 + mx // 2) // mx - mine).max()))
            res[key] = res.get(key, 0) + 1
    for k in sorted(res):
        print("%-22s %2d bits %s: max diff after exact reduction %d  (%d files)" % (k[0], k[1], "signed" if k[2] else "unsigned", k[3], res[k]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
