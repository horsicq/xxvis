# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Stream the six supplied image corpora; isolate every decoder with capped_run.

Usage: python -I oracle_audit_samples.py DUMP WORK [--codec CODEC] [--retry]
Results are JSONL, one record per source file. Existing records are resumed.
Only frame zero is compared here; the generated oracle tests other frames.
"""
import argparse
import collections
import json
import io
import os
import re
from pathlib import Path
import subprocess
import struct
import sys

from PIL import Image, ImageChops

CAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capped_run.py")
FFMPEG = r'C:\ProgramData\chocolatey\bin\ffmpeg.exe'
ROOT = Path(r'F:\xxfclib_samples')
ROOTS = ('ffmpeg_image_samples', 'pillow_tests_images', 'pngsuite',
         'libwebp_test_data', 'openexr_images', 'openjpeg_data')
EXT = {
    'bmp': 'bmp dib', 'pnm': 'pnm ppm pgm pbm pam', 'farbfeld': 'ff farbfeld',
    'png': 'png apng', 'gif': 'gif', 'qoi': 'qoi', 'tga': 'tga icb vda vst',
    'pcx': 'pcx pcc', 'ico': 'ico cur', 'sgi': 'sgi rgb rgba bw int inta',
    'sunras': 'ras sun im1 im8 im24 im32', 'xbm': 'xbm', 'xpm': 'xpm',
    'wbmp': 'wbmp', 'hdr': 'hdr rgbe pic', 'dds': 'dds', 'tiff': 'tif tiff',
    'jpeg': 'jpg jpeg jpe jfif',
}
EXT = {'.' + ext: codec for codec, exts in EXT.items() for ext in exts.split()}
MAX_PIXELS = 16_777_216
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


def capped(cmd, log):
    result = subprocess.run([sys.executable, '-I', CAP, '--mem-mb', '2048',
                             '--timeout', '60', '--out', str(log),
                             '--max-out-mb', '32', '--', *map(str, cmd)],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    with open(log, 'rb') as f:
        msg = f.read(4096).decode(errors='replace')
    return result.returncode, msg


def pillow_worker(source, output, width=0, height=0):
    try:
        with Image.open(source) as im:
            if im.width * im.height > MAX_PIXELS:
                print('reference pixel budget exceeded')
                return 3
            im.seek(0)
            if im.format == 'PNG' and im.info.get('default_image') and getattr(im, 'n_frames', 1) > 1:
                im.seek(1)  # xxfclib's APNG frames exclude a separate fallback image.
            if im.format == 'ICO' and width and height:
                im = im.ico.getimage((width, height))
            if hasattr(im, 'tag_v2'):
                print(json.dumps({'lossy': im.tag_v2.get(259) in (6, 7)}))
            im.load()
            if im.format == 'PNG' and 'transparency' in im.info:
                with open(source, 'rb') as f:
                    png_header = f.read(26)
                if len(png_header) == 26 and png_header[25] == 0 and png_header[24] in (1, 2, 4):
                    maxval = (1 << png_header[24]) - 1
                    key = im.info['transparency']
                    if isinstance(key, int) and key <= maxval:
                        im.info['transparency'] = key * (255 // maxval)
            if im.mode.startswith('I;16') or im.mode == 'I':
                scaled = Image.frombytes('L', im.size, bytes(max(0, min(255, int(v) >> 8))
                                                            for v in im.get_flattened_data()))
                transparency = im.info.get('transparency')
                if transparency is not None:
                    scaled.putalpha(Image.frombytes('L', im.size, bytes(0 if v == transparency else 255
                                                                       for v in im.get_flattened_data())))
                im = scaled
            im = im.convert('RGBA')
            with open(output, 'wb') as f:
                f.write(f'{im.width} {im.height}\n'.encode())
                f.write(im.tobytes())
        return 0
    except Exception as e:
        print(type(e).__name__ + ': ' + str(e)[:1024])
        return 2


def read_rgba(path, pam=False):
    with open(path, 'rb') as f:
        if pam:
            head = {}
            for _ in range(32):
                line = f.readline(4096).strip()
                if line == b'ENDHDR':
                    break
                kv = line.split()
                if len(kv) == 2:
                    head[kv[0]] = kv[1]
            w, h = int(head[b'WIDTH']), int(head[b'HEIGHT'])
            if head.get(b'DEPTH') != b'4' or head.get(b'MAXVAL') not in (b'255', b'65535'):
                raise ValueError('unexpected PAM sample layout')
        else:
            w, h = map(int, f.readline(128).split())
        if not (0 < w * h <= MAX_PIXELS):
            raise ValueError('comparison pixel budget exceeded')
        high_byte = pam and head.get(b'MAXVAL') == b'65535'
        data = f.read(w * h * (8 if high_byte else 4) + 1)
        if high_byte:
            if len(data) != w * h * 8:
                raise ValueError('invalid 16-bit pixel byte count')
            data = data[::2]
        if len(data) != w * h * 4:
            raise ValueError('invalid pixel byte count')
    return Image.frombytes('RGBA', (w, h), data)


def difference(a, b, tol):
    if a.size != b.size:
        return {'size_mismatch': [a.size, b.size]}
    # RGB under zero alpha is unspecified; compare alpha itself exactly.
    invisible = ImageChops.lighter(a.getchannel('A'), b.getchannel('A')).point(
        lambda v: 255 if v == 0 else 0)
    diff = ImageChops.difference(a, b)
    diff.paste((0, 0, 0, 0), mask=invisible)
    bands = diff.split()
    max_rgb = ImageChops.lighter(ImageChops.lighter(bands[0], bands[1]), bands[2])
    mask = ImageChops.lighter(max_rgb.point(lambda v: 255 if v > tol else 0),
                              bands[3].point(lambda v: 255 if v else 0))
    return {'worst': max(v[1] for v in diff.getextrema()),
            'bad_pixels': mask.histogram()[255], 'tolerance': tol}


def reference_is_16bit(source):
    """Read bounded header metadata to avoid ffmpeg's RGBA8 downconversion dither."""
    with source.open('rb') as f:
        header = f.read(65536)
        if header[:2] == b'\x01\xda':
            return len(header) >= 4 and header[3] == 2
        if header[:2] in (b'P5', b'P6'):
            tokens = re.sub(rb'#[^\r\n]*', b'', header).split(None, 4)
            return len(tokens) >= 4 and tokens[3].isdigit() and int(tokens[3]) > 255
        if header[:2] == b'P7':
            match = re.search(rb'(?m)^MAXVAL\s+(\d+)', header)
            return match is not None and int(match[1]) > 255
        if header[:4] not in (b'II\x2a\x00', b'MM\x00\x2a'):
            return False
        endian = '<' if header[:2] == b'II' else '>'
        offset = struct.unpack_from(endian + 'I', header, 4)[0]
        f.seek(offset)
        raw_count = f.read(2)
        if len(raw_count) != 2:
            return False
        count = struct.unpack(endian + 'H', raw_count)[0]
        if count > 4096:
            return False
        entries = f.read(count * 12)
        for i in range(len(entries) // 12):
            tag, kind, n = struct.unpack_from(endian + 'HHI', entries, i * 12)
            if tag != 258 or kind != 3 or n == 0:
                continue
            sample = entries[i * 12 + 8:i * 12 + 10]
            if n > 2:
                f.seek(struct.unpack_from(endian + 'I', entries, i * 12 + 8)[0])
                sample = f.read(2)
            return len(sample) == 2 and struct.unpack(endian + 'H', sample)[0] == 16
    return False


def inspect(dump, source, work, codec):
    got_path, ref_path = work / 'got.raw', work / 'ref.raw'
    pam_path = work / 'ref.pam'
    reference_pixels = 'rgba64be' if reference_is_16bit(source) else 'rgba'
    for path in (got_path, ref_path, pam_path):
        path.unlink(missing_ok=True)
    flags = ['--compose', '0'] if codec in ('png', 'gif') else []
    rc, msg = capped([dump, *flags, source, got_path], work / 'dump.log')
    rec = {'codec': codec, 'path': str(source.relative_to(ROOT)), 'exit': rc,
           'decoded': rc == 0}
    if rc not in (0, 2):
        rec['status'] = 'resource_or_process_failure'
        rec['detail'] = msg[:1024]
        return rec
    if rc:
        rec['detail'] = msg[:256].strip()
    got = None
    dimensions = (0, 0)
    if rc == 0:
        try:
            got = read_rgba(got_path)
            dimensions = got.size
        except ValueError as e:
            rec.update(status='comparison_limit', detail=str(e))
            return rec
    prc, pmsg = capped([sys.executable, '-I', __file__, '--pillow', source, ref_path,
                        *map(str, dimensions)],
                       work / 'pillow.log')
    ref = None
    if prc == 0:
        ref = read_rgba(ref_path)
        rec['oracle'] = 'Pillow'
    if ref is None:
        frc, fmsg = capped([FFMPEG, '-y', '-v', 'error', '-threads', '1',
                           '-max_pixels', str(MAX_PIXELS), '-i', source,
                           '-frames:v', '1', '-threads', '1', '-c:v', 'pam',
                           '-pix_fmt', reference_pixels, pam_path], work / 'ffmpeg.log')
        if frc == 0:
            try:
                ref = read_rgba(pam_path, pam=True)
                rec['oracle'] = 'ffmpeg'
            except Exception as e:
                rec['oracle_detail'] = str(e)
        else:
            rec['oracle_detail'] = (pmsg + '\n' + fmsg)[:1024]
    if rc:
        rec['status'] = 'rejected_oracle_ok' if ref else 'rejected_both'
        return rec
    if ref is None:
        rec['status'] = 'no_oracle'
        return rec
    try:
        rec['dimensions'] = got.size
        tol = 8 if codec == 'jpeg' or (codec == 'tiff' and '"lossy": true' in pmsg) else 0
        if codec == 'dds':
            with source.open('rb') as f:
                header = f.read(148)
            fourcc = header[84:88]
            dxgi = struct.unpack_from('<I', header, 128)[0] if fourcc == b'DX10' and len(header) >= 148 else 0
            if dxgi in (81, 84, 95, 96) or fourcc in (b'BC4S', b'BC5S'):
                tol = 1
                rec['tolerance_reason'] = 'SNORM/half-float to RGBA8 quantization'
        rec.update(difference(ref, got, tol))
        rec['status'] = 'match' if rec.get('bad_pixels') == 0 else 'mismatch'
        if rec['status'] == 'mismatch' and rec.get('oracle') == 'Pillow':
            # Retain both comparisons. A second independent reader distinguishes
            # an implementation error from a decoder or rendering disagreement.
            frc, fmsg = capped([FFMPEG, '-y', '-v', 'error', '-threads', '1',
                               '-max_pixels', str(MAX_PIXELS), '-i', source,
                               '-frames:v', '1', '-threads', '1', '-c:v', 'pam',
                               '-pix_fmt', reference_pixels, pam_path], work / 'ffmpeg.log')
            if frc == 0:
                other = difference(read_rgba(pam_path, pam=True), got, tol)
                rec['secondary_comparison'] = other
                if other.get('bad_pixels') == 0:
                    rec['primary_comparison'] = {k: rec[k] for k in ('worst', 'bad_pixels', 'size_mismatch') if k in rec}
                    rec.update(other, oracle='ffmpeg', oracle_disagreement='Pillow', status='match')
    except Exception as e:
        rec['status'] = 'comparison_limit'
        rec['detail'] = str(e)
    return rec


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '--pillow':
        return pillow_worker(sys.argv[2], sys.argv[3], *map(int, sys.argv[4:6]))
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('dump')
    ap.add_argument('work')
    ap.add_argument('--codec', default='')
    ap.add_argument('--retry', action='store_true')
    args = ap.parse_args()
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    output = work / ('results_' + (args.codec or 'all') + '.jsonl')
    done = set()
    stats = collections.defaultdict(collections.Counter)
    if output.exists() and not args.retry:
        with output.open(encoding='utf-8') as f:
            for line in f:
                rec = json.loads(line)
                done.add(rec['path'])
                stats[rec['codec']][rec['status']] += 1
    with output.open('w' if args.retry else 'a', encoding='utf-8', buffering=1) as f:
        for root in ROOTS:
            for parent, dirs, names in os.walk(ROOT / root):
                dirs.sort()
                for name in sorted(names):
                    codec = EXT.get(Path(name).suffix.lower())
                    if not codec or (args.codec and codec != args.codec):
                        continue
                    source = Path(parent) / name
                    if source.suffix.lower() == '.pic':
                        with source.open('rb') as s:
                            if not s.read(16).startswith(b'#?'):
                                continue
                    rel = str(source.relative_to(ROOT))
                    if rel in done:
                        continue
                    try:
                        rec = inspect(Path(args.dump).resolve(), source, work, codec)
                    except Exception as e:
                        rec = {'codec': codec, 'path': rel, 'status': 'harness_error',
                               'detail': str(e)[:1024]}
                    f.write(json.dumps(rec) + '\n')
                    stats[codec][rec['status']] += 1
                    total = sum(sum(c.values()) for c in stats.values())
                    if total % 50 == 0:
                        print('progress', total, codec, flush=True)
    for codec, counts in sorted(stats.items()):
        print(codec, json.dumps(dict(counts), sort_keys=True), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
