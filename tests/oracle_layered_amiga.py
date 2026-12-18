# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Specification-authored Amiga fixtures, exact RGBA8 expectations (tolerance 0).

IFF reference: EA IFF 85 ILBM/PBM and Commodore Amiga ROM Kernel Reference
Manual graphics Image/DiskObject structures. Classic icons have no palette;
their oracle explicitly selects Workbench 1.x pens and transparent pen zero.
Run this file with a lane-local directory to independently check IFF fixtures
with the installed ffmpeg. It does not use xxfclib to derive expectations.
"""
import os
import struct
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from layered_capped import capped


def _chunk(tag, data):
    return tag + struct.pack('>I', len(data)) + data + bytes(len(data) & 1)


def _rgba(colors):
    return bytes(c for color in colors for c in color)


def _planar_row(values, planes, width):
    stride = ((width + 15) // 16) * 2
    result = []
    for plane in range(planes):
        row = bytearray(stride)
        for x, value in enumerate(values):
            if value & (1 << plane):
                row[x // 8] |= 0x80 >> (x & 7)
        result.append(bytes(row))
    return result


def _byterun(row):
    # Independent fixture writer: no-ops, repeated runs, and literal packets.
    encoded = bytearray(b'\x80')
    at = 0
    while at < len(row):
        run = 1
        while at + run < len(row) and row[at + run] == row[at] and run < 128:
            run += 1
        if run >= 2:
            encoded += bytes((257 - run, row[at]))
            at += run
        else:
            start = at
            at += 1
            while at < len(row) and at - start < 128:
                if at + 1 < len(row) and row[at] == row[at + 1]:
                    break
                at += 1
            encoded += bytes((at - start - 1,)) + row[start:at]
    return bytes(encoded)


def _iff(width, rows, planes, palette=None, compression=0, mask=0,
         transparent=0, mode=0, masks=None, pbm=False):
    height = len(rows)
    bmhd = struct.pack('>HHhhBBBBHBBhh', width, height, 0, 0, planes, mask,
                       compression, 0, transparent, 1, 1, width, height)
    body = bytearray()
    for y, values in enumerate(rows):
        scanlines = [bytes(values) + bytes(width & 1)] if pbm else _planar_row(values, planes, width)
        if mask == 1:
            scanlines += _planar_row(masks[y], 1, width)
        for scanline in scanlines:
            body += _byterun(scanline) if compression else scanline
    chunks = _chunk(b'BMHD', bmhd)
    if palette is not None:
        chunks += _chunk(b'CMAP', bytes(v for color in palette for v in color))
    if mode:
        chunks += _chunk(b'CAMG', struct.pack('>I', mode))
    chunks += _chunk(b'ANNO', b'independent specification fixture')
    chunks += _chunk(b'BODY', bytes(body))
    form = (b'PBM ' if pbm else b'ILBM') + chunks
    return b'FORM' + struct.pack('>I', len(form)) + form


_ICON_PENS = ((0, 85, 170, 0), (255, 255, 255, 255),
              (0, 0, 0, 255), (255, 136, 0, 255))


def _icon_image(rows, depth=2, pick=None, onoff=0, origin=(0, 0)):
    width, height = len(rows[0]), len(rows)
    if pick is None:
        pick = (1 << depth) - 1
    head = struct.pack('>hhHHHI BB I', *origin, width, height, depth, 1, pick, onoff, 0)
    plane_rows = [_planar_row(row, depth, width) for row in rows]
    data = b''.join(plane_rows[y][p] for p in range(depth) for y in range(height))
    return head + data


def _icon(normal, selected=None, drawer=False, strings=False, revision=False,
          depth=2, pick=None, onoff=0):
    width, height = len(normal[0]), len(normal)
    head = bytearray(78)
    struct.pack_into('>HH', head, 0, 0xe310, 1)
    struct.pack_into('>HHH', head, 12, width, height, 4 | (2 if selected is not None else 0))
    struct.pack_into('>I', head, 22, 1)
    struct.pack_into('>I', head, 26, int(selected is not None))
    head[48] = 2 if drawer else 3
    if drawer:
        struct.pack_into('>I', head, 66, 1)
    if revision:
        struct.pack_into('>I', head, 44, 1)
    result = bytes(head) + (bytes(56) if drawer else b'')
    result += _icon_image(normal, depth, pick, onoff)
    if selected is not None:
        result += _icon_image(selected, depth, pick, onoff, (-2, 3))
    if strings:
        mutable = bytearray(result)
        for offset in (50, 54, 70):
            struct.pack_into('>I', mutable, offset, 1)
        result = bytes(mutable)
        def string(value):
            return struct.pack('>I', len(value) + 1) + value + b'\0'
        result += string(b'SYS:Utilities/More')
        result += struct.pack('>I', 12) + string(b'CLI') + string(b'PUBSCREEN=Workbench')
        result += string(b'CON:0/0/640/200/Fixture')
    if drawer and revision:
        result += struct.pack('>IH', 1, 2)
    return result


def fixtures():
    """Return (name, extension, file, width, height, RGBA_frames, oracle)."""
    cases = []
    iff_oracle = 'ffmpeg_iff; EA IFF ILBM specification; exact authored pixels'
    icon_oracle = 'Amiga RKRM DiskObject/Image; Workbench 1.x pens; transparent pen 0'
    for depth in range(1, 9):
        palette = [(i * 13 & 255, i * 71 & 255, 255 - i) for i in range(1 << depth)]
        rows = [[(x * 3 + y * 5) % len(palette) for x in range(17)] for y in range(3)]
        expected = _rgba([(*palette[i], 255) for row in rows for i in row])
        for compression in (0, 1):
            cases.append((f'ilbm_index{depth}_c{compression}', 'ilbm',
                          _iff(17, rows, depth, palette, compression), 17, 3, [expected], iff_oracle))
    palette = [(0, 0, 0), (200, 80, 20), (10, 170, 230), (255, 255, 255)]
    rows = [[0, 1, 2, 3, 0], [3, 2, 1, 0, 3]]
    masks = [[1, 0, 1, 0, 1], [0, 1, 1, 1, 0]]
    for compression in (0, 1):
        for masking in (1, 2):
            expected = _rgba([(*palette[v], (255 if masks[y][x] else 0) if masking == 1 else (0 if v == 2 else 255))
                              for y, row in enumerate(rows) for x, v in enumerate(row)])
            cases.append((f'ilbm_mask{masking}_c{compression}', 'ilbm',
                          _iff(5, rows, 2, palette, compression, masking, 2, masks=masks), 5, 2, [expected], iff_oracle))
    for compression in (0, 1):
        expected = _rgba([(*palette[v], 0 if v == 2 else 255) for row in rows for v in row])
        cases.append((f'pbm_chunky8_c{compression}', 'lbm',
                      _iff(5, rows, 8, palette, compression, 2, 2, pbm=True), 5, 2, [expected], iff_oracle))
    # Explicit HAM commands and expected pixels; first pixel of row two tests reset.
    pal6 = [(16, 32, 48), (68, 85, 102)] + [(0, 0, 0)] * 14
    ham6 = [[1, 0x1f, 0x22, 0x33, 0, 0x17], [0x14, 1, 0x2a, 0x35, 0x10, 0]]
    rgb6 = [(68, 85, 102), (68, 85, 255), (34, 85, 255), (34, 51, 255), (16, 32, 48), (16, 32, 119),
            (16, 32, 68), (68, 85, 102), (170, 85, 102), (170, 85, 102), (170, 85, 0), (16, 32, 48)]
    pal8 = [(17, 34, 51), (65, 82, 99)] + [(0, 0, 0)] * 62
    ham8 = [[1, 0x7f, 0x82, 0xc3, 0, 0x57], [0x44, 1, 0xaa, 0xd5, 0x40, 0]]
    rgb8 = [(65, 82, 99), (65, 82, 255), (8, 82, 255), (8, 12, 255), (17, 34, 51), (17, 34, 93),
            (17, 34, 16), (65, 82, 99), (170, 82, 99), (170, 85, 99), (170, 85, 0), (17, 34, 51)]
    for name, pixels, pal, colors, depth in [('ham6', ham6, pal6, rgb6, 6), ('ham8', ham8, pal8, rgb8, 8)]:
        for compression in (0, 1):
            cases.append((f'ilbm_{name}_c{compression}', 'ilbm', _iff(6, pixels, depth, pal, compression, mode=0x800),
                          6, 2, [_rgba([(*rgb, 255) for rgb in colors])], iff_oracle))
    ehb_palette = [(i * 7, 255 - i * 5, i * 3) for i in range(32)]
    ehb_rows = [[0, 31, 32, 63, 7, 39, 15, 47, 1]]
    expected = _rgba([(*(tuple(c // 2 for c in ehb_palette[v - 32]) if v >= 32 else ehb_palette[v]), 255) for v in ehb_rows[0]])
    for compression in (0, 1):
        cases.append((f'ilbm_ehb_c{compression}', 'ilbm', _iff(9, ehb_rows, 6, ehb_palette, compression, mode=0x80), 9, 1, [expected], iff_oracle))
    rgb_rows = [[(12, 34, 56), (255, 0, 1), (0, 128, 255), (7, 8, 9), (200, 100, 50)],
                [(0, 0, 0), (255, 255, 255), (11, 222, 33), (4, 55, 166), (1, 2, 3)]]
    values = [[r | g << 8 | b << 16 for r, g, b in row] for row in rgb_rows]
    for compression in (0, 1):
        expected = _rgba([(*rgb, 255) for row in rgb_rows for rgb in row])
        cases.append((f'ilbm_rgb24_c{compression}', 'ilbm', _iff(5, values, 24, compression=compression), 5, 2, [expected], iff_oracle))
    # A writer convention seen in the public 24.iff sample: the final BODY
    # padding byte is present in the file but excluded from the FORM length.
    odd_form = bytearray(_iff(1, [[1]], 24, compression=1))
    assert len(odd_form) % 2 == 0 and odd_form[-1] == 0
    odd_form[4:8] = struct.pack('>I', len(odd_form) - 9)
    cases.append(('ilbm_outer_body_padding', 'ilbm', bytes(odd_form), 1, 1,
                  [_rgba([(1, 0, 0, 255)])], iff_oracle))
    deep_expected = _rgba([(*rgb, 255 if masks[y][x] else 0) for y, row in enumerate(rgb_rows) for x, rgb in enumerate(row)])
    cases.append(('ilbm_rgb24_mask', 'ilbm', _iff(5, values, 24, compression=1, mask=1, masks=masks), 5, 2,
                  [deep_expected], 'EA IFF ILBM specification; deep24 mask unsupported by ffmpeg'))
    long_rows = [[((x * 37 + x // 7) ^ (x >> 3)) & 3 for x in range(1031)], [0] * 1031]
    long_expected = _rgba([(*palette[v], 255) for row in long_rows for v in row])
    cases.append(('ilbm_byterun_packet_limits', 'ilbm', _iff(1031, long_rows, 2, palette, 1), 1031, 2, [long_expected], iff_oracle))
    normal = [[(x + y) % 4 for x in range(17)] for y in range(3)]
    selected = [[3 - v for v in row] for row in normal]
    for name, sel, drawer, strings, revision in [
            ('normal', None, False, False, False),
            ('selected', selected, False, False, False),
            ('drawer_strings', selected, True, True, False),
            ('newdrawer', None, True, True, True)]:
        frames = [_rgba([_ICON_PENS[v] for row in normal for v in row])]
        if sel is not None:
            frames.append(_rgba([_ICON_PENS[v] for row in sel for v in row]))
        cases.append((f'amiga_icon_{name}', 'info', _icon(normal, sel, drawer, strings, revision), 17, 3, frames, icon_oracle))
    mono = [[0, 1, 0, 1, 1], [1, 0, 1, 0, 0]]
    cases.append(('amiga_icon_plane_pick_onoff', 'info', _icon(mono, depth=1, pick=2, onoff=1), 5, 2,
                  [_rgba([_ICON_PENS[1 + v * 2] for row in mono for v in row])], icon_oracle))
    cases.append(('amiga_icon_constant_pen', 'info', _icon(mono, depth=1, pick=0, onoff=2), 5, 2,
                  [_rgba([_ICON_PENS[2]] * 10)], icon_oracle))
    cases.append(('amiga_icon_mono', 'info', _icon(mono, depth=1), 5, 2,
                  [_rgba([_ICON_PENS[v] for row in mono for v in row])], icon_oracle))
    cases.append(('amiga_icon_depth3', 'info', _icon(normal, depth=3), 17, 3,
                  [_rgba([_ICON_PENS[v] for row in normal for v in row])], icon_oracle))
    return cases


def crosscheck(directory):
    """Report independent ffmpeg results, including unsupported variants."""
    os.makedirs(directory, exist_ok=True)
    ffmpeg = r'C:\ProgramData\chocolatey\bin\ffmpeg.exe'
    for name, ext, data, width, height, frames, oracle in fixtures():
        if ext == 'info':
            print('SPEC', name, oracle)
            continue
        path = os.path.join(directory, name + '.' + ext)
        with open(path, 'wb') as stream:
            stream.write(data)
        try:
            proc = capped([ffmpeg, '-v', 'error', '-threads', '1', '-i', path, '-frames:v', '1',
                           '-threads', '1', '-f', 'rawvideo', '-pix_fmt', 'rgba', 'pipe:1'], path + '.log', timeout=5)
        except (OSError, subprocess.TimeoutExpired) as error:
            print('UNAVAILABLE', name, str(error))
            continue
        if proc.returncode or len(proc.stdout) != width * height * 4:
            print('UNSUPPORTED', name, proc.stderr.decode(errors='replace').strip()[:300])
        elif proc.stdout == frames[0]:
            print('FFMPEG_PASS', name)
        else:
            first = next(i for i, (a, b) in enumerate(zip(proc.stdout, frames[0])) if a != b)
            print('FFMPEG_DIFF', name, 'pixel', first // 4, 'actual', list(proc.stdout[first // 4 * 4:first // 4 * 4 + 4]),
                  'spec', list(frames[0][first // 4 * 4:first // 4 * 4 + 4]))


if __name__ == '__main__':
    crosscheck(os.path.abspath(sys.argv[1]))
