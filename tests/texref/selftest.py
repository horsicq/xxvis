# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Self-test of the reference decoders.  Only checks that can be derived from
the specifications by hand (plus internal consistency and robustness); it
does NOT compare against any external decoder or conformance vectors.
Exit code 0 on success."""

import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import astc    # noqa: E402
import etc     # noqa: E402
import pvrtc   # noqa: E402

_fails = []
_count = 0


def check(name, cond, detail=""):
    global _count
    _count += 1
    if not cond:
        _fails.append(name)
        print("FAIL: %s %s" % (name, detail))


def eq(name, got, want):
    check(name, got == want, "got %r want %r" % (got, want))


def px(img, w, x, y):
    o = (y * w + x) * 4
    return tuple(img[o:o + 4])


# ------------------------------------------------------------------ ETC ----

def etc_pack(fields):
    """fields: list of (shift, width, value) -> 8 bytes big-endian."""
    v = 0
    for sh, wd, val in fields:
        assert 0 <= val < (1 << wd)
        v |= val << sh
    return v.to_bytes(8, "big")


def etc_indices(idx_fn):
    """idx_fn(x, y) -> 0..3 ; returns the low 32 bits."""
    v = 0
    for x in range(4):
        for y in range(4):
            k = x * 4 + y
            i = idx_fn(x, y)
            v |= ((i >> 1) & 1) << (16 + k)
            v |= (i & 1) << k
    return v


def find_free(base_v, free_bits, want_mode, punch=False):
    for combo in range(1 << len(free_bits)):
        v = base_v
        for i, b in enumerate(free_bits):
            if (combo >> i) & 1:
                v |= 1 << b
        blk = v.to_bytes(8, "big")
        if etc.etc2_block_mode(blk, punch) == want_mode:
            return blk
    raise AssertionError("no free-bit combination gives mode " + want_mode)


def make_t(r1, g1, b1, r2, g2, b2, dist, idx_fn, opaque=1, punch=False):
    v = ((r1 >> 2) << 59) | ((r1 & 3) << 56) | (g1 << 52) | (b1 << 48)
    v |= (r2 << 44) | (g2 << 40) | (b2 << 36)
    v |= ((dist >> 1) << 34) | (opaque << 33) | ((dist & 1) << 32)
    v |= etc_indices(idx_fn)
    return find_free(v, [63, 62, 61, 58], "T", punch)


def make_h(r1, g1, b1, r2, g2, b2, da, db, idx_fn, opaque=1, punch=False):
    v = (r1 << 59) | ((g1 >> 1) << 56) | ((g1 & 1) << 52) | ((b1 >> 3) << 51) | ((b1 & 7) << 47)
    v |= (r2 << 43) | (g2 << 39) | (b2 << 35) | (da << 34) | (opaque << 33) | (db << 32)
    v |= etc_indices(idx_fn)
    return find_free(v, [63, 55, 54, 53, 50], "H", punch)


def make_planar(ro, go, bo, rh, gh, bh, rv, gv, bv, opaque=1, punch=False):
    v = (ro << 57) | ((go >> 6) << 56) | ((go & 63) << 49) | ((bo >> 5) << 48)
    v |= (((bo >> 3) & 3) << 43) | ((bo & 7) << 39) | ((rh >> 1) << 34) | (opaque << 33) | ((rh & 1) << 32)
    v |= (gh << 25) | (bh << 19) | (rv << 13) | (gv << 6) | bv
    return find_free(v, [63, 55, 47, 46, 45, 42], "planar", punch)


def test_etc():
    # ETC1 individual, solid: base 0xA*17 = 170, table 0, index 0 -> +2
    blk = etc_pack([(60, 4, 10), (56, 4, 10), (52, 4, 5), (48, 4, 5), (44, 4, 0), (40, 4, 0)])
    img = etc.decode_etc1(blk, 4, 4)
    eq("etc1 solid individual", set(px(img, 4, x, y) for x in range(4) for y in range(4)),
       {(172, 87, 2, 255)})
    check("etc1 valid individual", etc.is_etc1_valid_block(blk))

    # modifier table 7, all four indices in column order; flip = 0
    idx = lambda x, y: y            # noqa: E731
    v = int.from_bytes(etc_pack([(60, 4, 8), (56, 4, 8), (52, 4, 8), (48, 4, 8), (44, 4, 8), (40, 4, 8),
                                 (37, 3, 7), (34, 3, 1)]), "big") | etc_indices(idx)
    img = etc.decode_etc1(v.to_bytes(8, "big"), 4, 4)
    # base 136; table 7: +47, +183, -47, -183 ; table 1: +5, +17, -5, -17
    eq("etc1 table7 col0", [px(img, 4, 0, y)[0] for y in range(4)], [183, 255, 89, 0])
    eq("etc1 table1 col3", [px(img, 4, 3, y)[0] for y in range(4)], [141, 153, 131, 119])
    eq("etc1 table7 col1", [px(img, 4, 1, y)[0] for y in range(4)], [183, 255, 89, 0])
    # flip = 1: subblock 2 is the bottom half
    img = etc.decode_etc1((v | (1 << 32)).to_bytes(8, "big"), 4, 4)
    eq("etc1 flip", [px(img, 4, 3, y)[0] for y in range(4)], [183, 255, 131, 119])

    # differential: R=20 dR=-2 -> 18 ; expand5(20)=165, expand5(18)=148
    blk = etc_pack([(59, 5, 20), (56, 3, 6), (51, 5, 0), (48, 3, 3), (43, 5, 31), (40, 3, 0), (33, 1, 1)])
    img = etc.decode_etc1(blk, 4, 4)
    eq("etc1 diff left", px(img, 4, 0, 0), (167, 2, 255, 255))
    eq("etc1 diff right", px(img, 4, 2, 0), (150, 26, 255, 255))
    check("etc1 valid diff", etc.is_etc1_valid_block(blk))
    eq("etc2 same as etc1 when no overflow", etc.decode_etc2_rgb(blk, 4, 4), img)
    eq("etc2 mode diff", etc.etc2_block_mode(blk), "differential")
    # overflow -> invalid for ETC1
    blk = etc_pack([(59, 5, 0), (56, 3, 7), (33, 1, 1)])
    check("etc1 invalid overflow", not etc.is_etc1_valid_block(blk))
    eq("etc2 overflow R is T", etc.etc2_block_mode(blk), "T")
    etc.decode_etc1(blk, 4, 4)

    # cropping / raster order of blocks: 5x5 image = 2x2 blocks
    def solid(c4):
        return etc_pack([(60, 4, c4), (56, 4, c4), (52, 4, c4), (48, 4, c4), (44, 4, c4), (40, 4, c4)])
    img = etc.decode_etc1(solid(1) + solid(2) + solid(3) + solid(4), 5, 5)
    eq("etc1 size", len(img), 100)
    eq("etc1 block order", [px(img, 5, 0, 0)[0], px(img, 5, 4, 0)[0], px(img, 5, 0, 4)[0], px(img, 5, 4, 4)[0]],
       [19, 36, 53, 70])

    # ETC2 T mode: paints = c1, c2+d, c2, c2-d
    blk = make_t(0xF, 0x0, 0x8, 0x4, 0x8, 0xC, 5, lambda x, y: y)
    img = etc.decode_etc2_rgb(blk, 4, 4)
    eq("etc2 T paints", [px(img, 4, 2, y) for y in range(4)],
       [(255, 0, 136, 255), (68 + 32, 136 + 32, 204 + 32, 255), (68, 136, 204, 255),
        (68 - 32, 136 - 32, 204 - 32, 255)])
    # ETC2 H mode: paints = c1+d, c1-d, c2+d, c2-d ; d index = da:db:(c1>=c2)
    blk = make_h(0x8, 0x9, 0xA, 0x2, 0x3, 0x4, 0, 1, lambda x, y: y)
    img = etc.decode_etc2_rgb(blk, 4, 4)
    d = (3, 6, 11, 16, 23, 32, 41, 64)[0b011]      # c1 >= c2 -> lsb 1
    eq("etc2 H paints", [px(img, 4, 1, y) for y in range(4)],
       [(136 + d, 153 + d, 170 + d, 255), (136 - d, 153 - d, 170 - d, 255),
        (34 + d, 51 + d, 68 + d, 255), (34 - d, 51 - d, 68 - d, 255)])
    blk = make_h(0x2, 0x3, 0x4, 0x8, 0x9, 0xA, 0, 1, lambda x, y: y)
    img = etc.decode_etc2_rgb(blk, 4, 4)
    d = (3, 6, 11, 16, 23, 32, 41, 64)[0b010]
    eq("etc2 H paints (c1<c2)", px(img, 4, 0, 0), (34 + d, 51 + d, 68 + d, 255))

    # ETC2 planar gradient
    ro, go, bo, rh, gh, bh, rv, gv, bv = 10, 20, 30, 50, 100, 60, 5, 127, 0
    blk = make_planar(ro, go, bo, rh, gh, bh, rv, gv, bv)
    img = etc.decode_etc2_rgb(blk, 4, 4)
    e6 = lambda c: (c << 2) | (c >> 4)      # noqa: E731
    e7 = lambda c: (c << 1) | (c >> 6)      # noqa: E731
    O = (e6(ro), e7(go), e6(bo))
    H = (e6(rh), e7(gh), e6(bh))
    V = (e6(rv), e7(gv), e6(bv))
    ok = True
    for y in range(4):
        for x in range(4):
            want = tuple(min(255, max(0, (x * (H[i] - O[i]) + y * (V[i] - O[i]) + 4 * O[i] + 2) >> 2))
                         for i in range(3)) + (255,)
            ok = ok and px(img, 4, x, y) == want
    check("etc2 planar gradient", ok)
    eq("etc2 planar origin", px(img, 4, 0, 0), O + (255,))
    blk = make_planar(33, 77, 12, 33, 77, 12, 33, 77, 12)
    img = etc.decode_etc2_rgb(blk, 4, 4)
    eq("etc2 planar flat", set(px(img, 4, x, y) for x in range(4) for y in range(4)),
       {(e6(33), e7(77), e6(12), 255)})

    # punchthrough: differential, opaque=0: index 2 transparent, 0 -> +0
    v = int.from_bytes(etc_pack([(59, 5, 16), (51, 5, 16), (43, 5, 16), (37, 3, 2), (34, 3, 2)]), "big")
    v |= etc_indices(lambda x, y: y)
    img = etc.decode_etc2_rgba1(v.to_bytes(8, "big"), 4, 4)
    eq("a1 non-opaque", [px(img, 4, 0, y) for y in range(4)],
       [(132, 132, 132, 255), (161, 161, 161, 255), (0, 0, 0, 0), (103, 103, 103, 255)])
    img = etc.decode_etc2_rgba1((v | (1 << 33)).to_bytes(8, "big"), 4, 4)
    eq("a1 opaque", [px(img, 4, 0, y) for y in range(4)],
       [(141, 141, 141, 255), (161, 161, 161, 255), (123, 123, 123, 255), (103, 103, 103, 255)])
    blk = make_t(0xF, 0x0, 0x8, 0x4, 0x8, 0xC, 5, lambda x, y: y, opaque=0, punch=True)
    img = etc.decode_etc2_rgba1(blk, 4, 4)
    eq("a1 T transparent", [px(img, 4, 0, y)[3] for y in range(4)], [255, 255, 0, 255])
    blk = make_planar(10, 20, 30, 50, 100, 60, 5, 127, 0, opaque=0, punch=True)
    img = etc.decode_etc2_rgba1(blk, 4, 4)
    eq("a1 planar opaque", set(px(img, 4, x, y)[3] for x in range(4) for y in range(4)), {255})

    # EAC alpha: base 100, multiplier 2, table 0 ; pixel k (column-major) has index k % 8
    bits = 0
    for k in range(16):
        bits |= (k % 8) << (45 - 3 * k)
    ablk = bytes([100, 0x20]) + bits.to_bytes(6, "big")
    img = etc.decode_etc2_rgba8(ablk + solid(5), 4, 4)
    tab0 = (-3, -6, -9, -15, 2, 5, 8, 14)
    eq("eac alpha", [px(img, 4, k // 4, k % 4)[3] for k in range(16)], [100 + 2 * tab0[k % 8] for k in range(16)])
    eq("rgba8 rgb", px(img, 4, 3, 3)[:3], (87, 87, 87))
    ablk = bytes([250, 0xF0]) + bits.to_bytes(6, "big")
    img = etc.decode_etc2_rgba8(ablk + solid(5), 4, 4)
    eq("eac alpha clamp", [px(img, 4, 0, y)[3] for y in range(4)], [205, 160, 115, 25])
    eq("eac alpha clamp hi", px(img, 4, 1, 3)[3], 255)

    # EAC R11
    rblk = bytes([128, 0x10]) + bits.to_bytes(6, "big")
    r = etc.decode_eac_r11(rblk, 4, 4, False)
    eq("r11 unsigned", [r[(k % 4) * 4 + k // 4] for k in range(8)], [128 * 8 + 4 + 8 * m for m in tab0])
    rblk = bytes([128, 0x0D]) + bits.to_bytes(6, "big")       # multiplier 0, table 13
    r = etc.decode_eac_r11(rblk, 4, 4, False)
    tab13 = (-1, -2, -3, -10, 0, 1, 2, 9)
    eq("r11 unsigned mult0", [r[(k % 4) * 4 + k // 4] for k in range(8)], [1028 + m for m in tab13])
    r = etc.decode_eac_r11(bytes([255, 0xF0]) + bits.to_bytes(6, "big"), 4, 4, False)
    eq("r11 clamp", (min(r), max(r)), (2044 - 15 * 15 * 8, 2047))
    r = etc.decode_eac_r11(bytes([0x80, 0x10]) + bits.to_bytes(6, "big"), 4, 4, True)
    eq("r11 signed -128", [r[(k % 4) * 4 + k // 4] for k in range(8)],
       [max(-1023, -127 * 8 + 8 * m) for m in tab0])
    r = etc.decode_eac_r11(bytes([0x10, 0x0D]) + bits.to_bytes(6, "big"), 4, 4, True)
    eq("r11 signed mult0", [r[(k % 4) * 4 + k // 4] for k in range(8)], [128 + m for m in tab13])
    r = etc.decode_eac_r11(bytes([0x7F, 0xF0]) + bits.to_bytes(6, "big"), 4, 4, True)
    eq("r11 signed clamp hi", max(r), 1023)
    rg = etc.decode_eac_rg11(bytes([10, 0x10]) + bytes(6) + bytes([20, 0x10]) + bytes(6), 3, 2, False)
    eq("rg11", (len(rg), rg[0]), (6, (10 * 8 + 4 - 24, 20 * 8 + 4 - 24)))


# ----------------------------------------------------------------- ASTC ----

def astc_block(fields):
    v = 0
    for sh, val in fields:
        v |= val << sh
    return v.to_bytes(16, "little")


def rev_bits(stream, n):
    """Place an n-bit weight stream at the top of the block, bit-reversed."""
    v = 0
    for i in range(n):
        if (stream >> i) & 1:
            v |= 1 << (127 - i)
    return v


def test_astc():
    # --- BISE tables: every trit / quint tuple must be reachable
    eq("trit table covers 243", len(set(astc._TRITS)), 243)
    eq("quint table covers 125", len(set(astc._QUINTS)), 125)
    check("trit range", all(0 <= t <= 2 for tt in astc._TRITS for t in tt))
    check("quint range", all(0 <= q <= 4 for qq in astc._QUINTS for q in qq))
    rng = random.Random(1)
    ok = True
    for lv in sorted(astc._QINFO):
        for n in list(range(1, 20)) + [32, 64]:
            vals = [rng.randrange(lv) for _ in range(n)]
            stream, nb = astc.bise_encode(vals, lv)
            if nb != astc.bise_bits(lv, n) or astc.bise_decode(stream, lv, n) != vals:
                ok = False
            # bits beyond the sequence must be ignored
            if astc.bise_decode(stream | (rng.getrandbits(40) << nb), lv, n) != vals:
                ok = False
    check("BISE round trip", ok)
    eq("bise bits", (astc.bise_bits(6, 5), astc.bise_bits(6, 1), astc.bise_bits(10, 3), astc.bise_bits(10, 4),
                     astc.bise_bits(256, 18), astc.bise_bits(3, 64)),
       (13, 3, 10, 14, 144, 103))

    # --- unquantization tables: known properties
    want_w = {
        2: [0, 64], 3: [0, 32, 64], 4: [0, 21, 43, 64], 5: [0, 16, 32, 48, 64],
        6: [0, 12, 25, 39, 52, 64], 8: [0, 9, 18, 27, 37, 46, 55, 64],
        10: [0, 7, 14, 21, 28, 36, 43, 50, 57, 64],
        12: [0, 5, 11, 17, 23, 28, 36, 41, 47, 53, 59, 64],
    }
    for lv, want in want_w.items():
        eq("weight unquant set %d" % lv, sorted(astc._unquant_weight(i, lv) for i in range(lv)), want)
    for lv in (16, 20, 24, 32):
        s = sorted(astc._unquant_weight(i, lv) for i in range(lv))
        check("weight unquant %d" % lv, len(set(s)) == lv and s[0] == 0 and s[-1] == 64 and
              all(64 - x in s for x in s), repr(s))
    for lv in astc._COLOR_LEVELS_DESC:
        s = sorted(astc._unquant_color(i, lv) for i in range(lv))
        check("colour unquant %d" % lv, len(set(s)) == lv and s[0] == 0 and s[-1] == 255 and
              all(255 - x in s for x in s) and
              max(s[i + 1] - s[i] for i in range(lv - 1)) <= (255 // (lv - 1)) + 3, repr(s))
    eq("colour unquant 6", sorted(astc._unquant_color(i, 6) for i in range(6)), [0, 51, 102, 153, 204, 255])
    eq("colour unquant 12", sorted(astc._unquant_color(i, 12) for i in range(12)),
       [0, 23, 46, 69, 92, 116, 139, 163, 186, 209, 232, 255])

    # --- void extent
    blk = astc_block([(0, 0x1FC | (3 << 10)), (12, (1 << 52) - 1),
                      (64, 0x1234), (80, 0xFFFF), (96, 0x00FF), (112, 0x8000)])
    for bw, bh in astc.FOOTPRINTS:
        eq("void extent %dx%d" % (bw, bh), astc.decode_astc_block(blk, bw, bh), [(0x12, 0xFF, 0x00, 0x80)] * (bw * bh))
    eq("void extent srgb", astc.decode_astc_block(blk, 4, 4, True)[0], (0x12, 0xFF, 0x00, 0x80))
    check("void extent describe", astc.describe_block(blk, 4, 4)["void_extent"])
    hdr = astc_block([(0, 0x1FC | (1 << 9) | (3 << 10)), (12, (1 << 52) - 1), (64, 0x1234)])
    eq("HDR void extent is error", astc.decode_astc_block(hdr, 4, 4), None)
    bad = astc_block([(0, 0x1FC | (3 << 10)), (12, 5), (25, 5), (38, 0), (51, 9)])
    eq("void extent bad coords", astc.decode_astc_block(bad, 4, 4), None)
    good = astc_block([(0, 0x1FC | (3 << 10)), (12, 4), (25, 5), (38, 0), (51, 9), (64, 0xFFFF)])
    check("void extent good coords", astc.decode_astc_block(good, 4, 4) is not None)
    bad = astc_block([(0, 0x1FC | (1 << 10)), (12, (1 << 52) - 1)])
    eq("void extent reserved bits", astc.decode_astc_block(bad, 4, 4), None)
    eq("zero block is error", astc.decode_astc_block(bytes(16), 6, 6), None)
    img = astc.decode_astc(bytes(16) + blk, 7, 3, 4, 4)
    eq("error colour magenta", px(img, 7, 0, 0), (255, 0, 255, 255))
    eq("second block", px(img, 7, 6, 2), (0x12, 0xFF, 0x00, 0x80))
    eq("astc size", len(img), 7 * 3 * 4)

    # --- hand-assembled 4x4 block: mode 0x42 = 4x4 grid, 4 weight levels,
    # single plane; 1 partition; CEM 8 (RGB direct); 79 colour bits for 6
    # values -> 256 levels (raw bytes at bit 17).
    d = astc.describe_block(astc_block([(0, 0x42), (13, 8)]), 4, 4)
    eq("hand block fields", (d["error"], d["grid_w"], d["grid_h"], d["weight_levels"], d["dual_plane"],
                             d["partitions"], d["cems"], d["color_levels"]),
       (False, 4, 4, 4, False, 1, [8], 256))
    e0 = (10, 20, 30)
    e1 = (200, 220, 240)
    wts = [(i * 7 + 3) % 4 for i in range(16)]
    stream = 0
    for i, wv in enumerate(wts):
        stream |= wv << (2 * i)
    ep = 0
    for i in range(3):
        ep |= e0[i] << (16 * i)
        ep |= e1[i] << (16 * i + 8)
    blk = (int.from_bytes(astc_block([(0, 0x42), (13, 8), (17, ep)]), "little") | rev_bits(stream, 32)).to_bytes(16, "little")
    got = astc.decode_astc_block(blk, 4, 4)
    uq = (0, 21, 43, 64)
    want = []
    for i in range(16):
        w = uq[wts[i]]
        want.append(tuple(((e0[c] * 257 * (64 - w) + e1[c] * 257 * w + 32) >> 6) >> 8 for c in range(3)) + (255,))
    eq("hand block 4x4 pixels", got, want)
    got = astc.decode_astc_block(blk, 4, 4, True)
    want = []
    for i in range(16):
        w = uq[wts[i]]
        want.append(tuple((((e0[c] << 8 | 0x80) * (64 - w) + (e1[c] << 8 | 0x80) * w + 32) >> 6) >> 8
                          for c in range(3)) + (255,))
    eq("hand block 4x4 srgb", got, want)
    # solid colour: both endpoints equal, any weights, any footprint
    ep = 0
    for i, c in enumerate((77, 77, 150, 150, 3, 3)):
        ep |= c << (8 * i)
    blk = (int.from_bytes(astc_block([(0, 0x42), (13, 8), (17, ep)]), "little") | rev_bits(stream, 32)).to_bytes(16, "little")
    for bw, bh in astc.FOOTPRINTS:
        eq("solid colour %dx%d" % (bw, bh), set(astc.decode_astc_block(blk, bw, bh)), {(77, 150, 3, 255)})
    # blue contraction: s1 < s0 -> endpoints swapped and contracted
    ep = 0
    for i, c in enumerate((200, 100, 200, 100, 200, 100)):
        ep |= c << (8 * i)
    blk = astc_block([(0, 0x42), (13, 8), (17, ep)])      # all weights 0 -> e0
    eq("blue contraction", set(astc.decode_astc_block(blk, 4, 4)), {(100, 100, 100, 255)})
    ep = 0
    for i, c in enumerate((200, 100, 200, 60, 200, 20)):
        ep |= c << (8 * i)
    blk = astc_block([(0, 0x42), (13, 8), (17, ep)])
    eq("blue contraction 2", set(astc.decode_astc_block(blk, 4, 4)), {((100 + 20) >> 1, (60 + 20) >> 1, 20, 255)})
    # weights corner: 6x6 footprint with the 4x4 grid: corners are exact grid weights
    ep = 0
    for i, c in enumerate((0, 255, 0, 255, 0, 255)):
        ep |= c << (8 * i)
    wts = [0] * 16
    wts[0] = 3
    wts[15] = 3
    wts[3] = 1
    stream = 0
    for i, wv in enumerate(wts):
        stream |= wv << (2 * i)
    blk = (int.from_bytes(astc_block([(0, 0x42), (13, 8), (17, ep)]), "little") | rev_bits(stream, 32)).to_bytes(16, "little")
    got = astc.decode_astc_block(blk, 6, 6)
    eq("infill corners", (got[0][0], got[5][0], got[35][0], got[30][0]),
       (255, ((255 * 257 * 21 + 32) >> 6) >> 8, 255, 0))

    # --- dual plane: mode 0x442 (4x4 grid, 4 levels, dual): 64 weight bits,
    # CCS at bits 62..63, 45 colour bits for 6 values -> 160 levels.
    d = astc.describe_block(astc_block([(0, 0x442), (13, 8)]), 4, 4)
    eq("dual fields", (d["error"], d["dual_plane"], d["color_levels"], d["weight_bits"]), (False, True, 160, 64))
    q0 = [i for i in range(160) if astc._unquant_color(i, 160) == 0][0]
    q255 = [i for i in range(160) if astc._unquant_color(i, 160) == 255][0]
    cstream, nb = astc.bise_encode([q0, q255] * 3, 160)
    stream = 0
    for i in range(16):
        stream |= 0 << (4 * i)          # plane 0 weight 0
        stream |= 3 << (4 * i + 2)      # plane 1 weight 3
    for ccs in range(4):
        blk = (int.from_bytes(astc_block([(0, 0x442), (13, 8), (17, cstream), (62, ccs)]), "little") |
               rev_bits(stream, 64)).to_bytes(16, "little")
        want = [0, 0, 0, 255]
        if ccs < 3:
            want[ccs] = 255
        eq("dual plane ccs %d" % ccs, set(astc.decode_astc_block(blk, 5, 5)), {tuple(want)})

    # --- two partitions, same CEM 8: 67 colour bits for 12 values -> 40 levels
    seed = 0x155
    d = astc.describe_block(astc_block([(0, 0x42), (11, 1), (13, seed), (23, 8 << 2)]), 6, 6)
    eq("2-partition fields", (d["error"], d["partitions"], d["cems"], d["color_levels"], d["partition_seed"]),
       (False, 2, [8, 8], 40, seed))
    q = {c: [i for i in range(40) if astc._unquant_color(i, 40) == c][0] for c in (0, 255)}
    cstream, nb = astc.bise_encode([q[255], q[255], q[0], q[0], q[0], q[0],
                                    q[0], q[0], q[255], q[255], q[0], q[0]], 40)
    blk = astc_block([(0, 0x42), (11, 1), (13, seed), (23, 8 << 2), (29, cstream)])
    got = astc.decode_astc_block(blk, 6, 6)
    want = []
    for t in range(6):
        for s in range(6):
            p = astc.select_partition(seed, s, t, 0, 2, False)
            want.append((255, 0, 0, 255) if p == 0 else (0, 255, 0, 255))
    eq("2-partition colours", got, want)
    eq("2-partition uses both", len(set(got)), 2)

    # --- mixed CEMs, 3 partitions: CEM 4 (LA), 0 (L), 6 (RGB scale):
    # classes 1,0,1 -> base class 0, C bits 1,0,1 ; M = 0,0,2
    enc = 1 | (1 << 2) | (0 << 3) | (1 << 4) | (0 << 5) | (0 << 7) | (2 << 9)
    wbits = 32
    extra = 5
    blk = astc_block([(0, 0x42), (11, 2), (13, 77), (23, enc & 0x3F), (128 - wbits - extra, enc >> 6)])
    d = astc.describe_block(blk, 8, 8)
    eq("mixed CEM fields", (d["error"], d["cems"], d["cem_same"]), (False, [4, 0, 6], False))

    # --- error conditions
    eq("dual+4 partitions", astc.decode_astc_block(astc_block([(0, 0x442), (11, 3)]), 4, 4), None)
    eq("HDR CEM", astc.decode_astc_block(astc_block([(0, 0x42), (13, 2)]), 4, 4), None)
    # grid 6x? bigger than a 4x4 block: mode with W=B+4=6
    eq("grid too large", astc.describe_block(astc_block([(0, 0x42 | (2 << 7)), (13, 8)]), 4, 4)["reason"],
       "weight grid larger than block")
    check("grid ok on 6x6", not astc.describe_block(astc_block([(0, 0x42 | (2 << 7)), (13, 8)]), 6, 6)["error"])

    # --- random_valid_block: acceptance + coverage
    rng = random.Random(12345)
    for bw, bh in ((4, 4), (5, 4), (6, 6), (8, 5), (8, 8), (10, 10), (12, 12)):
        legal = astc.legal_weight_configs(bw, bh)
        n = max(4000, 16 * len(legal))
        seen_cfg = set()
        seen_cem = set()
        seen_parts = set()
        seen_cl = set()
        void = dual = same = mixed = 0
        for _ in range(n):
            blk = astc.random_valid_block(rng, bw, bh)
            if astc.decode_astc_block(blk, bw, bh) is None:
                check("random_valid_block valid %dx%d" % (bw, bh), False)
                break
            d = astc.describe_block(blk, bw, bh)
            if d["void_extent"]:
                void += 1
                continue
            seen_cfg.add((d["grid_w"], d["grid_h"], d["weight_levels"], d["dual_plane"]))
            seen_cem.update(d["cems"])
            seen_parts.add(d["partitions"])
            seen_cl.add(d["color_levels"])
            dual += d["dual_plane"]
            if d["partitions"] > 1:
                if d["cem_same"]:
                    same += 1
                else:
                    mixed += 1
        print("  astc %2dx%-2d: %d blocks, weight configs %d/%d, CEMs %d/10, partitions %s, "
              "colour levels %d/17, void %d, dual %d, multi same-CEM %d, mixed-CEM %d"
              % (bw, bh, n, len(seen_cfg), len(legal), len(seen_cem), sorted(seen_parts),
                 len(seen_cl), void, dual, same, mixed))
        check("coverage configs %dx%d" % (bw, bh), len(seen_cfg) == len(legal),
              "%d of %d" % (len(seen_cfg), len(legal)))
        check("coverage CEMs %dx%d" % (bw, bh), seen_cem == set(astc.LDR_CEMS))
        check("coverage partitions %dx%d" % (bw, bh), seen_parts == {1, 2, 3, 4})
        check("coverage misc %dx%d" % (bw, bh), void > 0 and dual > 0 and same > 0 and mixed > 0 and len(seen_cl) >= 12)
    # all footprints accept
    for bw, bh in astc.FOOTPRINTS:
        blocks = b"".join(astc.random_valid_block(rng, bw, bh) for _ in range(12))
        img = astc.decode_astc(blocks, bw * 4 - 1, bh * 3 - 1, bw, bh)
        eq("valid image size %dx%d" % (bw, bh), len(img), (bw * 4 - 1) * (bh * 3 - 1) * 4)
        astc.decode_astc(blocks, bw * 4 - 1, bh * 3 - 1, bw, bh, True)


# ---------------------------------------------------------------- PVRTC ----

def pvr_word(mod, color):
    return mod.to_bytes(4, "little") + color.to_bytes(4, "little")


def test_pvrtc():
    def ext5(c):
        return (c << 3) | (c >> 2)

    # flat opaque colour, 4bpp: A = B = (r5, g5, b5) with blue of A 4 bits
    r5, g5, b4 = 21, 9, 13
    b5 = (b4 << 1) | (b4 >> 3)
    col_a = 0x8000 | (r5 << 10) | (g5 << 5) | (b4 << 1)
    col_b = 0x8000 | (r5 << 10) | (g5 << 5) | b5
    rng = random.Random(5)
    for (w, h) in ((8, 8), (16, 8), (8, 32), (32, 32)):
        n = (w // 4) * (h // 4)
        data = b"".join(pvr_word(rng.getrandbits(32), (col_b << 16) | col_a) for _ in range(n))
        img = pvrtc.decode_pvrtc(data, w, h, 4)
        eq("pvrtc 4bpp flat %dx%d" % (w, h), set(px(img, w, x, y) for x in range(w) for y in range(h)),
           {(ext5(r5), ext5(g5), ext5(b5), 255)})
    for (w, h) in ((16, 8), (32, 8), (16, 32), (64, 64)):
        n = (w // 8) * (h // 4)
        data = b"".join(pvr_word(rng.getrandbits(32), (col_b << 16) | col_a | rng.getrandbits(1))
                        for _ in range(n))
        img = pvrtc.decode_pvrtc(data, w, h, 2)
        eq("pvrtc 2bpp flat %dx%d" % (w, h), set(px(img, w, x, y) for x in range(w) for y in range(h)),
           {(ext5(r5), ext5(g5), ext5(b5), 255)})

    # translucent colour formats: A = 3443, B = 3444
    col_a = (5 << 12) | (0xC << 8) | (0x3 << 4) | (0x6 << 1)
    col_b = (5 << 28) | (0xC << 24) | (0x3 << 20) | (0xD << 16)
    data = pvr_word(0, col_a | col_b) * 4          # modulation 0 -> colour A
    img = pvrtc.decode_pvrtc(data, 8, 8, 4)
    a8 = (5 << 1)
    a8 = a8 * 16 + a8
    eq("pvrtc 4bpp translucent A", set(px(img, 8, x, y) for x in range(8) for y in range(8)),
       {(ext5((0xC << 1) | 1), ext5(0x3 << 1), ext5((6 << 2) | 3), a8)})
    data = pvr_word(0xFFFFFFFF, col_a | col_b) * 4  # modulation 3 -> colour B
    img = pvrtc.decode_pvrtc(data, 8, 8, 4)
    eq("pvrtc 4bpp translucent B", set(px(img, 8, x, y) for x in range(8) for y in range(8)),
       {(ext5((0xC << 1) | 1), ext5(0x3 << 1), ext5((0xD << 1) | 1), a8)})

    black_a = 0x8000
    white_b = 0xFFFF << 16
    # 4bpp standard mode: modulation codes 0,1,2,3 -> 0, 3/8, 5/8, 8/8
    mod = 0
    for i in range(16):
        mod |= (i % 4) << (2 * i)
    img = pvrtc.decode_pvrtc(pvr_word(mod, white_b | black_a) * 4, 8, 8, 4)
    eq("pvrtc 4bpp mod levels", [px(img, 8, x, 0) for x in range(4)],
       [(0, 0, 0, 255), (95, 95, 95, 255), (159, 159, 159, 255), (255, 255, 255, 255)])
    # 4bpp punch-through mode: 0, 4/8, 4/8 + alpha 0, 8/8
    img = pvrtc.decode_pvrtc(pvr_word(mod, white_b | black_a | 1) * 4, 8, 8, 4)
    eq("pvrtc 4bpp punch-through", [px(img, 8, x, 5) for x in range(4)],
       [(0, 0, 0, 255), (127, 127, 127, 255), (127, 127, 127, 0), (255, 255, 255, 255)])
    # modulation bit order: row-major, LSB first
    img = pvrtc.decode_pvrtc(pvr_word(3 << (2 * (2 * 4 + 1)), white_b | black_a) * 4, 8, 8, 4)
    eq("pvrtc 4bpp mod position", [(x, y) for y in range(4) for x in range(4) if px(img, 8, x, y)[0] == 255],
       [(1, 2)])

    # Morton order + word centres: 16x8 4bpp (4x2 words); word (3,0) white
    def flat(c):
        return pvr_word(0, (0x8000 | (c << 10) | (c << 5) | c) << 16 | 0x8000 | (c << 10) | (c << 5) | (c & 0x1E))
    words = [flat(0)] * 8
    # twiddle(x=3, y=0) with min dimension 2: y bit0 -> bit 0, x bit0 -> bit 1, x>>1 -> bits 2..
    words[0 | (1 << 1) | (1 << 2)] = flat(31)
    img = pvrtc.decode_pvrtc(b"".join(words), 16, 8, 4)
    centres = {(wx, wy): px(img, 16, wx * 4 + 2, wy * 4 + 2)[0] for wx in range(4) for wy in range(2)}
    eq("pvrtc morton non-square", centres, {(wx, wy): (255 if (wx, wy) == (3, 0) else 0)
                                            for wx in range(4) for wy in range(2)})
    # bilinear between word centres: one texel right of the centre of (2,0) is 1/4 towards (3,0)
    eq("pvrtc bilinear step", px(img, 16, 2 * 4 + 3, 2)[0], ((4 * (0 * 4 + 1 * 31)) >> 6) + ((4 * 31) >> 1))
    # wrap-around: texel (0, 2) lies between word 3 (white) and word 0
    eq("pvrtc wrap", px(img, 16, 0, 2)[0], ((4 * (31 * 4 - 2 * 31)) >> 6) + ((4 * (31 * 4 - 2 * 31)) >> 1))
    # tall texture: 8x16, word (1,3): min dim 2: y bit0 -> bit0, x bit0 -> bit1, y>>1 -> bits 2..
    words = [flat(0)] * 8
    words[1 | (1 << 1) | (1 << 2)] = flat(31)
    img = pvrtc.decode_pvrtc(b"".join(words), 8, 16, 4)
    centres = {(wx, wy): px(img, 8, wx * 4 + 2, wy * 4 + 2)[0] for wx in range(2) for wy in range(4)}
    eq("pvrtc morton tall", centres, {(wx, wy): (255 if (wx, wy) == (1, 3) else 0)
                                      for wx in range(2) for wy in range(4)})

    # 2bpp direct 1bpp mode: bit i -> texel (i%8, i//8)
    mod = (1 << 0) | (1 << 9) | (1 << 31)
    img = pvrtc.decode_pvrtc(pvr_word(mod, white_b | black_a) * 4, 16, 8, 2)
    eq("pvrtc 2bpp direct", [(x, y) for y in range(4) for x in range(8) if px(img, 16, x, y)[0] == 255],
       [(0, 0), (1, 1), (7, 3)])
    eq("pvrtc 2bpp direct values", set(px(img, 16, x, y)[0] for y in range(8) for x in range(16)), {0, 255})

    # 2bpp interpolated modes.  Stored texels (x^y even): value 3 on even
    # rows, 0 on odd rows.  Texel (1,0) is not stored: its horizontal
    # neighbours are 3 (8/8), its vertical neighbours are 0.
    def interp_word(flags):
        m = 0
        i = 0
        for y in range(4):
            for x in range(8):
                if ((x ^ y) & 1) == 0:
                    m |= (3 if (y & 1) == 0 else 0) << (2 * i)
                    i += 1
        if flags == "HV":
            m &= ~1
        elif flags == "H":
            m |= 1
            m &= ~(1 << 20)
        else:
            m |= 1
            m |= (1 << 20)
        return pvr_word(m, white_b | black_a | 1)
    res = {}
    for flags in ("HV", "H", "V"):
        img = pvrtc.decode_pvrtc(interp_word(flags) * 8, 16, 16, 2)
        res[flags] = (px(img, 16, 1, 0)[0], px(img, 16, 0, 0)[0], px(img, 16, 4, 2)[0], px(img, 16, 1, 1)[0],
                      px(img, 16, 9, 6)[0], px(img, 16, 15, 4)[0])
    eq("pvrtc 2bpp HV", res["HV"], (127, 255, 255, 0, 127, 127))
    eq("pvrtc 2bpp H-only", res["H"], (255, 255, 255, 0, 255, 255))
    eq("pvrtc 2bpp V-only", res["V"], (0, 255, 255, 0, 0, 0))
    # 2bpp stored levels 0,3/8,5/8,8/8
    m = 0 | (1 << 2) | (2 << 4) | (3 << 6)       # texels (0,0),(2,0),(4,0),(6,0); (0,0) uses bit 1 only
    img = pvrtc.decode_pvrtc(pvr_word(m, white_b | black_a | 1) * 4, 16, 8, 2)
    eq("pvrtc 2bpp stored levels", [px(img, 16, x, 0)[0] for x in (0, 2, 4, 6)], [0, 95, 159, 255])

    for bad in ((12, 8, 4), (4, 8, 2), (8, 8, 3), (4, 2, 4)):
        try:
            pvrtc.decode_pvrtc(bytes(1024), *bad)
            check("pvrtc rejects %r" % (bad,), False)
        except ValueError:
            check("pvrtc rejects %r" % (bad,), True)


# ------------------------------------------------------------ robustness ----

def test_random():
    rng = random.Random(777)
    n_err = 0
    n_blk = 0
    for it in range(40):
        w = rng.randrange(1, 23)
        h = rng.randrange(1, 23)
        nb = ((w + 3) // 4) * ((h + 3) // 4)
        d8 = rng.randbytes(nb * 8)
        d16 = rng.randbytes(nb * 16)
        for fn in (etc.decode_etc1, etc.decode_etc2_rgb, etc.decode_etc2_rgba1):
            eq("random %s size" % fn.__name__, len(fn(d8, w, h)), w * h * 4)
        eq("random rgba8 size", len(etc.decode_etc2_rgba8(d16, w, h)), w * h * 4)
        for sg in (False, True):
            r = etc.decode_eac_r11(d8, w, h, sg)
            lo, hi = (-1023, 1023) if sg else (0, 2047)
            check("random r11 range", len(r) == w * h and all(lo <= x <= hi for x in r))
            rg = etc.decode_eac_rg11(d16, w, h, sg)
            check("random rg11 range", len(rg) == w * h and all(lo <= x <= hi and lo <= y <= hi for x, y in rg))
        for i in range(nb):
            etc.is_etc1_valid_block(d8[i * 8:i * 8 + 8])
        bw, bh = astc.FOOTPRINTS[it % len(astc.FOOTPRINTS)]
        nb = ((w + bw - 1) // bw) * ((h + bh - 1) // bh)
        d = rng.randbytes(nb * 16)
        for srgb in (False, True):
            eq("random astc size", len(astc.decode_astc(d, w, h, bw, bh, srgb)), w * h * 4)
        for i in range(nb):
            n_blk += 1
            if astc.decode_astc_block(d[i * 16:i * 16 + 16], bw, bh) is None:
                n_err += 1
            astc.describe_block(d[i * 16:i * 16 + 16], bw, bh)
    # more ASTC random blocks, all values must be in range
    ok = True
    for it in range(3000):
        bw, bh = astc.FOOTPRINTS[it % len(astc.FOOTPRINTS)]
        blk = rng.randbytes(16)
        n_blk += 1
        r = astc.decode_astc_block(blk, bw, bh, bool(it & 1))
        if r is None:
            n_err += 1
        elif len(r) != bw * bh or not all(0 <= c <= 255 for p in r for c in p):
            ok = False
    check("random astc values in range", ok)
    print("  astc random data: %d of %d blocks are error blocks" % (n_err, n_blk))
    ok = True
    for it in range(1500):
        bw, bh = astc.FOOTPRINTS[it % len(astc.FOOTPRINTS)]
        r = astc.decode_astc_block(astc.random_valid_block(rng, bw, bh), bw, bh, bool(it & 1))
        if r is None or len(r) != bw * bh or not all(0 <= c <= 255 for p in r for c in p):
            ok = False
    check("random valid astc values in range", ok)
    for (w, h, bpp) in ((8, 8, 4), (16, 8, 4), (8, 16, 4), (64, 16, 4), (32, 32, 4), (4, 4, 4),
                        (16, 8, 2), (32, 8, 2), (16, 32, 2), (64, 64, 2), (8, 4, 2), (16, 4, 2)):
        ww = 8 if bpp == 2 else 4
        d = rng.randbytes((w // ww) * (h // 4) * 8)
        eq("random pvrtc %dx%d %dbpp" % (w, h, bpp), len(pvrtc.decode_pvrtc(d, w, h, bpp)), w * h * 4)


def main():
    for name, fn in (("etc", test_etc), ("astc", test_astc), ("pvrtc", test_pvrtc), ("random", test_random)):
        before = (_count, len(_fails))
        print("[%s]" % name)
        fn()
        print("  %d checks, %d failed" % (_count - before[0], len(_fails) - before[1]))
    if _fails:
        print("SELFTEST FAILED: %d of %d checks" % (len(_fails), _count))
        return 1
    print("SELFTEST OK: %d checks" % _count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
