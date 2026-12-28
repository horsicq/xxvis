# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""POSIX subprocess limits. RSS is sampled, not an instantaneous hard limit.

The monitor fails closed if RSS cannot be measured. A Linux address-space
limit complements RSS; macOS relies on RSS because its large dyld mappings
make an equivalent address-space limit unsuitable. Only the log is output
limited: decoder result files retain their normal size limits.
"""
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import time


def group_rss(ps, group):
    result = subprocess.run([ps, '-axo', 'pgid=,rss='], capture_output=True,
                            text=True, timeout=2, check=True)
    rows = [line.split() for line in result.stdout.splitlines() if line.strip()]
    if not rows or any(len(row) != 2 for row in rows):
        raise ValueError('unsupported ps RSS output')
    return sum(int(rss) * 1024 for pgid, rss in rows if int(pgid) == group)


def limits_available():
    if os.name != 'posix' or not hasattr(os, 'killpg'):
        return False, 'POSIX process groups are unavailable'
    ps = shutil.which('ps')
    if not ps:
        return False, 'ps is required to enforce the resident-memory limit'
    try:
        if group_rss(ps, os.getpgrp()) <= 0:
            return False, 'ps cannot report resident memory for this process group'
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, 'resident-memory monitoring unavailable: ' + str(exc)
    return True, 'POSIX process-group RSS, time and output limits'


def linux_address_limit(memory):
    if not sys.platform.startswith('linux'):
        return None
    import resource
    if not hasattr(resource, 'RLIMIT_AS'):
        return None
    hard = resource.getrlimit(resource.RLIMIT_AS)[1]
    limit = memory if hard == resource.RLIM_INFINITY else min(memory, hard)

    def apply():
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    return apply


def kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        # Some hosts reject signalling an already reaped/empty group with EPERM.
        # Do not suppress a denial while a live child/group still needs cleanup.
        if process.poll() is None or group_rss(shutil.which('ps'), process.pid):
            raise


def run(command, output, memory, timeout, max_output):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    supported, reason = limits_available()
    with output.open('wb') as log:
        if not supported:
            message = 'SKIP: capped process limits unavailable: ' + reason + '\n'
            log.write(message.encode())
            print(message, end='', file=sys.stderr)
            return 77
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, start_new_session=True,
                                       preexec_fn=linux_address_limit(memory))
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            message = 'capped_run: start failed: ' + str(exc) + '\n'
            log.write(message.encode())
            print(message, end='', file=sys.stderr)
            return 127
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)
        started = time.monotonic()
        ps = shutil.which('ps')
        size = 0
        code = None
        message = ''
        next_sample = started
        try:
            while code is None:
                for key, unused in selector.select(0.05):
                    block = os.read(key.fd, 65536)
                    if not block:
                        selector.unregister(key.fileobj)
                        continue
                    remaining = max_output - size
                    log.write(block[:remaining])
                    size += min(len(block), remaining)
                    if len(block) > remaining:
                        code, message = 125, 'output limit exceeded'
                        break
                if code is not None:
                    break
                if time.monotonic() - started > timeout:
                    code, message = 124, 'time limit exceeded'
                    break
                now = time.monotonic()
                if now >= next_sample:
                    try:
                        if group_rss(ps, process.pid) > memory:
                            code, message = 126, 'resident memory limit exceeded'
                            break
                    except (OSError, ValueError, subprocess.SubprocessError) as exc:
                        code, message = 127, 'resident-memory monitor failed: ' + str(exc)
                        break
                    next_sample = time.monotonic() + 0.05
                code = process.poll()
            # Finish any bytes already buffered when the main child exits.
            kill_group(process)
            process.wait(timeout=5)
            while selector.get_map() and not message:
                events = selector.select(0.1)
                if not events:
                    break
                for key, unused in events:
                    block = os.read(key.fd, 65536)
                    if not block:
                        selector.unregister(key.fileobj)
                        continue
                    remaining = max_output - size
                    log.write(block[:remaining])
                    size += min(len(block), remaining)
                    if len(block) > remaining:
                        code, message = 125, 'output limit exceeded'
                        break
        finally:
            kill_group(process)
            process.wait(timeout=5)
            selector.close()
            process.stdout.close()
        if message:
            diagnostic = ('\ncapped_run: ' + message + '\n').encode()
            log.write(diagnostic[:max_output - size])
            print('capped_run: ' + message, file=sys.stderr)
        return 128 - code if code < 0 else code
