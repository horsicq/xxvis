# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Replay exact interrupted DPX-lane cases and their original damage seed.

Usage: python -I oracle_raw_dpx_retry.py PROD ASAN ORIGINAL_WORK RETRY_WORK LOG
Also closes the four historical big-endian XWD reference failures, using
native FFmpeg 555/565 bytes and Pillow's independent raw unpacker.
No fixture generator or decoded xxvis image supplies expected pixel values.
"""
from pathlib import Path
import json
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image
from raw_capped import run
from oracle_raw_dpx import expected, samples, xwd, FFMPEG


def main():
    prod, asan, original, work, log = map(Path, sys.argv[1:])
    prod, asan = prod.resolve(), asan.resolve()
    work.mkdir(parents=True, exist_ok=True)
    names, targets = [], set()
    with log.open() as stream:
        for line in stream:
            words = line.split()
            if words and words[0] in ('PASS', 'FAIL'):
                if words[1] != 'damaged':
                    names.append(words[1])
                if words[0] == 'FAIL':
                    targets.add(words[2] if words[1] == 'damaged' else words[1])
    # The original generator reused two true24 names for 24/32-bit storage;
    # replay preserves that original ordering to reproduce its damage seed.
    assert len(names) == 214, len(names)
    targets |= {'ffmpeg_xwd_' + fmt for fmt in ('rgb565be', 'bgr565be', 'rgb555be', 'bgr555be')}
    for order in (0, 1):
        name = 'xwd_true24_bpp24_order%d' % order
        pixels = [[(x * 178911 + y * 714031) & 0xffffff for x in range(13)] for y in range(7)]
        (original / (name + '.xwd')).write_bytes(xwd(pixels, 24, 24, byteorder=order))
        names.append(name)
        targets.add(name)
    rng = random.Random(0xD0C1A7)
    results = []
    for name in names:
        ext = '.cin' if name.startswith('cineon_') else '.xwd' if 'xwd_' in name else '.dpx'
        source = original / (name + ext)
        data = source.read_bytes()
        variants = [data[:cut] for cut in sorted({0, 4, 99, len(data) // 2, len(data) - 1}) if cut < len(data)]
        for _ in range(3):
            mutation = bytearray(data)
            for _ in range(4):
                pos = rng.randrange(len(mutation))
                mutation[pos] ^= 1 << rng.randrange(8)
            variants.append(bytes(mutation))
        if name not in targets:
            continue
        if name.startswith('cineon_8_p1_'):
            w, h, reference = expected(samples(3, 8), 8)
            tolerance = 0
        elif name.startswith('xwd_true24_bpp24_'):
            w, h = 13, 7
            pixels = [(x * 178911 + y * 714031) & 0xffffff for y in range(h) for x in range(w)]
            reference = bytes(c for p in pixels for c in ((p >> 16) & 255, (p >> 8) & 255, p & 255, 255))
            tolerance = 0
        elif name.startswith('ffmpeg_xwd_'):
            fmt = name.removeprefix('ffmpeg_xwd_')
            native = run([FFMPEG, '-v', 'error', '-threads', '1', '-i', source,
                          '-frames:v', '1', '-threads', '1', '-pix_fmt', fmt,
                          '-f', 'rawvideo', '-'], 30)
            assert native.returncode == 0, native.stderr
            raw = native.stdout
            swapped = bytearray(raw)
            swapped[0::2], swapped[1::2] = raw[1::2], raw[0::2]
            mode = ('BGR' if fmt.startswith('rgb') else 'RGB') + (';16' if '565' in fmt else ';15')
            w, h = 13, 7
            reference = Image.frombytes('RGB', (w, h), bytes(swapped), 'raw', mode).convert('RGBA').tobytes()
            tolerance = 1
        else:
            raise ValueError('unhandled failed fixture: ' + name)
        for label, dump in [('production', prod), ('asan', asan)]:
            out = work / (label + '.rgba')
            r = run([dump, source, out])
            assert r.returncode == 0, (name, label, r.stdout, r.stderr)
            head, pixels = out.read_bytes().split(b'\n', 1)
            assert head == ('%d %d' % (w, h)).encode()
            assert len(pixels) == len(reference)
            assert all(abs(a - b) <= tolerance for a, b in zip(pixels, reference)), (name, label)
            for i, blob in enumerate(variants):
                bad = work / ('damage' + ext)
                bad.write_bytes(blob)
                r = run([dump, bad, out])
                assert r.returncode in (0, 2), (name, label, i, r.stdout, r.stderr)
            record = dict(name=name, build=label, valid=1, damaged=len(variants),
                          seed='0xD0C1A7, original fixture order', tolerance=tolerance)
            results.append(record)
            print(json.dumps(record), flush=True)
    assert len(results) == len(targets) * 2
    (work / 'results.json').write_text(json.dumps(results, indent=2))
    print('PASS %d fixture/build checks and %d exact-seed damaged checks' %
          (len(results), sum(r['damaged'] for r in results)), flush=True)


if __name__ == '__main__':
    main()
