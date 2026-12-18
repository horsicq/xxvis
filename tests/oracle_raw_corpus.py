# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Stream the available raw-lane public samples through bounded processes.

Usage: python -I oracle_raw_corpus.py DUMP WORK [--asan ASAN_DUMP]
Archives are read one member at a time into WORK, never extracted by pathname.
Pixel references use FFmpeg native-depth output and Pillow PFM floats.
"""
from pathlib import Path
import json
import math
import os
import shutil
import struct
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from raw_capped import run

FFMPEG = 'C:/ProgramData/chocolatey/bin/ffmpeg.exe'
EXT = {'.pfm': 'netpbm_pfm', '.xwd': 'xwd', '.pix': 'alias_pix', '.dpx': 'dpx',
       '.cin': 'cineon', '.viff': 'khoros_viff', '.xv': 'khoros_viff',
       '.rle': 'utah_rle', '.mtv': 'mtv_image', '.avs': 'avs_image',
       '.pic': 'softimage_pic', '.tim': 'sony_tim', '.tm2': 'sony_tim2',
       '.tim2': 'sony_tim2', '.evd': 'evd', '.mskn': 'mskn1'}


def sources(work):
    root = Path('F:/xxfclib_samples')
    sets = ['ffmpeg_image_samples', 'pillow_tests_images', 'pngsuite',
            'libwebp_test_data', 'openexr_images', 'openjpeg_data']
    for folder in sets:
        for parent, dirs, names in os.walk(root / folder):
            for name in names:
                path = Path(parent) / name
                if path.suffix.lower() not in EXT:
                    continue
                # The .PIC samples in this corpus are Pictor, a different format.
                if path.suffix.lower() == '.pic':
                    with path.open('rb') as stream:
                        if stream.read(4) != bytes.fromhex('5380f634'):
                            continue
                yield str(path.relative_to(root)), path
    archive = root / 'ffmpeg_image_samples/dpx_samples.zip'
    with zipfile.ZipFile(archive) as z:
        for member in z.infolist():
            if Path(member.filename).suffix.lower() != '.dpx':
                continue
            if member.file_size > (128 << 20):
                raise ValueError('archive member exceeds size budget')
            path = work / Path(member.filename).name
            with z.open(member) as src, path.open('wb') as dst:
                shutil.copyfileobj(src, dst, 65536)
            yield 'ffmpeg_image_samples/dpx_samples.zip/' + member.filename, path


def reference(source, codec, w, h, out):
    if codec == 'netpbm_pfm':
        # Isolate Pillow as well as native decoders under capped_run.
        result = run([sys.executable, '-I', __file__, '--pfm-reference', source, out], 60)
        if result.returncode:
            raise ValueError(result.stderr[:2048])
        return 'Pillow float samples, clamp/round to RGBA8'
    if codec != 'dpx':
        raise ValueError('no independent reader configured for corpus format')
    with source.open('rb') as stream:
        header = stream.read(2048)
    bits, descriptor = header[803], header[800]
    channels = 1 if descriptor == 6 else 3 if descriptor == 50 else 4
    planar = bits in (10, 12) and channels == 3
    fmt = ('gbrp%dle' % bits) if planar else ({1: 'gray16le', 3: 'rgb48le', 4: 'rgba64le'}[channels]
          if bits > 8 else {1: 'gray', 3: 'rgb24', 4: 'rgba'}[channels])
    native = out.with_suffix('.native')
    result = run([FFMPEG, '-v', 'error', '-nostdin', '-threads', '1', '-i', source,
                  '-frames:v', '1', '-threads', '1', '-pix_fmt', fmt,
                  '-f', 'rawvideo', '-y', native], 60)
    if result.returncode:
        raise ValueError(result.stderr[:2048])
    stride = 2 if bits > 8 else 1
    if native.stat().st_size != w * h * channels * stride:
        raise ValueError('native reference size differs')
    # One row and one output row at a time, including separate channel planes.
    with native.open('rb') as stream, out.open('wb') as dst:
        dst.write(('%d %d\n' % (w, h)).encode())
        for y in range(h):
            if planar:
                rows = []
                for c in range(3):
                    stream.seek(((c * h + y) * w) * 2)
                    rows.append(struct.unpack('<' + 'H' * w, stream.read(w * 2)))
                rgba = bytes(v for x in range(w) for v in
                             (rows[2][x] >> (bits - 8), rows[0][x] >> (bits - 8),
                              rows[1][x] >> (bits - 8), 255))
            else:
                row = stream.read(w * channels * stride)
                values = struct.unpack('<' + 'H' * (w * channels), row) if stride == 2 else row
                rgba = bytearray()
                for x in range(w):
                    p = list(values[x * channels:(x + 1) * channels])
                    if stride == 2:
                        p = [v >> 8 for v in p]
                    if channels == 1:
                        p *= 3
                    if channels < 4:
                        p.append(255)
                    rgba.extend(p)
            dst.write(rgba)
    return 'FFmpeg native-depth samples, stored high bits; tolerance 0'


def pfm_reference(source, out):
    from PIL import Image
    with Image.open(source) as im, open(out, 'wb') as dst:
        with open(source, 'rb') as stream:
            lines = [stream.readline() for _ in range(3)]
        scale = abs(float(lines[2]))
        assert math.isfinite(scale) and scale > 0
        assert im.width * im.height <= (1 << 26)
        dst.write(('%d %d\n' % im.size).encode())
        row = bytearray()
        for value in im.get_flattened_data():
            value /= scale
            v = 0 if math.isnan(value) or value <= 0 else 255 if value >= 1 else int(value * 255 + .5)
            row.extend((v, v, v, 255))
            if len(row) == im.width * 4:
                dst.write(row)
                row.clear()


def equal_files(a, b):
    if a.stat().st_size != b.stat().st_size:
        return False
    with a.open('rb') as x, b.open('rb') as y:
        while True:
            left, right = x.read(65536), y.read(65536)
            if left != right:
                return False
            if not left:
                return True


def main():
    dump, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    asan = Path(sys.argv[4]).resolve() if len(sys.argv) == 5 and sys.argv[3] == '--asan' else None
    work.mkdir(parents=True, exist_ok=True)
    results = {c: dict(files=0, decoded=0, matched=0, failures=0, resource_findings=0)
               for c in set(EXT.values()) | {'mskn2', 'mskn3'}}
    records = []
    for label, source in sources(work):
        codec = EXT[source.suffix.lower()]
        stats = results[codec]
        stats['files'] += 1
        record = dict(source=label, codec=codec)
        try:
            out, ref = work / 'actual.rgba', work / 'reference.rgba'
            r = run([dump, source, out], 60)
            record['decode_exit'] = r.returncode
            if r.returncode == 0:
                stats['decoded'] += 1
                words = r.stdout.split()
                w, h = int(words[1]), int(words[2])
                record['oracle'] = reference(source, codec, w, h, ref)
                record['matched'] = equal_files(out, ref)
                if record['matched']:
                    stats['matched'] += 1
                else:
                    raise ValueError('pixel mismatch')
            else:
                raise ValueError('codec rejection: ' + r.stderr.decode(errors='replace'))
            if asan:
                a = run([asan, source, work / 'asan.rgba'], 60)
                if a.returncode != 0 or not equal_files(out, work / 'asan.rgba'):
                    raise ValueError('ASan rejection or pixel difference: ' + repr(a.stderr[:2048]))
                record['asan'] = 'clean, same pixels'
        except Exception as error:
            record['error'] = str(error)
            stats['failures'] += 1
            if 'resource/' in str(error) or 'memory finding' in str(error):
                stats['resource_findings'] += 1
        records.append(record)
        print(json.dumps(record), flush=True)
    report = dict(by_codec=results, samples=records,
                  excluded='19 Pictor .PIC files are not Softimage PIC',
                  roots='six supplied image sets, including 16 members of dpx_samples.zip')
    (work / 'results.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(results, indent=2), flush=True)
    return int(any(s['failures'] for s in results.values()))


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--pfm-reference':
        pfm_reference(sys.argv[2], sys.argv[3])
    else:
        sys.exit(main())
