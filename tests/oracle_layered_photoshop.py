# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Small independently authored Photoshop fixtures; expected pixels from source arrays."""
import struct
import zlib


def be(fmt, *v):
    return struct.pack('>' + fmt, *v)


def pack(row, noop=True):
    # Exercise literals, repeats and the PackBits no-op independently.
    out = bytearray(b'\x80' if noop else b'')
    p = 0
    while p < len(row):
        q = p + 1
        while q < len(row) and row[q] == row[p] and q - p < 128:
            q += 1
        if q - p >= 2:
            out.extend((257 - (q - p), row[p]))
            p = q
        else:
            q = p + 1
            while q < len(row) and q - p < 128:
                if q + 1 < len(row) and row[q] == row[q + 1]:
                    break
                q += 1
            out.append(q - p - 1)
            out.extend(row[p:q])
            p = q
    return bytes(out)


def compressed(rows, comp, wide=False, noop=True):
    if comp == 0:
        return b''.join(rows)
    if comp == 2:
        return zlib.compress(b''.join(rows))
    parts = [pack(row, noop) for row in rows]
    return b''.join(be('I' if wide else 'H', len(row)) for row in parts) + b''.join(parts)


def psd(mode, depth, comp, version=1, alpha=False, noop=True, repeated=False):
    w, h = 9, 5
    colors = {0: 1, 1: 1, 2: 1, 3: 3, 4: 4}[mode]
    channels = colors + bool(alpha)
    samples = [[(i * (11 + c * 8) + c * 47) % 256 for i in range(w * h)] for c in range(channels)]
    if repeated:
        samples[0] = [([0, 0, 0, 31, 72, 72, 72, 72, 90][i % w] + i // w * 9) % 256 for i in range(w * h)]
    if mode == 0:
        samples[0] = [(i + i // w) % 2 for i in range(w * h)]
    palette = bytes((i * (c * 2 + 1) + c * 13) % 256 for c in range(3) for i in range(256)) if mode == 2 else b''
    rows = []
    for channel in samples:
        for y in range(h):
            row = channel[y * w:(y + 1) * w]
            if depth == 1:
                result = bytearray((w + 7) // 8)
                for x, v in enumerate(row):
                    result[x // 8] |= v << (7 - x % 8)
                rows.append(bytes(result))
            else:
                rows.append(bytes(v for x in row for v in ([x] if depth == 8 else [x, x])))
    head = b'8BPS' + be('H', version) + bytes(6) + be('HIIHH', channels, h, w, depth, mode)
    layer_section = b''
    if alpha:
        channel_data = []
        desc = []
        for c in range(channels):
            data = be('H', comp) + compressed(rows[c * h:(c + 1) * h], comp, version == 2, noop)
            desc.append(be('hI', -1 if c == colors else c, len(data)))
            channel_data.append(data)
        extra = bytes(8) + b'\x00\x00\x00\x00'
        record = be('iiiiH', 0, 0, h, w, channels) + b''.join(desc) + b'8BIMnorm' + bytes((255, 0, 0, 0)) + be('I', len(extra)) + extra
        info = be('h', -1) + record + b''.join(channel_data)
        info += bytes(len(info) & 1)
        layer_section = be('I', len(info)) + info + bytes(4)
    file = head + be('I', len(palette)) + palette + bytes(4) + be('Q' if version == 2 else 'I', len(layer_section)) + layer_section + be('H', comp) + compressed(rows, comp, version == 2, noop)
    result = bytearray()
    for i in range(w * h):
        s = [c[i] for c in samples]
        if mode == 0:
            rgb = [0 if s[0] else 255] * 3
        elif mode == 1:
            rgb = [s[0]] * 3
        elif mode == 2:
            rgb = [palette[s[0] + c * 256] for c in range(3)]
        elif mode == 3:
            rgb = s[:3]
        else:
            rgb = [((s[c] * 257 * s[3] * 257) // 65535) >> 8 for c in range(3)] if depth == 16 else [(s[c] * s[3] + 127) // 255 for c in range(3)]
        result.extend(rgb + [s[colors] if alpha else 255])
    return file, w, h, [bytes(result)] * (2 if alpha else 1)


def abr(version, comp):
    w, h = 7, 3
    records, frames = [], []
    for frame in range(2):
        samples = bytes((i * 19 + frame * 101) % 256 for i in range(w * h))
        name = be('I', 4) + 'ink\0'.encode('utf-16be') if version == 2 else b''
        record = bytes(4) + be('H', 25) + name + bytes(1) + be('hhhh', 0, 0, h, w) + be('iiiiHB', 0, 0, h, w, 8, comp)
        record += compressed([samples[y * w:(y + 1) * w] for y in range(h)], comp)
        records.append(be('HI', 2, len(record)) + record)
        frames.append(bytes(v for sample in samples for v in (0, 0, 0, sample)))
    return be('HH', version, 2) + b''.join(records), w, h, frames


def pat(mode, depth, comp):
    w, h = 7, 3
    colors = 3 if mode == 3 else 1
    records, frames = [], []
    for frame in range(2):
        channels = [bytes((i * (17 + c * 2) + c * 31 + frame * 47) % 256 for i in range(w * h)) for c in range(colors)]
        slots = []
        for samples in channels:
            rows = [bytes(v for s in samples[y * w:(y + 1) * w] for v in ([s] if depth == 8 else [s, s])) for y in range(h)]
            data = be('IiiiiHB', depth, 0, 0, h, w, depth, comp) + compressed(rows, comp)
            slots.append(be('II', 1, len(data)) + data)
        vm = be('iiiiI', 0, 0, h, w, colors) + b''.join(slots) + bytes(8)
        name = 'tile\0'.encode('utf-16be')
        records.append(be('IIHHI', 1, mode, h, w, 5) + name + b'\x03id\0' + be('II', 3, len(vm)) + vm)
        frames.append(bytes(v for i in range(w * h) for v in ([c[i] for c in channels] if colors == 3 else [channels[0][i]] * 3) + [255]))
    return b'8BPT' + be('HI', 1, 2) + b''.join(records), w, h, frames


def psd_low_bytes(mode, comp):
    file, w, h, unused = psd(mode, 16, 0)
    colors = {1: 1, 3: 3, 4: 4}[mode]
    planes = [[(((i * (11 + c * 8) + c * 47) % 256) << 8) | ((i * 37 + c * 19) & 255)
               for i in range(w * h)] for c in range(colors)]
    rows = [be('H' * w, *plane[y * w:(y + 1) * w]) for plane in planes for y in range(h)]
    result = bytearray()
    for i in range(w * h):
        if mode == 1:
            rgb = [planes[0][i] >> 8] * 3
        elif mode == 3:
            rgb = [planes[c][i] >> 8 for c in range(3)]
        else:
            rgb = [(planes[c][i] * planes[3][i] // 65535) >> 8 for c in range(3)]
        result.extend(rgb + [255])
    return file[:38] + be('H', comp) + compressed(rows, comp, noop=False), w, h, [bytes(result)]


def fixtures():
    # Opaque merged RGB, with a separate layer whose opacity adds transparency.
    for comp in (0, 1, 2):
        w, h = 3, 2
        rows = [bytes((20, 40, 60))] * 2 + [bytes((30, 50, 70))] * 2 + [bytes((80, 90, 100))] * 2
        channel_data = [be('H', comp) + compressed(rows[c * h:(c + 1) * h], comp, noop=False) for c in range(3)]
        extra = bytes(12)
        record = be('iiiiH', 0, 0, h, w, 3) + b''.join(be('hI', c, len(data)) for c, data in enumerate(channel_data))
        record += b'8BIMnorm' + bytes((128, 0, 0, 0)) + be('I', len(extra)) + extra
        info = be('h', 1) + record + b''.join(channel_data)
        info += bytes((-len(info)) & 3)
        layers = be('I', len(info)) + info + bytes(4)
        header = b'8BPS' + be('H', 1) + bytes(6) + be('HIIHH', 3, h, w, 8, 3)
        payload = header + bytes(8) + be('I', len(layers)) + layers + be('H', comp) + compressed(rows, comp, noop=False)
        rgb = [(20, 30, 80), (40, 50, 90), (60, 70, 100)] * 2
        expected = [b''.join(bytes((*v, alpha)) for v in rgb) for alpha in (255, 128)]
        yield (f'psd_layer_opacity_c{comp}', 'psd', payload, w, h, expected, 'spec')
    for mode in (1, 3, 4):
        for comp in (0, 1):
            yield (f'psd_lowbytes_m{mode}_c{comp}', 'psd', *psd_low_bytes(mode, comp), 'ffmpeg_psd')
    for mode in range(5):
        for depth in ([1] if mode == 0 else [8] if mode == 2 else [8, 16]):
            for comp in range(3):
                yield (f'psd_m{mode}_{depth}_c{comp}', 'psd', *psd(mode, depth, comp), 'pillow_psd')
    # Indexed transparency is resource 1047 (16-bit transparent palette index).
    data, w, h, frames = psd(2, 8, 1)
    at = 26 + 4 + 768
    resource = b'8BIM' + be('H', 1047) + bytes(2) + be('I', 2) + be('H', 0)
    data = data[:at] + be('I', len(resource)) + resource + data[at + 4:]
    pixels = bytearray(frames[0])
    for i in range(w * h):
        if (i * 11) % 256 == 0:
            pixels[i * 4 + 3] = 0
    yield ('psd_index_transparency', 'psd', data, w, h, [bytes(pixels)], 'spec')
    for depth in (8, 16):
        for comp in (0, 1):
            yield (f'psd_rgba_{depth}_c{comp}', 'psd', *psd(3, depth, comp, alpha=True), 'ffmpeg_psd')
    yield ('psd_gray_repeats', 'psd', *psd(1, 8, 1, noop=False, repeated=True), 'ffmpeg_psd')
    for mode, depth in ((0, 1), (1, 16), (3, 16), (4, 16)):
        yield (f'psd_ffmpeg_m{mode}_{depth}_rle', 'psd', *psd(mode, depth, 1, noop=False), 'ffmpeg_psd')
    yield ('psd_ffmpeg_rgba16_rle', 'psd', *psd(3, 16, 1, alpha=True, noop=False), 'ffmpeg_psd')
    for comp in (0, 1):
        yield (f'psb_rgb_c{comp}', 'psb', *psd(3, 8, comp, version=2), 'spec')
    for version in (1, 2):
        for comp in (0, 1):
            yield (f'abr_v{version}_c{comp}', 'abr', *abr(version, comp), 'spec')
    for mode in (1, 3):
        for depth in (8, 16):
            for comp in (0, 1):
                yield (f'pat_m{mode}_{depth}_c{comp}', 'pat', *pat(mode, depth, comp), 'spec')


def rejection_fixtures():
    yield ('abr_modern_v6', 'abr', be('HH', 6, 1))
    data, unused_w, unused_h, unused_frames = psd(3, 8, 0)
    header = bytearray(data)
    header[22:24] = be('H', 32)
    yield ('psd_float32', 'psd', bytes(header))
