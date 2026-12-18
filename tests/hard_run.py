# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Runs a child process through the shared capped_run.py (memory cap, time
limit, output cap); nothing of the child's output is held in memory beyond the
first 64 KB of its log file."""
import os
import subprocess
import sys
import tempfile

CAPPED = os.environ.get("XX_CAPPED_RUN", os.path.join(os.path.dirname(os.path.abspath(__file__)), "capped_run.py"))
_LOG = os.path.join(tempfile.gettempdir(), "xx_hard_run_%d.log" % os.getpid())


def capped(cmd, timeout=60, mem_mb=2048, out_mb=32, log=None):
    """Returns (exit code, first 64 KB of stdout+stderr as text).  124 timeout, 125 output cap, 126 memory cap."""
    log = log or _LOG
    rc = subprocess.call([sys.executable, "-I", CAPPED, "--mem-mb", str(mem_mb), "--timeout", str(timeout), "--out", log, "--max-out-mb", str(out_mb), "--"] + list(cmd),
                         stdin=subprocess.DEVNULL)
    try:
        with open(log, "rb") as f:
            text = f.read(65536).decode("utf-8", errors="replace")
    except OSError:
        text = ""
    return rc, text
