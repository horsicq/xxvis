# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Run a test child with platform-specific memory, time and output limits.

Windows retains the Job Object runner. POSIX uses a new process group,
sampled group RSS, bounded output and a wall-clock timeout; Linux also sets
RLIMIT_AS before exec. Unsupported configurations return 77 without running
the child. --check reports whether a supported limiter is available.
"""
import argparse
import os
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def limits_available():
    if os.name == 'nt':
        return True, 'Windows Job Object'
    if os.name == 'posix':
        from capped_run_posix import limits_available as check
        return check()
    return False, 'no supported process limiter for ' + os.name


def main():
    if sys.argv[1:] == ['--check']:
        supported, reason = limits_available()
        print(('Supported: ' if supported else 'SKIP: ') + reason)
        return 0 if supported else 77
    if os.name == 'nt':
        # Keep the existing Windows CLI, Job Object and exit-code handling.
        runpy.run_path(str(HERE / 'capped_run_windows.py'), run_name='__main__')
        return 0
    from capped_run_posix import run
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mem-mb', type=int, default=4096)
    parser.add_argument('--timeout', type=float, default=120)
    parser.add_argument('--out', default=os.devnull)
    parser.add_argument('--max-out-mb', type=int, default=64)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command or args.mem_mb <= 0 or args.timeout <= 0 or args.max_out_mb <= 0:
        parser.error('a command and positive resource limits are required')
    return run(command, Path(args.out), args.mem_mb << 20, args.timeout, args.max_out_mb << 20)


if __name__ == '__main__':
    raise SystemExit(main())
