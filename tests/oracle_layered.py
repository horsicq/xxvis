# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Layered lane oracle: spec-authored pixels, external reader cross-checks, damage.
Usage: python -I oracle_layered.py <xxvis_dump.exe> <work> [name filter]
All fixtures use tolerance zero; references never come from xxfclib.
Exit 77 when the optional Pillow package is not installed.
"""
import collections
import importlib
import json
import os
import random
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from PIL import Image
except ModuleNotFoundError as exc:
    if exc.name != 'PIL':
        raise
    print('Pillow not installed: skipping')
    raise SystemExit(77)
from layered_capped import capped, pillow, resource_limited

FFMPEG = r'C:\ProgramData\chocolatey\bin\ffmpeg.exe'
MODULES = ['photoshop', 'gimp', 'editor', 'amiga']


def run(dump, path, raw, frame='0'):
    return capped([dump, str(path), str(raw), str(frame)], str(raw) + '.dump.log')


def raw_read(path):
    with open(path, 'rb') as f:
        wh = tuple(map(int, f.readline().split()))
        data = f.read()
    return wh, data


def error_pixels(actual, expected):
    if len(actual) != len(expected):
        return 'length %d expected %d' % (len(actual), len(expected))
    for i, (a, b) in enumerate(zip(actual, expected)):
        if a != b:
            return 'byte %d got %d expected %d' % (i, a, b)
    return ''


def external(path, label, expected, w, h):
    """Return independent reader results without mistaking missing support for a pass."""
    results = []
    source = path.read_bytes()
    is_psd = path.suffix in ('.psd', '.psb')
    is_gbr = path.suffix == '.gbr'
    is_iff = path.suffix in ('.iff', '.ilbm', '.lbm')
    def compare(reader, data, size_ok=True):
        err = '' if size_ok else 'size mismatch'
        err = err or error_pixels(data, expected[0])
        status = 'mismatch' if err else 'pass'
        if err and is_psd and len(source) >= 26 and len(data) == len(expected[0]):
            mode = int.from_bytes(source[24:26], 'big')
            depth = int.from_bytes(source[22:24], 'big')
            if reader == 'Pillow' and mode == 0 and all(
                    data[i] == (expected[0][i] if i % 4 == 3 else 255 - expected[0][i])
                    for i in range(len(data))):
                status, err = 'known_limitation', 'Pillow PSD Bitmap reverses polarity; ffmpeg validates raw/no-op-free RLE'
            elif mode == 2 and all(data[i] == expected[0][i] for i in range(len(data)) if i % 4 != 3):
                status, err = 'known_limitation', reader + ' ignores PSD indexed transparency resource 1047'
            elif reader == 'ffmpeg' and mode == 4 and depth == 8 and all(abs(a-b) <= 1 for a,b in zip(data,expected[0])):
                status, err = 'conversion_rounding', 'ffmpeg floors CMYK8 multiplication; expected pixels use Pillow nearest rounding (max 1)'
        return {'reader': reader, 'result': status, 'detail': err}

    if is_psd or is_gbr or 'pillow' in label.lower():
        try:
            ref_path = path.with_suffix('.pillow.raw')
            result = pillow(path, ref_path)
            if result.returncode:
                if resource_limited(result):
                    results.append({'reader': 'Pillow', 'result': 'resource_limit',
                                    'detail': result.stdout.decode(errors='replace')[-600:]})
                    return results
                raise ValueError('exit %d: %s' % (result.returncode, result.stdout.decode(errors='replace')[-600:]))
            size, data = raw_read(ref_path)
            results.append(compare('Pillow', data, size == (w, h)))
        except Exception as exc:
            results.append({'reader': 'Pillow', 'result': 'unsupported', 'detail': str(exc)})
    if is_psd or is_iff or 'ffmpeg' in label.lower():
        try:
            high16 = is_psd and len(source) >= 26 and source[22:24] == b'\x00\x10'
            ffraw = path.with_suffix('.ffmpeg.raw')
            p = capped([FFMPEG, '-nostdin', '-y', '-v', 'error', '-threads', '1', '-i', str(path),
                        '-frames:v', '1', '-threads', '1', '-f', 'rawvideo', '-pix_fmt',
                        'rgba64be' if high16 else 'rgba', str(ffraw)], str(ffraw) + '.log')
            if p.returncode:
                results.append({'reader': 'ffmpeg', 'result': 'resource_limit' if resource_limited(p) else 'unsupported',
                                'detail': 'exit %d: %s' % (p.returncode, p.stdout.decode(errors='replace')[-600:])})
            else:
                with ffraw.open('rb') as stream:
                    data = stream.read(w * h * (8 if high16 else 4) + 1)
                results.append(compare('ffmpeg', data[::2] if high16 else data))
        except (OSError, subprocess.TimeoutExpired) as exc:
            results.append({'reader': 'ffmpeg', 'result': 'unavailable', 'detail': str(exc)})
    return results


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    dump = os.path.abspath(sys.argv[1])
    if not Path(dump).is_file():
        print('Missing decoder executable: ' + dump)
        return 1
    work = Path(sys.argv[2]).resolve()
    work.mkdir(parents=True, exist_ok=True)
    flt = sys.argv[3] if len(sys.argv) > 3 else ''
    records = []
    damage_exe = str(Path(dump).with_name('xxvis_damage.exe' if os.name == 'nt' else 'xxvis_damage'))
    rng = random.Random(127401)
    for module_name in MODULES:
        module = importlib.import_module('oracle_layered_' + module_name)
        for fixture in module.fixtures():
            name, ext, payload, w, h, expected, label = fixture
            if flt and flt not in name:
                continue
            path = work / (name + '.' + ext)
            path.write_bytes(payload)
            raw = work / (name + '.raw')
            record = {'name': name, 'module': module_name, 'extension': ext,
                      'frames': len(expected), 'oracle': label, 'errors': [],
                      'damage_runs': 0, 'damage_errors': []}
            try:
                for frame, pixels in enumerate(expected):
                    result = run(dump, path, raw, frame)
                    if result.returncode:
                        record['errors'].append('frame %d decode: %s %s' % (frame, result.returncode,
                                                 result.stdout.decode(errors='replace').strip()))
                        break
                    fields = result.stdout.split()
                    if int(fields[3]) != len(expected):
                        record['errors'].append('frame count %s expected %d' % (fields[3], len(expected)))
                    if ext in ('psd', 'psb') and int(fields[10]) != len(expected):
                        record['errors'].append('source frame count differs')
                    if name.startswith('psd_layer_opacity') and fields[11] != b'1':
                        record['errors'].append('layer transparency missing in metadata')
                    size, data = raw_read(raw)
                    if size != (w, h):
                        record['errors'].append('frame %d dimensions %s expected %s' % (frame, size, (w, h)))
                    err = error_pixels(data, pixels)
                    if err:
                        record['errors'].append('frame %d %s' % (frame, err))
                result = run(dump, path, raw, 'first')
                if result.returncode:
                    record['errors'].append('first_frame_only decode failed')
                elif int(result.stdout.split()[3]) != 1 or error_pixels(raw_read(raw)[1], expected[0]):
                    record['errors'].append('first_frame_only differs')
                elif ext in ('psd', 'psb') and int(result.stdout.split()[10]) != len(expected):
                    record['errors'].append('first_frame_only source frame count differs')
            except (subprocess.TimeoutExpired, ValueError, IndexError, OSError) as exc:
                record['errors'].append(str(exc))
            record['external'] = external(path, label, expected, w, h)
            for reference in record['external']:
                if reference['result'] in ('mismatch', 'resource_limit'):
                    record['errors'].append(reference['reader'] + ': ' + reference['detail'])
            cuts = sorted({0, 1, min(8, len(payload)), len(payload) // 4,
                           len(payload) // 2, max(0, len(payload) - 1)})
            damaged = [payload[:cut] for cut in cuts]
            for unused in range(6):
                altered = bytearray(payload)
                for unused2 in range(1 + rng.randrange(3)):
                    at = rng.randrange(len(altered))
                    altered[at] ^= 1 << rng.randrange(8)
                damaged.append(bytes(altered))
            paths = []
            for number, data in enumerate(damaged):
                damage_path = work / ('damaged_' + name + '_' + str(number) + '.' + ext)
                damage_path.write_bytes(data)
                paths.append(str(damage_path))
            manifest = work / ('damaged_' + name + '.txt')
            manifest.write_text('\n'.join(paths) + '\n', encoding='utf8')
            try:
                result = capped([damage_exe, str(manifest)], str(manifest) + '.log', timeout=5)
                statuses = result.stdout.splitlines()
                if result.returncode or len(statuses) != len(damaged):
                    record['damage_errors'].append('batch exit %s completed %d/%d: %s' %
                        (result.returncode, len(statuses), len(damaged), result.stdout.decode(errors='replace')[-1000:]))
                elif any(not line.isdigit() or int(line) >= 10 for line in statuses):
                    record['damage_errors'].append('invalid status in batch: ' + repr(statuses))
            except subprocess.TimeoutExpired:
                record['damage_errors'].append('batch of %d files timeout >5 seconds' % len(damaged))
            record['damage_runs'] = len(damaged)
            status = 'FAIL' if record['errors'] or record['damage_errors'] else 'PASS'
            refs = ', '.join(x['reader'] + ':' + x['result'] for x in record['external']) or 'spec'
            print('%s %-32s frames=%d damage=%d %s' % (status, name, len(expected), record['damage_runs'], refs), flush=True)
            for err in record['errors'] + record['damage_errors']:
                print('  ' + err, flush=True)
            records.append(record)
        if not flt and hasattr(module, 'rejection_fixtures'):
            for name, ext, payload in module.rejection_fixtures():
                path = work / (name + '.' + ext)
                path.write_bytes(payload)
                try:
                    result = run(dump, path, work / 'rejected.raw')
                    okay = result.returncode == 2 and b'unsupported' in result.stdout.lower()
                    rejection_error = 'rejection status: ' + repr(result.stdout)
                except subprocess.TimeoutExpired:
                    okay = False
                    rejection_error = 'unsupported-feature check timeout >20 seconds'
                record = {'name': name, 'module': module_name, 'extension': ext,
                          'frames': 0, 'oracle': 'explicit unsupported status',
                          'errors': [] if okay else [rejection_error],
                          'external': [], 'damage_runs': 0, 'damage_errors': []}
                records.append(record)
                print(('PASS ' if okay else 'FAIL ') + name + ' rejected', flush=True)
    summary = collections.Counter()
    for record in records:
        summary['fixtures'] += 1
        summary['frames'] += record['frames']
        summary['failed'] += bool(record['errors'] or record['damage_errors'])
        summary['damage_runs'] += record['damage_runs']
        summary['damage_errors'] += len(record['damage_errors'])
        for ref in record['external']:
            summary[ref['reader'] + '_' + ref['result']] += 1
    output = {'summary': dict(summary), 'fixtures': records}
    (work / 'results.json').write_text(json.dumps(output, indent=2), encoding='utf8')
    print(json.dumps(dict(summary), sort_keys=True), flush=True)
    return int(bool(summary['failed']))


if __name__ == '__main__':
    raise SystemExit(main())
