# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Recheck selected corpus results after a codec or reference correction.

python -I oracle_audit_recheck.py DUMP WORK RESULTS [--codecs bmp,png] [--nonmatches]
Merge by source path, keeping the latest record. Children retain all resource caps.
"""
import argparse
import collections
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oracle_audit_samples as oracle


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('dump')
    ap.add_argument('work')
    ap.add_argument('results')
    ap.add_argument('--codecs', default='')
    ap.add_argument('--nonmatches', action='store_true')
    args = ap.parse_args()
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    codecs = set(args.codecs.split(',')) if args.codecs else set()
    stats = collections.defaultdict(collections.Counter)
    with Path(args.results).open(encoding='utf-8') as records, (work / 'results.jsonl').open('w', encoding='utf-8', buffering=1) as output:
        for line in records:
            old = json.loads(line)
            if old['codec'] not in codecs and not (args.nonmatches and old['status'] != 'match'):
                continue
            source = oracle.ROOT / old['path']
            try:
                rec = oracle.inspect(Path(args.dump).resolve(), source, work, old['codec'])
            except Exception as e:
                rec = {'codec': old['codec'], 'path': old['path'], 'status': 'harness_error', 'detail': str(e)[:1024]}
            output.write(json.dumps(rec) + '\n')
            stats[rec['codec']][rec['status']] += 1
            total = sum(sum(c.values()) for c in stats.values())
            if total % 25 == 0:
                print('progress', total, rec['codec'], flush=True)
    for codec, counts in sorted(stats.items()):
        print(codec, json.dumps(dict(counts), sort_keys=True), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
