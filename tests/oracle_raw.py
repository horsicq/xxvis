# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""TIM, TIM2, VIFF and Utah RLE specification fixtures and damage checks.

Usage: python -I oracle_raw.py <dump.exe> <work>
No installed independent reader supports these four formats. Fixtures are
encoded from the layouts documented by the existing container readers; the
expected RGBA arrays originate from the fixture generator, never xxvis.
All comparisons are exact (tolerance 0). Numeric VIFF display normalization,
TIM STP coverage and PS2 GS alpha policies are explicit in the fixture code.
"""
import json
import math
from pathlib import Path
import random
import struct
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from raw_capped import run as capped_run


def rgba(flat):
    return bytes(c for p in flat for c in p)


def psx(v):
    return tuple(((v >> s) & 31) * 255 // 31 for s in (0, 5, 10)) + (255 if v else 0,)


def block(w, h, data):
    return struct.pack('<I4H', 12 + len(data), 0, 0, w, h) + data


def tim(mode, palettes=1):
    w, h = (8 if mode == 0 else 6), 3
    colors = 16 if mode == 0 else 256
    values = [0, 31, 31 << 5, 31 << 10, 0x7fff, 0x8000, 31 | (31 << 10), (31 << 5) | (31 << 10)]
    header = struct.pack('<II', 16, mode | (8 if mode < 2 else 0))
    if mode < 2:
        pal = [[values[(i + k) % len(values)] for i in range(colors)] for k in range(palettes)]
        indices = [(x + y * 3) % colors for y in range(h) for x in range(w)]
        palette = block(colors, palettes, struct.pack('<' + 'H' * (colors * palettes), *(v for row in pal for v in row)))
        data = bytes(indices) if mode == 1 else bytes(indices[i] | indices[i + 1] << 4 for i in range(0, len(indices), 2))
        expected = [rgba([psx(row[i]) for i in indices]) for row in pal]
        return header + palette + block(w // (4 if mode == 0 else 2), h, data), w, h, expected
    if mode == 2:
        src = [values[i % len(values)] for i in range(w * h)]
        return header + block(w, h, struct.pack('<' + 'H' * len(src), *src)), w, h, [rgba([psx(v) for v in src])]
    # Odd RGB width with one byte of end-of-row word padding.
    w = 3
    pixels = [(x * 53, y * 71, (x + y) * 37, 255) for y in range(h) for x in range(w)]
    rows = [bytes(c for p in pixels[y * w:(y + 1) * w] for c in p[:3]) + b'\x99' for y in range(h)]
    return header + block(5, h, b''.join(rows)), w, h, [rgba(pixels)]


def tm2_picture(kind, ct=3, csm2=True, reverse=False):
    w, h = 7, 3
    n = w * h
    colors = 16 if kind == 4 else 256 if kind == 5 else 0
    # Only endpoint five-bit values avoid a display scaling convention ambiguity.
    vals16 = [0, 0xffff, 0x801f, 0x83e0, 0xfc00, 0x7fff, 0x8000]
    raw32 = [(i * 43 % 256, i * 71 % 256, i * 31 % 256, [0, 1, 64, 127, 128, 200][i % 6]) for i in range(max(n, colors))]
    if reverse:
        raw32.reverse()

    def samples(t, count):
        if t == 1:
            v = [vals16[i % len(vals16)] for i in range(count)]
            return struct.pack('<' + 'H' * count, *v), [tuple(255 if x & (31 << s) else 0 for s in (0, 5, 10)) + (255 if x & 0x8000 else 0,) for x in v]
        v = raw32[:count]
        if t == 2:
            return bytes(c for p in v for c in p[:3]), [p[:3] + (255,) for p in v]
        return rgba(v), [p[:3] + (min(255, p[3] * 2),) for p in v]

    if kind <= 3:
        data, expected = samples(kind, n)
        palette = b''
        clut_type = 0
    else:
        indices = [(i * 11) % colors for i in range(n)]
        data = bytes(indices) if kind == 5 else bytes(indices[i] | ((indices[i + 1] if i + 1 < n else 0) << 4) for i in range(0, n, 2))
        palette, logical = samples(ct, colors)
        if kind == 5 and not csm2:
            stride = {1: 2, 2: 3, 3: 4}[ct]
            # CSM1 memory consists of 32-entry groups ordered 0..7,16..23,8..15,24..31.
            order = [base + offset + i for base in range(0, 256, 32) for offset in (0, 16, 8, 24) for i in range(8)]
            palette = b''.join(palette[i * stride:(i + 1) * stride] for i in order)
        expected = [logical[i] for i in indices]
        clut_type = ct | (128 if csm2 else 0)
    p = bytearray(48)
    struct.pack_into('<IIIHH4BHH', p, 0, 48 + len(data) + len(palette), len(palette), len(data), 48, colors, 0, 1, clut_type, kind, w, h)
    return bytes(p) + data + palette, w, h, rgba(expected)


def tm2(pictures, aligned=False):
    chunks = [tm2_picture(*args) for args in pictures]
    head = b'TIM2' + bytes([4, int(aligned)]) + struct.pack('<H', len(chunks)) + bytes(8)
    if aligned:
        head += bytes(112)
    return head + b''.join(c[0] for c in chunks), chunks[0][1], chunks[0][2], [c[3] for c in chunks]


def viff(bands=3, typ=1, le=True, maps=0, frames=1, extreme=False):
    w, h = 7, 3
    n = w * h
    e = '<' if le else '>'
    head = bytearray(1024)
    head[:5] = bytes([0xab, 1, 1, 3, 8 if le else 2])
    for offset, value in [(520, w), (524, h), (548, 1), (556, frames), (560, bands), (564, typ)]:
        struct.pack_into(e + 'I', head, offset, value)
    palette = b''
    if maps:
        for offset, value in [(572, 1), (576, 1), (580, maps), (584, 16), (592, 1)]:
            struct.pack_into(e + 'I', head, offset, value)
        palette = bytes((i * 13 + c * 47) % 256 for c in range(maps) for i in range(16))
    data = b''
    expected = []
    for k in range(frames):
        src = [(i * 19 + c * 31 + k * 71) % (16 if maps else 256) for c in range(bands) for i in range(n)]
        if typ != 1:
            src = [v - 128 for v in src]
            if typ in (5, 9):
                src = [v / 8 for v in src]
                if extreme:
                    src[0], src[1] = -1e308, 1e308
            data += struct.pack(e + {2: 'h', 4: 'i', 5: 'f', 9: 'd'}[typ] * len(src), *src)
            lo, hi = min(src), max(src)
            if extreme:
                src = [int((v / 2 - lo / 2) / (hi / 2 - lo / 2) * 255 + .5) for v in src]
            else:
                src = [int((v - lo) / (hi - lo) * 255 + .5) for v in src]
        else:
            data += bytes(src)
        out = []
        for i in range(n):
            if maps:
                idx = src[i]
                p = [palette[(0 if maps <= 2 else c) * 16 + idx] for c in range(3)]
                p.append(palette[(maps - 1) * 16 + idx] if maps in (2, 4) else 255)
            else:
                p = [src[(0 if bands == 1 else c) * n + i] for c in range(3)]
                p.append(src[3 * n + i] if bands == 4 else 255)
            out.append(p)
        expected.append(rgba(out))
    return bytes(head) + palette + data, w, h, expected


def urt(bands=3, alpha=False, maps=0, run=False, long=False, background=False, skip=False, comments=False):
    w, h = (263 if long else 7), 3
    flags = (4 if alpha else 0) | (1 if background else 2) | (8 if comments else 0)
    head = struct.pack('<H4H5B', 0xcc52, 0, 0, w, h, flags, bands, 8, maps, 8 if maps else 0)
    bg = [7 + 11 * c for c in range(bands)] if background else [0] * bands
    head += bytes(bg) if background else b'\0'
    pal = [[(i * (c + 1) + c * 31) % 256 for i in range(256)] for c in range(maps)]
    if maps:
        head += struct.pack('<' + 'H' * (maps * 256), *(v * 257 for row in pal for v in row))
    if comments:
        text = b'fixture\0author=spec\0'
        head += struct.pack('<H', len(text)) + text + (b'\0' if len(text) & 1 else b'')
    expected = [list((bg[0],) * 3 if bands == 1 else bg) + [0 if alpha else 255] for _ in range(w * h)]
    data = b''

    def inst(code, count):
        return bytes([code | 64, 0]) + struct.pack('<H', count) if count > 255 else bytes([code, count])

    for y in range(h):
        for c in list(range(bands)) + ([255] if alpha else []):
            data += bytes([2, c])
            start = 2 if skip else 0
            if start:
                data += inst(3, start)
            src = [((x * 17 + y * 29 + c * 43) % 256) for x in range(start, w)]
            if run:
                src = [src[0]] * len(src)
                data += inst(6, len(src) - 1) + bytes([src[0], 0])
            else:
                data += inst(5, len(src) - 1) + bytes(src) + (b'\0' if len(src) & 1 else b'')
            for x, v in enumerate(src, start):
                p = expected[(h - 1 - y) * w + x]
                if c == 255:
                    p[3] = v
                elif bands == 1:
                    p[:3] = [v] * 3
                else:
                    p[c] = v
        if y != h - 1:
            data += inst(1, 1)
    data += bytes([7, 0])
    if maps:
        for p in expected:
            p[:3] = [pal[0 if maps == 1 else c][p[c]] for c in range(3)]
    return head + data, w, h, [rgba(expected)]


def fixtures():
    result = []

    def add(codec, name, ext, fixture):
        result.append((codec, name, ext, fixture))

    for mode in range(4):
        add('sony_tim', 'tim_' + str(mode), 'tim', tim(mode, 2 if mode < 2 else 1))
    for kind in range(1, 6):
        for ct in ((1, 2, 3) if kind >= 4 else (3,)):
            for csm2 in ((False, True) if kind == 5 else (True,)):
                add('sony_tim2', f'tim2_{kind}_{ct}_{int(csm2)}', 'tm2', tm2([(kind, ct, csm2)]))
    add('sony_tim2', 'tim2_multi', 'tm2', tm2([(3, 3, True, False), (3, 3, True, True)]))
    for le in (False, True):
        for bands in (1, 3, 4):
            add('khoros_viff', f'viff_byte_{bands}_{le}', 'viff', viff(bands, le=le))
        for typ in (2, 4, 5, 9):
            add('khoros_viff', f'viff_numeric_{typ}_{le}', 'viff', viff(3, typ, le))
        for maps in range(1, 5):
            add('khoros_viff', f'viff_map_{maps}_{le}', 'viff', viff(1, le=le, maps=maps))
    add('khoros_viff', 'viff_multi', 'viff', viff(frames=2))
    add('khoros_viff', 'viff_double_extreme', 'viff', viff(1, 9, extreme=True))
    for bands in (1, 3):
        for run in (False, True):
            for alpha in (False, True):
                add('utah_rle', f'urt_{bands}_{run}_{alpha}', 'rle', urt(bands, alpha, run=run))
    for options in [dict(long=True), dict(long=True, run=True), dict(skip=True, background=True, alpha=True),
                    dict(maps=1), dict(maps=3, comments=True)]:
        add('utah_rle', 'urt_special_' + str(len(result)), 'rle', urt(**options))
    a, b = urt(1), urt(3, True)
    add('utah_rle', 'urt_multi', 'rle', (a[0] + b[0], a[1], a[2], a[3] + b[3]))
    return result


def main():
    dump = str(Path(sys.argv[1]).resolve())
    if not Path(dump).is_file():
        raise SystemExit('dump executable does not exist: ' + dump)
    work = Path(sys.argv[2]).resolve()
    work.mkdir(parents=True, exist_ok=True)
    rng = random.Random(1601)
    report = {}
    for codec, name, ext, (data, w, h, expected) in fixtures():
        stats = report.setdefault(codec, dict(fixtures=0, frames=0, rejects=0, damaged=0, failures=[]))
        path, raw = work / (name + '.' + ext), work / (name + '.rgba')
        path.write_bytes(data)
        try:
            for index, ref in enumerate(expected):
                r = capped_run([dump, str(path), str(raw), str(index)], capture_output=True, timeout=5)
                assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
                assert r.stdout.decode().split()[0] == codec, r.stdout
                assert int(r.stdout.decode().split()[3]) == len(expected), r.stdout
                head, actual = raw.read_bytes().split(b'\n', 1)
                assert head == f'{w} {h}'.encode(), head
                assert actual == ref, next(((i, a, b) for i, (a, b) in enumerate(zip(actual, ref)) if a != b), 'length mismatch')
                stats['frames'] += 1
            stats['fixtures'] += 1
            print('PASS', name, 'frames', len(expected), 'tolerance 0', flush=True)
        except Exception as e:
            stats['failures'].append(name + ': ' + repr(e))
            print('FAIL', name, repr(e), flush=True)
        # Header truncation, payload truncation, and repeatable mutations.
        damaged = [data[:i] for i in sorted(set([0, 1, 7, 15, len(data) // 2, len(data) - 1])) if i < len(data)]
        for _ in range(8):
            b = bytearray(data)
            for _ in range(rng.randint(1, 4)):
                i = rng.randrange(len(b))
                b[i] ^= 1 << rng.randrange(8)
            damaged.append(bytes(b))
        badpath = work / ('damaged.' + ext)
        for blob in damaged:
            badpath.write_bytes(blob)
            try:
                r = capped_run([dump, str(badpath), str(raw)], capture_output=True, timeout=5)
                assert r.returncode in (0, 2), (r.returncode, r.stdout, r.stderr)
                assert b'AddressSanitizer' not in r.stderr, r.stderr
                stats['damaged'] += 1
            except Exception as e:
                stats['failures'].append(name + ' damage: ' + repr(e))
                print('FAIL DAMAGE', name, repr(e), flush=True)
    # Explicitly exercise valid but unsupported layout tags as well as damage.
    rejected = []
    blob = bytearray(tm2([(3,)])[0]); blob[5] = 1
    rejected.append(('sony_tim2', 'tim2_alignment128', 'tm2', blob))
    for offset, value in ((32, 1), (33, 2)):
        blob = bytearray(tm2([(3,)])[0]); blob[offset] = value
        rejected.append(('sony_tim2', 'tim2_layout_' + str(offset), 'tm2', blob))
    for offset, value in ((528, 1), (552, 1), (564, 0), (568, 1)):
        blob = bytearray(viff()[0]); struct.pack_into('<I', blob, offset, value)
        rejected.append(('khoros_viff', 'viff_unsupported_' + str(offset), 'viff', blob))
    blob = bytearray(urt()[0]); blob[11] = 2
    rejected.append(('utah_rle', 'urt_two_color', 'rle', blob))
    for codec, name, ext, blob in rejected:
        path, raw = work / (name + '.' + ext), work / 'rejected.rgba'
        path.write_bytes(blob)
        try:
            r = capped_run([dump, str(path), str(raw)], capture_output=True, timeout=5)
            assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
            report[codec]['rejects'] += 1
        except Exception as e:
            report[codec]['failures'].append(name + ': ' + repr(e))
    (work / 'results.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2), flush=True)
    return int(any(s['failures'] for s in report.values()))


if __name__ == '__main__':
    sys.exit(main())
