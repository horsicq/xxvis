# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Run validation children with supported platform memory/output/time caps."""
import subprocess
import sys
from pathlib import Path

CAP = Path(__file__).with_name('capped_run.py')
PYTHON = sys.executable


def capped(command, log, timeout=60, read_limit=1024 * 1024):
    log = Path(log).resolve()
    log.parent.mkdir(parents=True, exist_ok=True)
    args = [PYTHON, '-I', str(CAP), '--mem-mb', '2048', '--timeout', str(timeout),
            '--out', str(log), '--max-out-mb', '32', '--'] + list(map(str, command))
    result = subprocess.run(args, timeout=timeout + 10)
    if log.exists():
        with log.open('rb') as stream:
            output = stream.read(read_limit)
    else:
        output = b'capped runner failed before creating its output log\n'
        if result.returncode == 0:
            return subprocess.CompletedProcess(command, 127, output, b'')
    # Keep the familiar CompletedProcess API; stderr is merged in the capped log.
    return subprocess.CompletedProcess(command, result.returncode, output, b'')


def pillow(path, raw):
    return capped([PYTHON, '-I', str(Path(__file__).with_name('layered_pillow.py')),
                   path, raw], str(raw) + '.pillow.log')


def resource_limited(result):
    return result.returncode in (124, 125, 126) or any(marker in result.stdout for marker in
        (b'MemoryError', b'0xC0000017', b'Failed to commit shadow memory', b'ERROR: Failed to mmap'))
