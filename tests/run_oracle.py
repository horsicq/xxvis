# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Skip an oracle explicitly when this host cannot limit decoder processes."""
from pathlib import Path
import runpy
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capped_run import limits_available

if __name__ == '__main__':
    supported, reason = limits_available()
    if not supported:
        print('SKIP: oracle process limits unavailable: ' + reason)
        raise SystemExit(77)
    sys.argv = sys.argv[1:]
    runpy.run_path(sys.argv[0], run_name='__main__')
