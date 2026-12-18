# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Resource-bounded process execution for the raw-lane oracle suites.

Output is streamed by capped_run to disk. Only its first MiB is read back.
The generated-fixture references are all smaller than this limit; real-world
references write pixel data to a separate file and validate its size first.
"""
from pathlib import Path
import itertools
import os
import subprocess
import sys

_counter = itertools.count()
import tempfile
_logs = Path(os.environ.get('XXVIS_CAPPED_LOGS', tempfile.gettempdir())) / 'xxvis_capped_calls' / str(os.getpid())
_logs.mkdir(parents=True, exist_ok=True)
_cap = Path(__file__).with_name('capped_run.py')


def run(args, timeout=5, capture_output=False, text=False, **kwargs):
    if kwargs:
        raise TypeError('unsupported process options: ' + repr(kwargs))
    command = [str(x) for x in args]
    log = _logs / ('%05d.log' % next(_counter))
    result = subprocess.run([sys.executable, '-I', str(_cap), '--mem-mb', '2048',
                             '--timeout', str(min(timeout, 60)), '--out', str(log),
                             '--max-out-mb', '32', '--', *command],
                            stdin=subprocess.DEVNULL)
    with log.open('rb') as stream:
        data = stream.read((1 << 20) + 1)
    if len(data) > (1 << 20):
        raise RuntimeError('output exceeds bounded reader: ' + str(log))
    if result.returncode in (124, 125, 126, 127):
        raise RuntimeError('resource/start failure rc=%s log=%s: %r' %
                           (result.returncode, log, data[:2048]))
    if b'AddressSanitizer' in data or b'MemoryError' in data or b'0xC0000017' in data:
        raise RuntimeError('sanitizer/memory finding log=%s: %r' % (log, data[:4096]))
    stdout, stderr = data, b'' if result.returncode == 0 else data
    if text:
        stdout, stderr = stdout.decode(errors='replace'), stderr.decode(errors='replace')
    return subprocess.CompletedProcess(command, result.returncode, stdout, stderr)
