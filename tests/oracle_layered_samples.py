# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Stream the available public PSD/GBR/IFF samples through capped decoders.
Usage: python -I oracle_layered_samples.py <dump.exe> <lane work directory>
All comparisons are exact RGBA8, frame zero. No network or sample writes.
"""
import collections
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from layered_capped import capped, pillow, resource_limited

FFMPEG = r'C:\ProgramData\chocolatey\bin\ffmpeg.exe'
SAMPLES = Path(r'F:\xxfclib_samples')


def candidates():
    roots = [SAMPLES / 'pillow_tests_images', SAMPLES / 'ffmpeg_image_samples',
             SAMPLES / 'ffmpeg_image_samples/iff-deep-tvdc',
             SAMPLES / 'ffmpeg_image_samples/iff-rgbx', SAMPLES / 'amiga/aminet']
    suffixes = {'.psd', '.psb', '.gbr', '.pat', '.abr', '.psp', '.pspimage',
                '.xcf', '.gih', '.iff', '.lbm', '.ilbm', '.info', '.ase',
                '.aseprite', '.deep', '.rgb8', '.rgbn'}
    for root in roots:
        if root.is_dir():
            for path in sorted(root.iterdir()):
                if path.is_file() and path.suffix.lower() in suffixes:
                    yield path


def format_name(path):
    with path.open('rb') as stream:
        head = stream.read(32)
    if head[:4] == b'8BPS': return 'photoshop_psd'
    if head[:4] == b'FORM': return 'iff_ilbm'
    if path.suffix.lower() == '.gbr': return 'gimp_gbr'
    return path.suffix.lower().lstrip('.')


def dimensions(stream, pam=False):
    if not pam:
        line = stream.readline(128)
        if not line.endswith(b'\n'): raise ValueError('invalid raw header')
        return tuple(map(int, line.split()))
    if stream.readline(32).strip() != b'P7': raise ValueError('not PAM')
    fields = {}
    for unused in range(32):
        line = stream.readline(256).strip()
        if line == b'ENDHDR':
            if fields.get(b'DEPTH') != b'4' or fields.get(b'MAXVAL') != b'255':
                raise ValueError('not RGBA8 PAM')
            return int(fields[b'WIDTH']), int(fields[b'HEIGHT'])
        if line and not line.startswith(b'#'):
            key, value = line.split(maxsplit=1)
            fields[key] = value
    raise ValueError('PAM header limit')


def compare(actual, reference, pam=False):
    with actual.open('rb') as a, reference.open('rb') as b:
        sa, sb = dimensions(a), dimensions(b, pam)
        if sa != sb: return 'dimensions %s versus %s' % (sa, sb)
        remain = sa[0] * sa[1] * 4
        at = 0
        while remain:
            amount = min(remain, 65536)
            av, bv = a.read(amount), b.read(amount)
            if len(av) != amount or len(bv) != amount: return 'short pixel payload'
            if av != bv:
                i = next(i for i, pair in enumerate(zip(av, bv)) if pair[0] != pair[1])
                return 'byte %d: codec %d reference %d' % (at + i, av[i], bv[i])
            remain -= amount
            at += amount
        if a.read(1) or b.read(1): return 'extra pixel payload'
    return ''


def main():
    dump = Path(sys.argv[1]).resolve()
    work = Path(sys.argv[2]).resolve()
    work.mkdir(parents=True, exist_ok=True)
    rows = []
    for number, path in enumerate(candidates()):
        if number >= 10000: raise ValueError('sample count limit')
        name = '%03d_%s' % (number, path.stem)
        raw = work / (name + '.raw')
        row = {'file': str(path), 'format': format_name(path), 'references': []}
        result = capped([dump, path, raw], str(raw) + '.log')
        row['exit'] = result.returncode
        row['resource_limit'] = resource_limited(result)
        row['decode'] = result.returncode == 0
        row['detail'] = result.stdout.decode(errors='replace')[:1000].strip()
        if row['format'] in ('photoshop_psd', 'gimp_gbr'):
            ref = work / (name + '.pillow.raw')
            result = pillow(path, ref)
            detail = compare(raw, ref) if not result.returncode and row['decode'] else ''
            row['references'].append({'reader': 'Pillow', 'exit': result.returncode,
                'resource_limit': resource_limited(result),
                'match': row['decode'] and not result.returncode and not detail,
                'detail': detail or result.stdout.decode(errors='replace')[-1000:]})
        if row['format'] in ('photoshop_psd', 'iff_ilbm'):
            ref = work / (name + '.pam')
            result = capped([FFMPEG, '-nostdin', '-y', '-v', 'error', '-threads', '1',
                '-i', path, '-frames:v', '1', '-threads', '1', '-f', 'image2',
                '-c:v', 'pam', '-pix_fmt', 'rgba', '-update', '1', ref], str(ref) + '.log')
            detail = compare(raw, ref, True) if not result.returncode and row['decode'] else ''
            row['references'].append({'reader': 'ffmpeg', 'exit': result.returncode,
                'resource_limit': resource_limited(result),
                'match': row['decode'] and not result.returncode and not detail,
                'detail': detail or result.stdout.decode(errors='replace')[-1000:]})
        rows.append(row)
        print('%s %s %s %s' % ('DECODE' if row['decode'] else 'REJECT', row['format'],
              path.name, ', '.join('%s:%s' % (r['reader'], 'match' if r['match'] else
                  ('mismatch' if not r['exit'] and row['decode'] else 'unavailable')) for r in row['references'])), flush=True)
    summary = {}
    for row in rows:
        s = summary.setdefault(row['format'], collections.Counter())
        s['files'] += 1
        s['decoded'] += row['decode']
        s['rejected'] += not row['decode']
        s['resource_limits'] += row['resource_limit']
        s['match_any'] += any(r['match'] for r in row['references'])
        for r in row['references']:
            s[r['reader'] + '_resource_limits'] += r['resource_limit']
            s[r['reader'] + '_decoded'] += r['exit'] == 0
            s[r['reader'] + '_match'] += r['match']
            s[r['reader'] + '_mismatch'] += r['exit'] == 0 and row['decode'] and not r['match']
    result = {'summary': summary, 'files': rows}
    (work / 'results.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    print(json.dumps(summary, sort_keys=True), flush=True)
    return int(any(row['exit'] not in (0, 2) or any(
        r['resource_limit'] or (row['decode'] and not r['exit'] and not r['match'])
        for r in row['references']) for row in rows))


if __name__ == '__main__':
    raise SystemExit(main())
