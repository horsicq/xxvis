# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Pure-Python reference decoders for ETC1, ETC2 (RGB8, RGB8A1, RGBA8) and
EAC (R11, RG11), written from the OpenGL ES 3.0 / Khronos Data Format
specification.  Slow on purpose; intended as a test oracle.

Block layout notes (all blocks are big-endian 64-bit words):
  bit 63 is the most significant bit of byte 0.
  Pixel k = x*4 + y (column-major): 'a' is (0,0), 'b' is (0,1), 'e' is (1,0).
"""

__all__ = [
    "decode_etc1", "is_etc1_valid_block", "decode_etc2_rgb",
    "decode_etc2_rgba1", "decode_etc2_rgba8", "decode_eac_r11",
    "decode_eac_rg11", "etc2_block_mode",
]

# (small, large) modifier per table codeword.  Pixel index (msb<<1)|lsb:
# 0 -> +small, 1 -> +large, 2 -> -small, 3 -> -large.
_ETC1_MOD = ((2, 8), (5, 17), (9, 29), (13, 42),
             (18, 60), (24, 80), (33, 106), (47, 183))

_ETC2_DIST = (3, 6, 11, 16, 23, 32, 41, 64)

_EAC_TABLE = (
    (-3, -6, -9, -15, 2, 5, 8, 14),
    (-3, -7, -10, -13, 2, 6, 9, 12),
    (-2, -5, -8, -13, 1, 4, 7, 12),
    (-2, -4, -6, -13, 1, 3, 5, 12),
    (-3, -6, -8, -12, 2, 5, 7, 11),
    (-3, -7, -9, -11, 2, 6, 8, 10),
    (-4, -7, -8, -11, 3, 6, 7, 10),
    (-3, -5, -8, -11, 2, 4, 7, 10),
    (-2, -6, -8, -10, 1, 5, 7, 9),
    (-2, -5, -8, -10, 1, 4, 7, 9),
    (-2, -4, -8, -10, 1, 3, 7, 9),
    (-2, -5, -7, -10, 1, 4, 6, 9),
    (-3, -4, -7, -10, 2, 3, 6, 9),
    (-1, -2, -3, -10, 0, 1, 2, 9),
    (-4, -6, -8, -9, 3, 5, 7, 8),
    (-3, -5, -7, -9, 2, 4, 6, 8),
)

_KIND_ETC1 = 0
_KIND_RGB = 1
_KIND_A1 = 2


def _clamp255(v):
    return 0 if v < 0 else (255 if v > 255 else v)


def _sext3(v):
    return v - 8 if v & 4 else v


def _ext4(c):
    return c * 17


def _ext5(c):
    return (c << 3) | (c >> 2)


def _ext6(c):
    return (c << 2) | (c >> 4)


def _ext7(c):
    return (c << 1) | (c >> 6)


def _pix_index(v, x, y):
    k = x * 4 + y
    return (((v >> (16 + k)) & 1) << 1) | ((v >> k) & 1)


def _mode_of(v, kind):
    """Returns 'individual', 'differential', 'T', 'H' or 'planar'."""
    diff = (v >> 33) & 1
    if kind == _KIND_A1:
        diff = 1
    if not diff:
        return "individual"
    if kind == _KIND_ETC1:
        return "differential"
    r = ((v >> 59) & 31) + _sext3((v >> 56) & 7)
    if r < 0 or r > 31:
        return "T"
    g = ((v >> 51) & 31) + _sext3((v >> 48) & 7)
    if g < 0 or g > 31:
        return "H"
    b = ((v >> 43) & 31) + _sext3((v >> 40) & 7)
    if b < 0 or b > 31:
        return "planar"
    return "differential"


def etc2_block_mode(block8, punchthrough=False):
    """Mode name of an ETC2 colour block: 'individual', 'differential',
    'T', 'H' or 'planar' (punchthrough blocks are never 'individual')."""
    v = int.from_bytes(bytes(block8[:8]), "big")
    return _mode_of(v, _KIND_A1 if punchthrough else _KIND_RGB)


def is_etc1_valid_block(block8):
    """False when the block is in differential mode and base+delta leaves
    0..31 in any channel (such a block is not a well-defined ETC1 block)."""
    v = int.from_bytes(bytes(block8[:8]), "big")
    if not (v >> 33) & 1:
        return True
    for cs, ds in ((59, 56), (51, 48), (43, 40)):
        c = ((v >> cs) & 31) + _sext3((v >> ds) & 7)
        if c < 0 or c > 31:
            return False
    return True


def _decode_color_block(block8, kind):
    """Returns 16 (r,g,b,a) tuples indexed [y*4+x]."""
    v = int.from_bytes(block8, "big")
    mode = _mode_of(v, kind)
    opaque = True
    if kind == _KIND_A1:
        opaque = bool((v >> 33) & 1)
    out = [None] * 16

    if mode == "individual" or mode == "differential":
        if mode == "individual":
            base1 = (_ext4((v >> 60) & 15), _ext4((v >> 52) & 15), _ext4((v >> 44) & 15))
            base2 = (_ext4((v >> 56) & 15), _ext4((v >> 48) & 15), _ext4((v >> 40) & 15))
        else:
            r = (v >> 59) & 31
            g = (v >> 51) & 31
            b = (v >> 43) & 31
            # ETC1: wrap modulo 32 on overflow (see NOTES.md); for ETC2 the
            # sums are in range here by construction of the mode detection.
            r2 = (r + _sext3((v >> 56) & 7)) & 31
            g2 = (g + _sext3((v >> 48) & 7)) & 31
            b2 = (b + _sext3((v >> 40) & 7)) & 31
            base1 = (_ext5(r), _ext5(g), _ext5(b))
            base2 = (_ext5(r2), _ext5(g2), _ext5(b2))
        t1 = (v >> 37) & 7
        t2 = (v >> 34) & 7
        flip = (v >> 32) & 1
        for y in range(4):
            for x in range(4):
                second = (y >= 2) if flip else (x >= 2)
                base = base2 if second else base1
                small, large = _ETC1_MOD[t2 if second else t1]
                i = _pix_index(v, x, y)
                if opaque:
                    m = (small, large, -small, -large)[i]
                else:
                    if i == 2:
                        out[y * 4 + x] = (0, 0, 0, 0)
                        continue
                    m = (0, large, 0, -large)[i]
                out[y * 4 + x] = (_clamp255(base[0] + m), _clamp255(base[1] + m),
                                  _clamp255(base[2] + m), 255)
        return out

    if mode == "T" or mode == "H":
        if mode == "T":
            r1 = (((v >> 59) & 3) << 2) | ((v >> 56) & 3)
            g1 = (v >> 52) & 15
            b1 = (v >> 48) & 15
            r2 = (v >> 44) & 15
            g2 = (v >> 40) & 15
            b2 = (v >> 36) & 15
            d = _ETC2_DIST[(((v >> 34) & 3) << 1) | ((v >> 32) & 1)]
            c1 = (_ext4(r1), _ext4(g1), _ext4(b1))
            c2 = (_ext4(r2), _ext4(g2), _ext4(b2))
            paint = (c1,
                     tuple(_clamp255(c + d) for c in c2),
                     c2,
                     tuple(_clamp255(c - d) for c in c2))
        else:
            r1 = (v >> 59) & 15
            g1 = (((v >> 56) & 7) << 1) | ((v >> 52) & 1)
            b1 = (((v >> 51) & 1) << 3) | ((v >> 47) & 7)
            r2 = (v >> 43) & 15
            g2 = (v >> 39) & 15
            b2 = (v >> 35) & 15
            c1 = (_ext4(r1), _ext4(g1), _ext4(b1))
            c2 = (_ext4(r2), _ext4(g2), _ext4(b2))
            val1 = (c1[0] << 16) | (c1[1] << 8) | c1[2]
            val2 = (c2[0] << 16) | (c2[1] << 8) | c2[2]
            di = (((v >> 34) & 1) << 2) | (((v >> 32) & 1) << 1) | (1 if val1 >= val2 else 0)
            d = _ETC2_DIST[di]
            paint = (tuple(_clamp255(c + d) for c in c1),
                     tuple(_clamp255(c - d) for c in c1),
                     tuple(_clamp255(c + d) for c in c2),
                     tuple(_clamp255(c - d) for c in c2))
        for y in range(4):
            for x in range(4):
                i = _pix_index(v, x, y)
                if not opaque and i == 2:
                    out[y * 4 + x] = (0, 0, 0, 0)
                else:
                    p = paint[i]
                    out[y * 4 + x] = (p[0], p[1], p[2], 255)
        return out

    # planar (always opaque, also for punchthrough blocks)
    ro = _ext6((v >> 57) & 63)
    go = _ext7((((v >> 56) & 1) << 6) | ((v >> 49) & 63))
    bo = _ext6((((v >> 48) & 1) << 5) | (((v >> 43) & 3) << 3) | ((v >> 39) & 7))
    rh = _ext6((((v >> 34) & 31) << 1) | ((v >> 32) & 1))
    gh = _ext7((v >> 25) & 127)
    bh = _ext6((v >> 19) & 63)
    rv = _ext6((v >> 13) & 63)
    gv = _ext7((v >> 6) & 127)
    bv = _ext6(v & 63)
    for y in range(4):
        for x in range(4):
            out[y * 4 + x] = (
                _clamp255((x * (rh - ro) + y * (rv - ro) + 4 * ro + 2) >> 2),
                _clamp255((x * (gh - go) + y * (gv - go) + 4 * go + 2) >> 2),
                _clamp255((x * (bh - bo) + y * (bv - bo) + 4 * bo + 2) >> 2),
                255)
    return out


def _eac_indices(block8):
    bits = int.from_bytes(block8[2:8], "big")
    idx = [0] * 16
    for x in range(4):
        for y in range(4):
            k = x * 4 + y
            idx[y * 4 + x] = (bits >> (45 - 3 * k)) & 7
    return idx


def _decode_eac_alpha(block8):
    """16 alpha values (0..255) indexed [y*4+x]."""
    base = block8[0]
    mult = block8[1] >> 4
    tab = _EAC_TABLE[block8[1] & 15]
    return [_clamp255(base + tab[i] * mult) for i in _eac_indices(block8)]


def _decode_eac11(block8, signed):
    """16 11-bit values indexed [y*4+x]."""
    mult = block8[1] >> 4
    tab = _EAC_TABLE[block8[1] & 15]
    idx = _eac_indices(block8)
    out = []
    if signed:
        base = block8[0] - 256 if block8[0] & 0x80 else block8[0]
        if base == -128:
            base = -127
        for i in idx:
            if mult:
                v = base * 8 + tab[i] * mult * 8
            else:
                v = base * 8 + tab[i]
            out.append(-1023 if v < -1023 else (1023 if v > 1023 else v))
    else:
        base = block8[0]
        for i in idx:
            if mult:
                v = base * 8 + 4 + tab[i] * mult * 8
            else:
                v = base * 8 + 4 + tab[i]
            out.append(0 if v < 0 else (2047 if v > 2047 else v))
    return out


def _check(data, w, h, bsize):
    if w <= 0 or h <= 0:
        raise ValueError("bad dimensions")
    bx = (w + 3) // 4
    by = (h + 3) // 4
    if len(data) < bx * by * bsize:
        raise ValueError("not enough data: need %d bytes, got %d" % (bx * by * bsize, len(data)))
    return bx, by


def _decode_rgba_image(data, w, h, bsize, blockfn):
    data = bytes(data)
    bx, by = _check(data, w, h, bsize)
    out = bytearray(w * h * 4)
    for j in range(by):
        for i in range(bx):
            off = (j * bx + i) * bsize
            px = blockfn(data[off:off + bsize])
            for y in range(4):
                yy = j * 4 + y
                if yy >= h:
                    break
                for x in range(4):
                    xx = i * 4 + x
                    if xx >= w:
                        break
                    o = (yy * w + xx) * 4
                    out[o:o + 4] = bytes(px[y * 4 + x])
    return bytes(out)


def decode_etc1(data, w, h):
    """ETC1 -> RGBA8 (alpha 255).  Differential overflow wraps modulo 32."""
    return _decode_rgba_image(data, w, h, 8, lambda b: _decode_color_block(b, _KIND_ETC1))


def decode_etc2_rgb(data, w, h):
    """ETC2 RGB8 -> RGBA8 (alpha 255)."""
    return _decode_rgba_image(data, w, h, 8, lambda b: _decode_color_block(b, _KIND_RGB))


def decode_etc2_rgba1(data, w, h):
    """ETC2 RGB8 punchthrough alpha -> RGBA8; transparent pixels are (0,0,0,0)."""
    return _decode_rgba_image(data, w, h, 8, lambda b: _decode_color_block(b, _KIND_A1))


def _rgba8_block(b):
    alpha = _decode_eac_alpha(b[0:8])
    rgb = _decode_color_block(b[8:16], _KIND_RGB)
    return [(rgb[i][0], rgb[i][1], rgb[i][2], alpha[i]) for i in range(16)]


def decode_etc2_rgba8(data, w, h):
    """ETC2 RGBA8 (EAC alpha block then ETC2 RGB block) -> RGBA8."""
    return _decode_rgba_image(data, w, h, 16, _rgba8_block)


def _decode_plane11(data, w, h, bsize, boff, signed):
    bx, by = _check(data, w, h, bsize)
    out = [0] * (w * h)
    for j in range(by):
        for i in range(bx):
            off = (j * bx + i) * bsize + boff
            px = _decode_eac11(data[off:off + 8], signed)
            for y in range(4):
                yy = j * 4 + y
                if yy >= h:
                    break
                for x in range(4):
                    xx = i * 4 + x
                    if xx >= w:
                        break
                    out[yy * w + xx] = px[y * 4 + x]
    return out


def decode_eac_r11(data, w, h, signed):
    """EAC R11 -> list of w*h ints (unsigned 0..2047, signed -1023..1023)."""
    return _decode_plane11(bytes(data), w, h, 8, 0, bool(signed))


def decode_eac_rg11(data, w, h, signed):
    """EAC RG11 -> list of w*h (r, g) tuples."""
    data = bytes(data)
    r = _decode_plane11(data, w, h, 16, 0, bool(signed))
    g = _decode_plane11(data, w, h, 16, 8, bool(signed))
    return list(zip(r, g))
