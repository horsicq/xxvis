# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Specification-authored editor fixtures, exact RGBA expectations.

Aseprite chunks follow docs/ase-file-specs.md. PSP fixtures use the PSP3
block descriptors already documented by xxfclib's existing PSP reader.
Expected pixels are hand specified independently of the C decoders.
Neither fixture family has a Pillow/FFmpeg reader on the campaign host.
"""
import struct
import zlib


def _chunk(kind, payload):
    return struct.pack('<IH', 6 + len(payload), kind) + payload


def _layer(name=b'Layer', opacity=255, visible=True, background=False):
    flags = int(visible) | (8 if background else 0)
    return _chunk(0x2004, struct.pack('<HHHHHHB3xH', flags, 0, 0, 0, 0, 0,
                                    opacity, len(name)) + name)


def _cel(layer, pixels=None, width=3, height=2, x=0, y=0, opacity=255,
         compressed=False, link=None):
    kind = 1 if link is not None else (2 if compressed else 0)
    h = struct.pack('<HhhBHh5x', layer, x, y, opacity, kind, 0)
    if link is not None:
        return _chunk(0x2005, h + struct.pack('<H', link))
    return _chunk(0x2005, h + struct.pack('<HH', width, height) +
                  (zlib.compress(pixels) if compressed else pixels))


def _palette(colors):
    return _chunk(0x2019, struct.pack('<III8x', len(colors), 0, len(colors)-1) +
                  b''.join(struct.pack('<H4B', 0, *c) for c in colors))


def _ase(depth, frame_chunks, width=3, height=2, transparent=0):
    frames = []
    for chunks in frame_chunks:
        payload = b''.join(chunks)
        frames.append(struct.pack('<IHHHHI', 16+len(payload), 0xf1fa,
                                  len(chunks), 73, 0, 0) + payload)
    header = bytearray(128)
    struct.pack_into('<IHHHHHIH', header, 0, 128+sum(map(len, frames)),
                     0xa5e0, len(frames), width, height, depth, 1, 73)
    header[28] = transparent
    header[32] = header[33] = 1
    return bytes(header) + b''.join(frames)


def _block(kind, initial, data):
    return b'~BK\0' + struct.pack('<HII', kind, initial, len(data)) + data


def _rle(data):
    # PSP RLE: 1..128 literal bytes; 129..255 repeat next byte 1..127 times.
    if len(set(data)) == 1 and len(data) <= 127:
        return bytes((128+len(data), data[0]))
    return b''.join(bytes((len(data[p:p+128]),)) + data[p:p+128]
                    for p in range(0, len(data), 128))


def _psp(depth, compression, raster_layers, width=3, height=2):
    descriptor = bytearray(38)
    struct.pack_into('<IIdBHHHI', descriptor, 0, width, height, 72.0, 1,
                     compression, depth, 3 if depth == 24 else 1, 0)
    descriptor[27] = int(depth == 8)
    struct.pack_into('<H', descriptor, 36, len(raster_layers))
    layers = []
    for pixels, opacity, visible, x, y, cw, ch in raster_layers:
        layer = bytearray(375)
        layer[:6] = b'Layer\0'
        struct.pack_into('<4i', layer, 257, x, y, x+cw, y+ch)
        struct.pack_into('<4i', layer, 273, x, y, x+cw, y+ch)
        layer[289], layer[291] = opacity, int(visible)
        channels = 3 if depth == 24 else 1
        struct.pack_into('<HH', layer, 371, 1, channels)
        data = bytes(layer)
        for channel in range(channels):
            plane = pixels[channel::channels]
            packed = plane if compression == 0 else (_rle(plane) if compression == 1 else zlib.compress(plane))
            desc = struct.pack('<IIHH', len(packed), len(plane), 0,
                               channel+1 if depth == 24 else 0)
            data += _block(5, 12, desc + packed)
        layers.append(_block(4, 375, data))
    return (b'Paint Shop Pro Image File\n\x1a' + bytes(5) + struct.pack('<HH', 3, 0) +
            _block(0, 38, descriptor) + _block(3, 0, b''.join(layers)))


def fixtures():
    oracle = 'specification-authored exact RGBA (no installed independent reader)'
    colors = [(255, 0, 0, 255), (0, 255, 0, 128), (0, 0, 255, 255),
              (255, 255, 0, 255), (7, 11, 13, 64), (0, 0, 0, 0)]
    rgba = bytes(v for color in colors for v in color)
    # Transparent source RGB is not observable in a rendered composite.
    expected = rgba[:-4] + bytes(4)
    for compressed in (False, True):
        label = 'zlib' if compressed else 'raw'
        blob = _ase(32, [[_layer(), _cel(0, rgba, compressed=compressed)]])
        yield 'ase_rgba_' + label, 'aseprite', blob, 3, 2, [expected], oracle
    gray = bytes((0, 255, 63, 128, 128, 255, 192, 64, 255, 255, 4, 0))
    gray_expected = bytes((0,0,0,255, 63,63,63,128, 128,128,128,255,
                           192,192,192,64, 255,255,255,255, 0,0,0,0))
    for compressed in (False, True):
        yield 'ase_gray_' + str(int(compressed)), 'ase', _ase(16, [[_layer(), _cel(0, gray, compressed=compressed)]]), 3, 2, [gray_expected], oracle
    pal = [(21,22,23,255), (255,0,0,255), (0,255,0,255), (0,0,255,128)]
    indices = bytes((0, 1, 2, 3, 1, 0))
    pal_expected = bytes((0,0,0,0, 255,0,0,255, 0,255,0,255,
                         0,0,255,128, 255,0,0,255, 0,0,0,0))
    for compressed in (False, True):
        yield 'ase_index_' + str(int(compressed)), 'aseprite', _ase(8, [[_layer(), _palette(pal), _cel(0, indices, compressed=compressed)]]), 3, 2, [pal_expected], oracle
    second_palette = [(0,0,0,255), (255,255,255,255), (0,0,0,255), (255,255,0,255)]
    second_expected = bytes((0,0,0,0, 255,255,255,255, 0,0,0,255,
                            255,255,0,255, 255,255,255,255, 0,0,0,0))
    blob = _ase(8, [[_layer(), _palette(pal), _cel(0, indices, compressed=True)],
                    [_palette(second_palette), _cel(0, link=0)],
                    [_cel(0, link=1)]])
    yield 'ase_link_palette_change', 'ase', blob, 3, 2, [pal_expected, second_expected, second_expected], oracle
    blue = bytes((0,0,255,255))*6
    red = bytes((255,0,0,255))*6
    blob = _ase(32, [[_layer(b'base'), _layer(b'top', opacity=128), _cel(0, blue), _cel(1, red)]])
    yield 'ase_layer_opacity', 'ase', blob, 3, 2, [bytes((128,0,127,255))*6], oracle
    blob = _ase(32, [[_layer(), _cel(0, bytes((255,0,0,255))*4, width=2, height=2, x=-1, y=1, opacity=128)]])
    yield 'ase_clip_cel_opacity', 'ase', blob, 3, 2, [bytes(12)+bytes((255,0,0,128))+bytes(8)], oracle
    blob = _ase(32, [[_layer(opacity=128), _layer(b'hidden', visible=False),
                     _cel(0, red, opacity=128), _cel(1, blue)]])
    yield 'ase_combined_opacity_hidden', 'ase', blob, 3, 2, [bytes((255,0,0,64))*6], oracle
    legacy = _chunk(0x0011, struct.pack('<HBB', 1, 0, 2)+bytes((0,0,0,63,0,0)))
    yield 'ase_palette_6bit', 'ase', _ase(8, [[_layer(), legacy, _cel(0, bytes((1,0,1,0,1,0)))]]), 3, 2, [bytes((255,0,0,255,0,0,0,0))*3], oracle
    legacy8 = _chunk(0x0004, struct.pack('<HBB', 1, 0, 2)+bytes((0,0,0,12,34,56)))
    yield 'ase_palette_8bit_background', 'ase', _ase(8, [[_layer(background=True), legacy8, _cel(0, bytes((1,0,1,0,1,0)))]]), 3, 2, [bytes((12,34,56,255,0,0,0,255))*3], oracle
    yield 'ase_modern_palette_precedence', 'ase', _ase(8, [[_layer(), _palette(pal), legacy8, _cel(0, indices)]]), 3, 2, [pal_expected], oracle
    rgb = bytes((255,0,0, 0,255,0, 0,0,255, 255,255,0, 7,11,13, 99,88,77))
    psp_expected = bytes((255,0,0,255, 0,255,0,255, 0,0,255,255,
                          255,255,0,255, 7,11,13,255, 99,88,77,255))
    for compression in range(3):
        yield 'psp_rgb_' + str(compression), 'psp', _psp(24, compression, [(rgb,255,True,0,0,3,2)]), 3, 2, [psp_expected], oracle
        gray = bytes((0, 33, 99, 127, 222, 255))
        expect = b''.join(bytes((c,c,c,255)) for c in gray)
        yield 'psp_gray_' + str(compression), 'psp', _psp(8, compression, [(gray,255,True,0,0,3,2)]), 3, 2, [expect], oracle
    layers = [(bytes((0,0,255))*6,255,True,0,0,3,2),
              (bytes((255,0,0))*6,128,True,0,0,3,2),
              (bytes((0,255,0))*6,255,False,0,0,3,2)]
    yield 'psp_layers_opacity_hidden', 'psp', _psp(24, 1, layers), 3, 2, [bytes((128,0,127,255))*6], oracle
    yield 'psp_clip', 'psp', _psp(8, 0, [(bytes((44,66,88,99)),128,True,-1,1,2,2)]), 3, 2, [bytes(12)+bytes((66,66,66,128))+bytes(8)], oracle


def rejection_fixtures():
    """Recognizable formats whose rendering features are explicitly unsupported."""
    rgba = bytes((255, 0, 0, 255))*6
    group = bytearray(_layer())
    struct.pack_into('<H', group, 8, 1)  # layer type: group
    yield 'ase_group_unsupported', 'ase', _ase(32, [[bytes(group), _cel(0, rgba)]])
    blend = bytearray(_layer())
    struct.pack_into('<H', blend, 16, 1)  # multiply blend mode
    yield 'ase_blend_unsupported', 'ase', _ase(32, [[bytes(blend), _cel(0, rgba)]])
    cel = bytearray(_cel(0, rgba))
    struct.pack_into('<H', cel, 13, 3)  # tilemap cel type
    yield 'ase_tilemap_unsupported', 'ase', _ase(32, [[_layer(), bytes(cel)]])
    psp = bytearray(_psp(8, 0, [(bytes((0,33,66,99,132,165)),255,True,0,0,3,2)]))
    struct.pack_into('<H', psp, 32, 4)
    yield 'psp_version_unsupported', 'psp', bytes(psp)
