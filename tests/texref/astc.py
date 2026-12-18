# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Pure-Python reference decoder for ASTC, LDR profile, 2D blocks, written
from the KHR_texture_compression_astc_ldr / Khronos Data Format
specification.  Slow on purpose; intended as a test oracle.

A block is 16 bytes, read as a little-endian 128-bit integer (bit 0 is the
least significant bit of byte 0).
"""

__all__ = [
    "decode_astc", "decode_astc_block", "random_valid_block", "describe_block",
    "bise_bits", "bise_decode", "bise_encode", "select_partition",
    "FOOTPRINTS", "LDR_CEMS", "legal_weight_configs",
]

FOOTPRINTS = ((4, 4), (5, 4), (5, 5), (6, 5), (6, 6), (8, 5), (8, 6), (8, 8),
              (10, 5), (10, 6), (10, 8), (10, 10), (12, 10), (12, 12))

LDR_CEMS = (0, 1, 4, 5, 6, 8, 9, 10, 12, 13)
_HDR_CEMS = (2, 3, 7, 11, 14, 15)

ERROR_COLOR = (255, 0, 255, 255)

# levels -> (kind, bits); kind 0 = bits only, 1 = one trit, 2 = one quint
_QINFO = {
    2: (0, 1), 3: (1, 0), 4: (0, 2), 5: (2, 0), 6: (1, 1), 8: (0, 3),
    10: (2, 1), 12: (1, 2), 16: (0, 4), 20: (2, 2), 24: (1, 3), 32: (0, 5),
    40: (2, 3), 48: (1, 4), 64: (0, 6), 80: (2, 4), 96: (1, 5), 128: (0, 7),
    160: (2, 5), 192: (1, 6), 256: (0, 8),
}
_WEIGHT_LEVELS_LO = (2, 3, 4, 5, 6, 8)
_WEIGHT_LEVELS_HI = (10, 12, 16, 20, 24, 32)
_COLOR_LEVELS_DESC = (256, 192, 160, 128, 96, 80, 64, 48, 40, 32, 24, 20, 16, 12, 10, 8, 6)


# ---------------------------------------------------------------- BISE ----

def _decode_trit_block(T):
    def bit(v, i):
        return (v >> i) & 1
    if ((T >> 2) & 7) == 7:
        C = (((T >> 5) & 7) << 2) | (T & 3)
        t4 = 2
        t3 = 2
    else:
        C = T & 0x1F
        if ((T >> 5) & 3) == 3:
            t4 = 2
            t3 = bit(T, 7)
        else:
            t4 = bit(T, 7)
            t3 = (T >> 5) & 3
    if (C & 3) == 3:
        t2 = 2
        t1 = bit(C, 4)
        t0 = (bit(C, 3) << 1) | (bit(C, 2) & (1 - bit(C, 3)))
    elif ((C >> 2) & 3) == 3:
        t2 = 2
        t1 = 2
        t0 = C & 3
    else:
        t2 = bit(C, 4)
        t1 = (C >> 2) & 3
        t0 = (bit(C, 1) << 1) | (bit(C, 0) & (1 - bit(C, 1)))
    return (t0, t1, t2, t3, t4)


def _decode_quint_block(Q):
    def bit(v, i):
        return (v >> i) & 1
    if ((Q >> 1) & 3) == 3 and ((Q >> 5) & 3) == 0:
        q2 = (bit(Q, 0) << 2) | ((bit(Q, 4) & (1 - bit(Q, 0))) << 1) | (bit(Q, 3) & (1 - bit(Q, 0)))
        q1 = 4
        q0 = 4
    else:
        if ((Q >> 1) & 3) == 3:
            q2 = 4
            C = (((Q >> 3) & 3) << 3) | ((3 - ((Q >> 5) & 3)) << 1) | bit(Q, 0)
        else:
            q2 = (Q >> 5) & 3
            C = Q & 0x1F
        if (C & 7) == 5:
            q1 = 4
            q0 = (C >> 3) & 3
        else:
            q1 = (C >> 3) & 3
            q0 = C & 7
    return (q0, q1, q2)


_TRITS = [_decode_trit_block(T) for T in range(256)]
_QUINTS = [_decode_quint_block(Q) for Q in range(128)]
_TRIT_ENC = {}
for _T in range(255, -1, -1):
    _TRIT_ENC[_TRITS[_T]] = _T          # smallest T wins
_QUINT_ENC = {}
for _Q in range(127, -1, -1):
    _QUINT_ENC[_QUINTS[_Q]] = _Q

_TRIT_TBITS = (2, 2, 1, 2, 1)
_QUINT_QBITS = (3, 2, 2)


def bise_bits(levels, n):
    """Number of bits of a BISE sequence of n values with `levels` levels."""
    kind, bits = _QINFO[levels]
    if kind == 0:
        return n * bits
    if kind == 1:
        return n * bits + (8 * n + 4) // 5
    return n * bits + (7 * n + 2) // 3


def bise_decode(stream, levels, n):
    """Decode n values from the integer `stream` (bit 0 is the first bit).
    Each value is (trit_or_quint << bits) | low_bits."""
    kind, bits = _QINFO[levels]
    total = bise_bits(levels, n)
    stream &= (1 << total) - 1
    mask = (1 << bits) - 1
    out = []
    pos = 0
    if kind == 0:
        for _ in range(n):
            out.append((stream >> pos) & mask)
            pos += bits
        return out
    if kind == 1:
        per, hb, table = 5, _TRIT_TBITS, _TRITS
    else:
        per, hb, table = 3, _QUINT_QBITS, _QUINTS
    for blk in range(0, n, per):
        m = [0] * per
        packed = 0
        sh = 0
        for i in range(per):
            m[i] = (stream >> pos) & mask
            pos += bits
            packed |= ((stream >> pos) & ((1 << hb[i]) - 1)) << sh
            pos += hb[i]
            sh += hb[i]
        hi = table[packed]
        for i in range(per):
            if blk + i < n:
                out.append((hi[i] << bits) | m[i])
    return out


def bise_encode(values, levels):
    """Inverse of bise_decode.  Returns (stream, nbits)."""
    kind, bits = _QINFO[levels]
    n = len(values)
    total = bise_bits(levels, n)
    mask = (1 << bits) - 1
    stream = 0
    pos = 0
    for v in values:
        if v < 0 or v >= levels:
            raise ValueError("value out of range")
    if kind == 0:
        for v in values:
            stream |= v << pos
            pos += bits
        return stream, total
    if kind == 1:
        per, hb, enc = 5, _TRIT_TBITS, _TRIT_ENC
    else:
        per, hb, enc = 3, _QUINT_QBITS, _QUINT_ENC
    for blk in range(0, n, per):
        chunk = list(values[blk:blk + per])
        while len(chunk) < per:
            chunk.append(0)
        packed = enc[tuple(c >> bits for c in chunk)]
        sh = 0
        for i in range(per):
            stream |= (chunk[i] & mask) << pos
            pos += bits
            stream |= ((packed >> sh) & ((1 << hb[i]) - 1)) << pos
            pos += hb[i]
            sh += hb[i]
    if stream >> total:
        raise AssertionError("BISE encoder produced bits past the sequence end")
    return stream, total


# ------------------------------------------------------ unquantization ----

_COLOR_TQ = {
    (1, 1): (204, ()), (1, 2): (93, (278,)), (1, 3): (44, (133, 266)),
    (1, 4): (22, (65, 130, 260)), (1, 5): (11, (32, 64, 129, 258)),
    (1, 6): (5, (16, 32, 64, 128, 257)),
    (2, 1): (113, ()), (2, 2): (54, (268,)), (2, 3): (26, (130, 261)),
    (2, 4): (13, (64, 129, 258)), (2, 5): (6, (32, 64, 128, 257)),
}

_WEIGHT_TQ = {
    (1, 1): (50, ()), (1, 2): (23, (69,)), (1, 3): (11, (33, 66)),
    (2, 1): (28, ()), (2, 2): (13, (66,)),
}


def _replicate(v, bits, to):
    r = 0
    have = 0
    while have < to:
        r = (r << bits) | v
        have += bits
    return r >> (have - to)


def _unquant_color(v, levels):
    kind, bits = _QINFO[levels]
    if kind == 0:
        return _replicate(v, bits, 8)
    d = v >> bits
    m = v & ((1 << bits) - 1)
    C, bm = _COLOR_TQ[(kind, bits)]
    A = 0x1FF if (m & 1) else 0
    B = 0
    for i, mul in enumerate(bm):
        if (m >> (i + 1)) & 1:
            B += mul
    T = d * C + B
    T ^= A
    return (A & 0x80) | (T >> 2)


def _unquant_weight(v, levels):
    kind, bits = _QINFO[levels]
    if kind == 0:
        r = _replicate(v, bits, 6)
    elif bits == 0:
        r = (0, 32, 63)[v] if kind == 1 else (0, 16, 32, 47, 63)[v]
    else:
        d = v >> bits
        m = v & ((1 << bits) - 1)
        C, bm = _WEIGHT_TQ[(kind, bits)]
        A = 0x7F if (m & 1) else 0
        B = 0
        for i, mul in enumerate(bm):
            if (m >> (i + 1)) & 1:
                B += mul
        T = d * C + B
        T ^= A
        r = (A & 0x20) | (T >> 2)
    if r > 32:
        r += 1
    return r


# ---------------------------------------------------------- block mode ----

def _decode_block_mode(mode):
    """11-bit block mode -> (grid_w, grid_h, weight_levels, dual) or None
    for reserved encodings.  Void-extent is NOT handled here."""
    r0 = (mode >> 4) & 1
    hbit = (mode >> 9) & 1
    dual = (mode >> 10) & 1
    a = (mode >> 5) & 3
    if mode & 3:
        r = r0 | ((mode & 3) << 1)
        b = (mode >> 7) & 3
        sel = (mode >> 2) & 3
        if sel == 0:
            gw, gh = b + 4, a + 2
        elif sel == 1:
            gw, gh = b + 8, a + 2
        elif sel == 2:
            gw, gh = a + 2, b + 8
        else:
            b &= 1
            if mode & 0x100:
                gw, gh = b + 2, a + 2
            else:
                gw, gh = a + 2, b + 6
    else:
        if ((mode >> 2) & 3) == 0:
            return None
        r = r0 | (((mode >> 2) & 3) << 1)
        b = (mode >> 9) & 3
        sel = (mode >> 7) & 3
        if sel == 0:
            gw, gh = 12, a + 2
        elif sel == 1:
            gw, gh = a + 2, 12
        elif sel == 2:
            gw, gh = a + 6, b + 6
            dual = 0
            hbit = 0
        else:
            s2 = (mode >> 5) & 3
            if s2 == 0:
                gw, gh = 6, 10
            elif s2 == 1:
                gw, gh = 10, 6
            else:
                return None
    if r < 2:
        return None
    levels = (_WEIGHT_LEVELS_HI if hbit else _WEIGHT_LEVELS_LO)[r - 2]
    return (gw, gh, levels, bool(dual))


def _color_levels_for(nints, cbits):
    """Largest colour quantization level whose BISE size fits, or None."""
    if cbits <= 0:
        return None
    for lv in _COLOR_LEVELS_DESC:
        if bise_bits(lv, nints) <= cbits:
            return lv
    return None


# ----------------------------------------------------------- partition ----

def _hash52(p):
    M = 0xFFFFFFFF
    p &= M
    p ^= p >> 15
    p = (p - (p << 17)) & M
    p = (p + (p << 7)) & M
    p = (p + (p << 4)) & M
    p ^= p >> 5
    p = (p + (p << 16)) & M
    p ^= p >> 7
    p ^= p >> 3
    p ^= (p << 6) & M
    p ^= p >> 17
    return p


def select_partition(seed, x, y, z, partition_count, small_block):
    """Partition index of texel (x,y,z) as defined by the ASTC spec."""
    if partition_count == 1:
        return 0
    if small_block:
        x <<= 1
        y <<= 1
        z <<= 1
    seed += (partition_count - 1) * 1024
    rnum = _hash52(seed)
    s1 = rnum & 0xF
    s2 = (rnum >> 4) & 0xF
    s3 = (rnum >> 8) & 0xF
    s4 = (rnum >> 12) & 0xF
    s5 = (rnum >> 16) & 0xF
    s6 = (rnum >> 20) & 0xF
    s7 = (rnum >> 24) & 0xF
    s8 = (rnum >> 28) & 0xF
    s9 = (rnum >> 18) & 0xF
    s10 = (rnum >> 22) & 0xF
    s11 = (rnum >> 26) & 0xF
    s12 = ((rnum >> 30) | (rnum << 2)) & 0xF
    s1 *= s1
    s2 *= s2
    s3 *= s3
    s4 *= s4
    s5 *= s5
    s6 *= s6
    s7 *= s7
    s8 *= s8
    s9 *= s9
    s10 *= s10
    s11 *= s11
    s12 *= s12
    if seed & 1:
        sh1 = 4 if (seed & 2) else 5
        sh2 = 6 if partition_count == 3 else 5
    else:
        sh1 = 6 if partition_count == 3 else 5
        sh2 = 4 if (seed & 2) else 5
    sh3 = sh1 if (seed & 0x10) else sh2
    s1 >>= sh1
    s2 >>= sh2
    s3 >>= sh1
    s4 >>= sh2
    s5 >>= sh1
    s6 >>= sh2
    s7 >>= sh1
    s8 >>= sh2
    s9 >>= sh3
    s10 >>= sh3
    s11 >>= sh3
    s12 >>= sh3
    a = (s1 * x + s2 * y + s11 * z + (rnum >> 14)) & 0x3F
    b = (s3 * x + s4 * y + s12 * z + (rnum >> 10)) & 0x3F
    c = (s5 * x + s6 * y + s9 * z + (rnum >> 6)) & 0x3F
    d = (s7 * x + s8 * y + s10 * z + (rnum >> 2)) & 0x3F
    if partition_count < 4:
        d = 0
    if partition_count < 3:
        c = 0
    if a >= b and a >= c and a >= d:
        return 0
    if b >= c and b >= d:
        return 1
    if c >= d:
        return 2
    return 3


# ------------------------------------------------------------ endpoints ----

def _bts(a, b):
    """bit_transfer_signed(a, b) -> (a, b)"""
    b >>= 1
    b |= a & 0x80
    a >>= 1
    a &= 0x3F
    if a & 0x20:
        a -= 0x40
    return a, b


def _blue_contract(r, g, b, a):
    return ((r + b) >> 1, (g + b) >> 1, b, a)


def _clamp8(c):
    return tuple(0 if v < 0 else (255 if v > 255 else v) for v in c)


def _decode_endpoints(cem, v):
    if cem == 0:
        e0 = (v[0], v[0], v[0], 255)
        e1 = (v[1], v[1], v[1], 255)
    elif cem == 1:
        l0 = (v[0] >> 2) | (v[1] & 0xC0)
        l1 = l0 + (v[1] & 0x3F)
        if l1 > 255:
            l1 = 255
        e0 = (l0, l0, l0, 255)
        e1 = (l1, l1, l1, 255)
    elif cem == 4:
        e0 = (v[0], v[0], v[0], v[2])
        e1 = (v[1], v[1], v[1], v[3])
    elif cem == 5:
        v1, v0 = _bts(v[1], v[0])
        v3, v2 = _bts(v[3], v[2])
        e0 = (v0, v0, v0, v2)
        e1 = (v0 + v1, v0 + v1, v0 + v1, v2 + v3)
    elif cem == 6:
        e0 = ((v[0] * v[3]) >> 8, (v[1] * v[3]) >> 8, (v[2] * v[3]) >> 8, 255)
        e1 = (v[0], v[1], v[2], 255)
    elif cem == 8:
        if v[1] + v[3] + v[5] >= v[0] + v[2] + v[4]:
            e0 = (v[0], v[2], v[4], 255)
            e1 = (v[1], v[3], v[5], 255)
        else:
            e0 = _blue_contract(v[1], v[3], v[5], 255)
            e1 = _blue_contract(v[0], v[2], v[4], 255)
    elif cem == 9:
        v1, v0 = _bts(v[1], v[0])
        v3, v2 = _bts(v[3], v[2])
        v5, v4 = _bts(v[5], v[4])
        if v1 + v3 + v5 >= 0:
            e0 = (v0, v2, v4, 255)
            e1 = (v0 + v1, v2 + v3, v4 + v5, 255)
        else:
            e0 = _blue_contract(v0 + v1, v2 + v3, v4 + v5, 255)
            e1 = _blue_contract(v0, v2, v4, 255)
    elif cem == 10:
        e0 = ((v[0] * v[3]) >> 8, (v[1] * v[3]) >> 8, (v[2] * v[3]) >> 8, v[4])
        e1 = (v[0], v[1], v[2], v[5])
    elif cem == 12:
        if v[1] + v[3] + v[5] >= v[0] + v[2] + v[4]:
            e0 = (v[0], v[2], v[4], v[6])
            e1 = (v[1], v[3], v[5], v[7])
        else:
            e0 = _blue_contract(v[1], v[3], v[5], v[7])
            e1 = _blue_contract(v[0], v[2], v[4], v[6])
    elif cem == 13:
        v1, v0 = _bts(v[1], v[0])
        v3, v2 = _bts(v[3], v[2])
        v5, v4 = _bts(v[5], v[4])
        v7, v6 = _bts(v[7], v[6])
        if v1 + v3 + v5 >= 0:
            e0 = (v0, v2, v4, v6)
            e1 = (v0 + v1, v2 + v3, v4 + v5, v6 + v7)
        else:
            e0 = _blue_contract(v0 + v1, v2 + v3, v4 + v5, v6 + v7)
            e1 = _blue_contract(v0, v2, v4, v6)
    else:
        raise ValueError("not an LDR endpoint mode: %d" % cem)
    return _clamp8(e0), _clamp8(e1)


# -------------------------------------------------------------- parsing ----

def _parse(block16, bw, bh):
    """Parse the header fields.  Returns a dict; d['error'] tells whether the
    block is an error block (d['reason'] says why)."""
    v = int.from_bytes(bytes(block16[:16]), "little")
    mode = v & 0x7FF
    d = {"error": False, "reason": "", "void_extent": False, "mode": mode,
         "grid_w": 0, "grid_h": 0, "weight_levels": 0, "dual_plane": False,
         "partitions": 0, "cems": [], "cem_same": True, "color_levels": 0,
         "ccs": 0, "partition_seed": 0, "_v": v}

    def err(reason):
        d["error"] = True
        d["reason"] = reason
        return d

    if (mode & 0x1FF) == 0x1FC:
        d["void_extent"] = True
        d["hdr"] = bool((v >> 9) & 1)
        if d["hdr"]:
            return err("HDR void-extent")
        if ((v >> 10) & 3) != 3:
            return err("void-extent reserved bits")
        s0 = (v >> 12) & 0x1FFF
        s1 = (v >> 25) & 0x1FFF
        t0 = (v >> 38) & 0x1FFF
        t1 = (v >> 51) & 0x1FFF
        d["extent"] = (s0, s1, t0, t1)
        all_ones = (s0 == 0x1FFF and s1 == 0x1FFF and t0 == 0x1FFF and t1 == 0x1FFF)
        if not all_ones and (s0 >= s1 or t0 >= t1):
            return err("void-extent coordinates")
        d["color16"] = tuple((v >> (64 + 16 * i)) & 0xFFFF for i in range(4))
        return d

    bm = _decode_block_mode(mode)
    if bm is None:
        return err("reserved block mode")
    gw, gh, wlevels, dual = bm
    d["grid_w"] = gw
    d["grid_h"] = gh
    d["weight_levels"] = wlevels
    d["dual_plane"] = dual
    if gw > bw or gh > bh:
        return err("weight grid larger than block")
    nweights = gw * gh * (2 if dual else 1)
    if nweights > 64:
        return err("too many weights")
    wbits = bise_bits(wlevels, nweights)
    d["weight_bits"] = wbits
    if wbits < 24 or wbits > 96:
        return err("weight bits out of range")
    parts = ((v >> 11) & 3) + 1
    d["partitions"] = parts
    if dual and parts == 4:
        return err("dual plane with 4 partitions")
    extra = 0
    if parts == 1:
        cems = [(v >> 13) & 15]
        cstart = 17
    else:
        d["partition_seed"] = (v >> 13) & 0x3FF
        cem6 = (v >> 23) & 0x3F
        cstart = 29
        if (cem6 & 3) == 0:
            cems = [cem6 >> 2] * parts
        else:
            d["cem_same"] = False
            extra = 3 * parts - 4
            pos = 128 - wbits - extra
            enc = cem6 | (((v >> pos) & ((1 << extra) - 1)) << 6)
            base = (cem6 & 3) - 1
            cems = []
            for i in range(parts):
                c = (enc >> (2 + i)) & 1
                m = (enc >> (2 + parts + 2 * i)) & 3
                cems.append(((base + c) << 2) | m)
    d["cems"] = cems
    below = 128 - wbits - extra
    if dual:
        below -= 2
        d["ccs"] = (v >> below) & 3
    cbits = below - cstart
    nints = sum(2 * ((c >> 2) + 1) for c in cems)
    d["color_ints"] = nints
    d["color_bits"] = cbits
    d["_cstart"] = cstart
    if nints > 18:
        return err("too many colour values")
    clevels = _color_levels_for(nints, cbits)
    if clevels is None:
        return err("not enough bits for colour endpoints")
    d["color_levels"] = clevels
    for c in cems:
        if c in _HDR_CEMS:
            return err("HDR endpoint mode")
    return d


def describe_block(block16, bw, bh):
    """Parsed header fields of a block, for coverage statistics.
    Keys: error, reason, void_extent, mode, grid_w, grid_h, weight_levels,
    dual_plane, partitions, cems, cem_same, color_levels, ccs,
    partition_seed (plus a few extras)."""
    d = _parse(block16, bw, bh)
    return {k: val for k, val in d.items() if not k.startswith("_")}


def _reverse128(v):
    return int(format(v, "0128b")[::-1], 2)


def decode_astc_block(block16, bw, bh, srgb=False):
    """Decode one block to a list of bw*bh (r,g,b,a) tuples (row-major), or
    None when the block is an error block."""
    if (bw, bh) not in FOOTPRINTS:
        raise ValueError("unsupported footprint %dx%d" % (bw, bh))
    if len(block16) < 16:
        raise ValueError("block must be 16 bytes")
    d = _parse(block16, bw, bh)
    if d["error"]:
        return None
    if d["void_extent"]:
        c = tuple(x >> 8 for x in d["color16"])
        return [c] * (bw * bh)

    v = d["_v"]
    gw = d["grid_w"]
    gh = d["grid_h"]
    dual = d["dual_plane"]
    parts = d["partitions"]
    cems = d["cems"]
    clevels = d["color_levels"]

    # colour endpoints
    raw = bise_decode(v >> d["_cstart"], clevels, d["color_ints"])
    cvals = [_unquant_color(x, clevels) for x in raw]
    endpoints = []
    pos = 0
    for c in cems:
        n = 2 * ((c >> 2) + 1)
        endpoints.append(_decode_endpoints(c, cvals[pos:pos + n]))
        pos += n

    # weights
    planes = 2 if dual else 1
    nweights = gw * gh * planes
    wraw = bise_decode(_reverse128(v), d["weight_levels"], nweights)
    wts = [_unquant_weight(x, d["weight_levels"]) for x in wraw]

    ds = (1024 + bw // 2) // (bw - 1)
    dt = (1024 + bh // 2) // (bh - 1)
    small = (bw * bh) < 31
    seed = d["partition_seed"]
    ccs = d["ccs"]
    out = []
    for t in range(bh):
        ct = dt * t
        gt = (ct * (gh - 1) + 32) >> 6
        jt = gt >> 4
        ft = gt & 0xF
        for s in range(bw):
            cs = ds * s
            gs = (cs * (gw - 1) + 32) >> 6
            js = gs >> 4
            fs = gs & 0xF
            v0 = js + jt * gw
            w11 = (fs * ft + 8) >> 4
            w10 = ft - w11
            w01 = fs - w11
            w00 = 16 - fs - ft + w11
            wpl = []
            for p in range(planes):
                def W(idx):
                    k = idx * planes + p
                    return wts[k] if k < nweights else 0
                wpl.append((W(v0) * w00 + W(v0 + 1) * w01 +
                            W(v0 + gw) * w10 + W(v0 + gw + 1) * w11 + 8) >> 4)
            part = select_partition(seed, s, t, 0, parts, small) if parts > 1 else 0
            e0, e1 = endpoints[part]
            px = []
            for ch in range(4):
                w = wpl[1] if (dual and ch == ccs) else wpl[0]
                c0 = e0[ch]
                c1 = e1[ch]
                if srgb and ch < 3:
                    c0 = (c0 << 8) | 0x80
                    c1 = (c1 << 8) | 0x80
                else:
                    c0 = (c0 << 8) | c0
                    c1 = (c1 << 8) | c1
                c = (c0 * (64 - w) + c1 * w + 32) >> 6
                px.append(c >> 8)
            out.append(tuple(px))
    return out


def decode_astc(data, w, h, bw, bh, srgb=False):
    """ASTC LDR 2D -> RGBA8 bytes (row-major, top-down).  Error blocks decode
    to opaque magenta."""
    if (bw, bh) not in FOOTPRINTS:
        raise ValueError("unsupported footprint %dx%d" % (bw, bh))
    if w <= 0 or h <= 0:
        raise ValueError("bad dimensions")
    data = bytes(data)
    nx = (w + bw - 1) // bw
    ny = (h + bh - 1) // bh
    if len(data) < nx * ny * 16:
        raise ValueError("not enough data")
    out = bytearray(w * h * 4)
    err = [ERROR_COLOR] * (bw * bh)
    for j in range(ny):
        for i in range(nx):
            off = (j * nx + i) * 16
            px = decode_astc_block(data[off:off + 16], bw, bh, srgb)
            if px is None:
                px = err
            for y in range(bh):
                yy = j * bh + y
                if yy >= h:
                    break
                for x in range(bw):
                    xx = i * bw + x
                    if xx >= w:
                        break
                    o = (yy * w + xx) * 4
                    out[o:o + 4] = bytes(px[y * bw + x])
    return bytes(out)


# ------------------------------------------------- random valid blocks ----

_LEGAL_CACHE = {}


def legal_weight_configs(bw, bh):
    """dict {(grid_w, grid_h, weight_levels, dual): [block mode ints]} of all
    block modes that are legal for the footprint."""
    key = (bw, bh)
    r = _LEGAL_CACHE.get(key)
    if r is not None:
        return r
    r = {}
    for mode in range(2048):
        if (mode & 0x1FF) == 0x1FC:
            continue
        bm = _decode_block_mode(mode)
        if bm is None:
            continue
        gw, gh, lv, dual = bm
        if gw > bw or gh > bh:
            continue
        n = gw * gh * (2 if dual else 1)
        if n > 64:
            continue
        wb = bise_bits(lv, n)
        if wb < 24 or wb > 96:
            continue
        r.setdefault(bm, []).append(mode)
    _LEGAL_CACHE[key] = r
    return r


def _feasible(wbits, dual, parts, cems, mixed):
    extra = (3 * parts - 4) if (parts > 1 and mixed) else 0
    cstart = 17 if parts == 1 else 29
    cbits = 128 - wbits - extra - (2 if dual else 0) - cstart
    nints = sum(2 * ((c >> 2) + 1) for c in cems)
    if nints > 18:
        return False
    return _color_levels_for(nints, cbits) is not None


def random_valid_block(rng, bw, bh):
    """Build a random VALID LDR block for the footprint (never an error
    block).  Header fields are chosen in a structured way; everything else is
    random bits."""
    if (bw, bh) not in FOOTPRINTS:
        raise ValueError("unsupported footprint %dx%d" % (bw, bh))
    for _ in range(1000):
        v = rng.getrandbits(128)
        if rng.random() < 0.06:
            v &= ~0xFFF
            v |= 0x1FC | (3 << 10)
            v &= ~(((1 << 52) - 1) << 12)
            if rng.random() < 0.5:
                v |= ((1 << 52) - 1) << 12
            else:
                s0 = rng.randrange(0, 0x1FFF)
                s1 = rng.randrange(s0 + 1, 0x2000)
                t0 = rng.randrange(0, 0x1FFF)
                t1 = rng.randrange(t0 + 1, 0x2000)
                v |= (s0 << 12) | (s1 << 25) | (t0 << 38) | (t1 << 51)
        else:
            cfgs = legal_weight_configs(bw, bh)
            keys = sorted(cfgs.keys())
            cfg = keys[rng.randrange(len(keys))]
            gw, gh, lv, dual = cfg
            mode = rng.choice(cfgs[cfg])
            wbits = bise_bits(lv, gw * gh * (2 if dual else 1))
            choice = None
            for _try in range(60):
                parts = rng.randrange(1, 4 if dual else 5)
                if parts == 1:
                    cems = [rng.choice(LDR_CEMS)]
                    mixed = False
                elif rng.random() < 0.5:
                    cems = [rng.choice(LDR_CEMS)] * parts
                    mixed = False
                else:
                    mixed = True
                    base = rng.randrange(3)
                    cems = []
                    for _i in range(parts):
                        cls = base + rng.randrange(2)
                        cems.append(rng.choice([c for c in LDR_CEMS if (c >> 2) == cls]))
                if _feasible(wbits, dual, parts, cems, mixed):
                    choice = (parts, cems, mixed, base if mixed else 0)
                    break
            if choice is None:
                choice = (1, [0], False, 0)     # always fits
            parts, cems, mixed, base = choice
            v &= ~0x1FFF
            v |= mode | ((parts - 1) << 11)
            if parts == 1:
                v &= ~(0xF << 13)
                v |= cems[0] << 13
            else:
                v &= ~(0x3F << 23)
                if not mixed:
                    v |= (cems[0] << 2) << 23
                else:
                    enc = base + 1
                    for i in range(parts):
                        enc |= ((cems[i] >> 2) - base) << (2 + i)
                        enc |= (cems[i] & 3) << (2 + parts + 2 * i)
                    extra = 3 * parts - 4
                    pos = 128 - wbits - extra
                    v |= (enc & 0x3F) << 23
                    v &= ~(((1 << extra) - 1) << pos)
                    v |= (enc >> 6) << pos
        block = v.to_bytes(16, "little")
        if decode_astc_block(block, bw, bh) is not None:
            return block
    raise AssertionError("random_valid_block: could not build a valid block")
