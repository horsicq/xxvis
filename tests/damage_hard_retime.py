# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Second look at the variants damage_hard.py reported: each kept file is decoded again (picture to NUL) with the
given dumper under a 60 s limit, and the time and the decoded size are printed.  Tells a real hang from a decode
that is only slow under the sanitizer (a damaged header that declares a huge canvas).

usage: python -I damage_hard_retime.py <xxvis_dump> <work dir> <damage.tsv>"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hard_run import capped


def main():
    dump, work, tsv = sys.argv[1:4]
    with open(tsv) as rows:
        for line in rows:
            f = line.rstrip("\n").split("\t")
            if line.startswith("#") or len(f) < 5:
                continue
            path = os.path.join(work, f[4])
            if not os.path.isfile(path):
                print("%s\t%s\tnot kept" % (f[1], f[4]))
                continue
            t = time.time()
            rc, text = capped([dump, path, "NUL"], timeout=60)
            dt = time.time() - t
            head = text.strip().split("\n")[0][:60] if text.strip() else ""
            pixels = ""
            parts = head.split()
            if rc == 0 and len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
                pixels = "%.1f M pixels" % (int(parts[1]) * int(parts[2]) / 1e6)
            print("%s\t%s\trc %d\t%.2f s\t%s\t%s" % (f[1], f[4], rc, dt, head, pixels))
    return 0


if __name__ == "__main__":
    sys.exit(main())
