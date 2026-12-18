# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Pure-Python reference decoder for PVRTC version 1 (2bpp and 4bpp),
following the integer arithmetic of Imagination's PVRTDecompress.cpp
(re-implemented from its documented behaviour, not copied).

Each 8-byte word is two little-endian uint32: modulation data, then colour
data.  Words are stored in Morton order (Y bits in even positions, X bits in
odd positions; surplus bits of the larger dimension are prepended).
"""

__all__ = ["decode_pvrtc"]

_REP = (0, 3, 5, 8)


def _color_a(c):
    """Colour A (low 16 bits, bit 0 is the modulation mode flag) -> 5,5,5,4."""
    if c & 0x8000:
        b4 = (c >> 1) & 0xF
        return ((c >> 10) & 0x1F, (c >> 5) & 0x1F, (b4 << 1) | (b4 >> 3), 0xF)
    r4 = (c >> 8) & 0xF
    g4 = (c >> 4) & 0xF
    b3 = (c >> 1) & 0x7
    return ((r4 << 1) | (r4 >> 3), (g4 << 1) | (g4 >> 3), (b3 << 2) | (b3 >> 1),
            ((c >> 12) & 0x7) << 1)


def _color_b(c):
    """Colour B (high 16 bits) -> 5,5,5,4."""
    if c & 0x80000000:
        return ((c >> 26) & 0x1F, (c >> 21) & 0x1F, (c >> 16) & 0x1F, 0xF)
    r4 = (c >> 24) & 0xF
    g4 = (c >> 20) & 0xF
    b4 = (c >> 16) & 0xF
    return ((r4 << 1) | (r4 >> 3), (g4 << 1) | (g4 >> 3), (b4 << 1) | (b4 >> 3),
            ((c >> 28) & 0x7) << 1)


def _interpolate(P, Q, R, S, bpp):
    """Bilinear upscale of four 5554 colours over one word-sized area whose
    corners are the word centres.  Returns [y*W+x] -> (r,g,b,a) 8-bit."""
    ww = 8 if bpp == 2 else 4
    out = [None] * (ww * 4)
    for x in range(ww):
        hp = [P[i] * ww + x * (Q[i] - P[i]) for i in range(4)]
        hr = [R[i] * ww + x * (S[i] - R[i]) for i in range(4)]
        for y in range(4):
            res = [4 * hp[i] + y * (hr[i] - hp[i]) for i in range(4)]
            if bpp == 2:
                out[y * ww + x] = ((res[0] >> 7) + (res[0] >> 2),
                                   (res[1] >> 7) + (res[1] >> 2),
                                   (res[2] >> 7) + (res[2] >> 2),
                                   (res[3] >> 5) + (res[3] >> 1))
            else:
                out[y * ww + x] = ((res[0] >> 6) + (res[0] >> 1),
                                   (res[1] >> 6) + (res[1] >> 1),
                                   (res[2] >> 6) + (res[2] >> 1),
                                   (res[3] >> 4) + res[3])
    return out


def _unpack_modulations(mod_bits, color, ox, oy, vals, modes, bpp):
    """Fill vals[x][y] / modes[x][y] for one word placed at (ox, oy)."""
    word_mode = color & 1
    if bpp == 2:
        if word_mode:
            if mod_bits & 1:
                # H-only or V-only: selected by the LSB of texel (4,2), bit 20
                if mod_bits & (1 << 20):
                    word_mode = 3   # V-only
                else:
                    word_mode = 2   # H-only
                if mod_bits & (1 << 21):
                    mod_bits |= (1 << 20)
                else:
                    mod_bits &= ~(1 << 20)
            if mod_bits & 2:
                mod_bits |= 1
            else:
                mod_bits &= ~1
            for y in range(4):
                for x in range(8):
                    modes[x + ox][y + oy] = word_mode
                    if ((x ^ y) & 1) == 0:
                        vals[x + ox][y + oy] = mod_bits & 3
                        mod_bits >>= 2
        else:
            for y in range(4):
                for x in range(8):
                    modes[x + ox][y + oy] = 0
                    vals[x + ox][y + oy] = 3 if (mod_bits & 1) else 0
                    mod_bits >>= 1
    else:
        for y in range(4):
            for x in range(4):
                m = mod_bits & 3
                mod_bits >>= 2
                if word_mode:
                    m = (0, 4, 14, 8)[m]    # 14 = 4 + punch-through marker (10)
                else:
                    m = (0, 3, 5, 8)[m]
                vals[x + ox][y + oy] = m
                modes[x + ox][y + oy] = word_mode


def _modulation(vals, modes, x, y, bpp):
    if bpp == 4:
        return vals[x][y]
    mode = modes[x][y]
    if mode == 0 or ((x ^ y) & 1) == 0:
        return _REP[vals[x][y]]
    if mode == 1:
        return (_REP[vals[x][y - 1]] + _REP[vals[x][y + 1]] +
                _REP[vals[x - 1][y]] + _REP[vals[x + 1][y]] + 2) // 4
    if mode == 2:
        return (_REP[vals[x - 1][y]] + _REP[vals[x + 1][y]] + 1) // 2
    return (_REP[vals[x][y - 1]] + _REP[vals[x][y + 1]] + 1) // 2


def _twiddle(xsize, ysize, xpos, ypos):
    min_dim = xsize
    max_val = ypos
    if ysize < xsize:
        min_dim = ysize
        max_val = xpos
    tw = 0
    src = 1
    dst = 1
    shift = 0
    while src < min_dim:
        if ypos & src:
            tw |= dst
        if xpos & src:
            tw |= dst << 1
        src <<= 1
        dst <<= 2
        shift += 1
    max_val >>= shift
    return tw | (max_val << (2 * shift))


def _is_pow2(v):
    return v > 0 and (v & (v - 1)) == 0


def decode_pvrtc(data, w, h, bpp):
    """PVRTC1 -> RGBA8 bytes (row-major, top-down).  bpp is 2 or 4.
    w and h must be powers of two and at least one word in each direction
    (word = 4x4 texels at 4bpp, 8x4 at 2bpp)."""
    if bpp not in (2, 4):
        raise ValueError("bpp must be 2 or 4")
    ww = 8 if bpp == 2 else 4
    wh = 4
    if not _is_pow2(w) or not _is_pow2(h) or w < ww or h < wh:
        raise ValueError("unsupported PVRTC dimensions %dx%d" % (w, h))
    nx = w // ww
    ny = h // wh
    data = bytes(data)
    if len(data) < nx * ny * 8:
        raise ValueError("not enough data")

    words = {}

    def word(ix, iy):
        key = (ix, iy)
        r = words.get(key)
        if r is None:
            off = _twiddle(nx, ny, ix, iy) * 8
            r = (int.from_bytes(data[off:off + 4], "little"),
                 int.from_bytes(data[off + 4:off + 8], "little"))
            words[key] = r
        return r

    out = bytearray(w * h * 4)
    for wy in range(ny):
        for wx in range(nx):
            wx1 = (wx + 1) % nx
            wy1 = (wy + 1) % ny
            P = word(wx, wy)
            Q = word(wx1, wy)
            R = word(wx, wy1)
            S = word(wx1, wy1)
            vals = [[0] * 8 for _ in range(2 * ww)]
            modes = [[0] * 8 for _ in range(2 * ww)]
            _unpack_modulations(P[0], P[1], 0, 0, vals, modes, bpp)
            _unpack_modulations(Q[0], Q[1], ww, 0, vals, modes, bpp)
            _unpack_modulations(R[0], R[1], 0, wh, vals, modes, bpp)
            _unpack_modulations(S[0], S[1], ww, wh, vals, modes, bpp)
            up_a = _interpolate(_color_a(P[1]), _color_a(Q[1]), _color_a(R[1]), _color_a(S[1]), bpp)
            up_b = _interpolate(_color_b(P[1]), _color_b(Q[1]), _color_b(R[1]), _color_b(S[1]), bpp)
            for y in range(wh):
                oy = (wy * wh + wh // 2 + y) % h
                for x in range(ww):
                    mod = _modulation(vals, modes, x + ww // 2, y + wh // 2, bpp)
                    punch = False
                    if mod > 10:
                        punch = True
                        mod -= 10
                    a = up_a[y * ww + x]
                    b = up_b[y * ww + x]
                    r_ = (a[0] * (8 - mod) + b[0] * mod) // 8
                    g_ = (a[1] * (8 - mod) + b[1] * mod) // 8
                    b_ = (a[2] * (8 - mod) + b[2] * mod) // 8
                    if punch:
                        a_ = 0
                    else:
                        a_ = (a[3] * (8 - mod) + b[3] * mod) // 8
                    ox = (wx * ww + ww // 2 + x) % w
                    o = (oy * w + ox) * 4
                    out[o] = r_ & 0xFF
                    out[o + 1] = g_ & 0xFF
                    out[o + 2] = b_ & 0xFF
                    out[o + 3] = a_ & 0xFF
    return bytes(out)
