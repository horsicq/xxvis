# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Bounded defensive smoke checks on generated fixtures, without minimizing failures.

python -I oracle_audit_damage.py DUMP WORK FIXTURE_DIR [FIXTURE_DIR ...]
Each small fixture gets eight truncations and six fixed-seed mutations in one
process with a five-second total deadline. JSONL records include resource events.
"""
import collections
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import time

CAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capped_run.py")
EXT = {
    'bmp': 'bmp', 'pnm': 'pnm ppm pgm pbm pam', 'farbfeld': 'ff', 'png': 'png apng',
    'gif': 'gif', 'qoi': 'qoi', 'tga': 'tga', 'pcx': 'pcx', 'ico': 'ico cur',
    'sgi': 'sgi rgb rgba bw', 'sunras': 'ras sun', 'xbm': 'xbm', 'xpm': 'xpm',
    'wbmp': 'wbmp', 'hdr': 'hdr rgbe', 'dds': 'dds', 'tiff': 'tif tiff', 'jpeg': 'jpg jpeg',
}
EXT = {'.' + ext: codec for codec, exts in EXT.items() for ext in exts.split()}


def main():
    dump = Path(sys.argv[1]).resolve()
    work = Path(sys.argv[2]).resolve()
    work.mkdir(parents=True, exist_ok=True)
    rng = random.Random(20261218)
    stats = collections.defaultdict(collections.Counter)
    # ASan must return allocation failure under the mandatory job memory limit.
    env = dict(os.environ, ASAN_OPTIONS='allocator_may_return_null=1:quarantine_size_mb=16:thread_local_quarantine_size_kb=64')
    with (work / 'results.jsonl').open('w', encoding='utf-8', buffering=1) as records:
        for directory in sys.argv[3:]:
            for source in sorted(Path(directory).iterdir()):
                codec = EXT.get(source.suffix.lower())
                if not source.is_file() or not codec or source.name == '_ff_in.rgba':
                    continue
                if not (0 < source.stat().st_size <= 2 * 1024 * 1024):
                    stats[codec]['seed_size_skipped'] += 1
                    continue
                data = source.read_bytes()
                cases = []
                for cut in (0, 1, 4, 8, 16, len(data) // 4, len(data) // 2, len(data) - 1):
                    path = work / f'trunc_{len(cases)}.dat'
                    path.write_bytes(data[:min(cut, len(data))])
                    cases.append(path)
                for index in range(6):
                    mutated = bytearray(data)
                    for _ in range(1 if index < 3 else 4):
                        position = rng.randrange(len(mutated))
                        mutated[position] ^= rng.randrange(1, 256)
                    path = work / f'flip_{index}.dat'
                    path.write_bytes(mutated)
                    cases.append(path)
                log = work / 'child.log'
                started = time.monotonic()
                result = subprocess.run([sys.executable, '-I', CAP, '--mem-mb', '2048',
                                         '--timeout', '5', '--out', str(log), '--max-out-mb', '32',
                                         '--', str(dump), '--damaged', *map(str, cases)],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, env=env)
                with log.open('rb') as f:
                    message = f.read(65536).decode(errors='replace')
                sanitizer_error = 'ERROR: AddressSanitizer' in message or 'SUMMARY: AddressSanitizer' in message
                status = 'pass' if result.returncode == 0 and not sanitizer_error else 'process_or_resource_failure'
                rec = {'codec': codec, 'fixture': str(source), 'cases': len(cases),
                       'exit': result.returncode, 'seconds': round(time.monotonic() - started, 3),
                       'status': status, 'sanitizer_error': sanitizer_error,
                       'allocation_warning': 'failed to allocate' in message}
                if status != 'pass':
                    rec['detail'] = message[:1024]
                records.write(json.dumps(rec) + '\n')
                stats[codec]['fixtures'] += 1
                stats[codec]['cases'] += len(cases)
                stats[codec][status] += 1
                stats[codec]['allocation_warning'] += rec['allocation_warning']
                for path in cases:
                    path.unlink()
                if sum(c['fixtures'] for c in stats.values()) % 25 == 0:
                    print('progress', sum(c['fixtures'] for c in stats.values()), flush=True)
    for codec, counts in sorted(stats.items()):
        print(codec, json.dumps(dict(counts), sort_keys=True), flush=True)
    return 1 if any(c['process_or_resource_failure'] for c in stats.values()) else 0


if __name__ == '__main__':
    sys.exit(main())
