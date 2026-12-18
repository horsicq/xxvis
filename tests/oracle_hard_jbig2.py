# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""A small JBIG2 (ITU-T T.88) encoder for the oracle: the MQ arithmetic encoder (Annex E), generic regions
(templates 0..3, adaptive pixels, typical prediction), generic refinement regions, arithmetic integer coding
(Annex A), symbol dictionaries, text regions and the file / segment syntax.  It only shares the 47-row
probability table with the decoder under test (read from xx_image_mqdec.h; that table is checked against OpenJPEG
through the JPEG 2000 fixtures).  Bitmaps are numpy uint8 arrays (h, w), 1 = black."""
import os
import re
import struct

import numpy as np


def _table():
    here = os.path.dirname(os.path.abspath(__file__))
    src = open(os.path.join(here, "..", "..", "xxfclib", "src", "formats", "image", "xx_image_mqdec.h")).read()
    out = []
    for name in ("xx_mq_qe", "xx_mq_nmps", "xx_mq_nlps", "xx_mq_switch"):
        body = re.search(name + r"\[47\]\s*=\s*\{([^}]*)\}", src).group(1)
        out.append([int(v, 0) for v in body.replace("\n", " ").split(",") if v.strip()])
    return out


QE, NMPS, NLPS, SWITCH = _table()


class MQEnc:
    def __init__(self):
        self.a, self.c, self.ct = 0x8000, 0, 12
        self.buf = bytearray([0])  # buf[0] is the byte "before the first"
        self.cx = {}

    def _byteout(self):
        b = self.buf
        if b[-1] == 0xFF:
            b.append((self.c >> 20) & 0xFF)
            self.c &= 0xFFFFF
            self.ct = 7
        elif self.c < 0x8000000:
            b.append((self.c >> 19) & 0xFF)
            self.c &= 0x7FFFF
            self.ct = 8
        else:
            b[-1] += 1
            if b[-1] == 0xFF:
                self.c &= 0x7FFFFFF
                b.append((self.c >> 20) & 0xFF)
                self.c &= 0xFFFFF
                self.ct = 7
            else:
                b.append((self.c >> 19) & 0xFF)
                self.c &= 0x7FFFF
                self.ct = 8

    def _renorm(self):
        while True:
            self.a <<= 1
            self.c <<= 1
            self.ct -= 1
            if self.ct == 0:
                self._byteout()
            if self.a & 0x8000:
                break

    def encode(self, key, bit):
        i, mps = self.cx.get(key, (0, 0))
        qe = QE[i]
        self.a -= qe
        if bit == mps:
            if not (self.a & 0x8000):
                if self.a < qe:
                    self.a = qe
                else:
                    self.c += qe
                i = NMPS[i]
                self.cx[key] = (i, mps)
                self._renorm()
            else:
                self.c += qe
        else:
            if self.a < qe:
                self.c += qe
            else:
                self.a = qe
            if SWITCH[i]:
                mps = 1 - mps
            i = NLPS[i]
            self.cx[key] = (i, mps)
            self._renorm()

    def finish(self):
        t = self.c + self.a
        self.c |= 0xFFFF
        if self.c >= t:
            self.c -= 0x8000
        self.c <<= self.ct
        self._byteout()
        self.c <<= self.ct
        self._byteout()
        if self.buf[-1] != 0xFF:
            self.buf.append(0xFF)
        self.buf.append(0xAC)
        return bytes(self.buf[1:])

    # Annex A.2
    def integer(self, name, v):
        prev = 1

        def bit(d):
            nonlocal prev
            self.encode((name, prev), d)
            prev = ((prev << 1) | d) if prev < 256 else ((((prev << 1) | d) & 511) | 256)
        if v is None:  # out of band
            s, v = 1, 0
        else:
            s, v = (1, -v) if v < 0 else (0, v)
        bit(s)
        for pre, nbits, off, top in (((0,), 2, 0, 3), ((1, 0), 4, 4, 19), ((1, 1, 0), 6, 20, 83), ((1, 1, 1, 0), 8, 84, 339), ((1, 1, 1, 1, 0), 12, 340, 4435),
                                    ((1, 1, 1, 1, 1), 32, 4436, 1 << 40)):
            if v <= top:
                for d in pre:
                    bit(d)
                for k in range(nbits - 1, -1, -1):
                    bit(((v - off) >> k) & 1)
                return
        raise ValueError(v)

    def iaid(self, length, v):
        prev = 1
        for k in range(length - 1, -1, -1):
            d = (v >> k) & 1
            self.encode(("IAID", prev), d)
            prev = (prev << 1) | d


def _px(bm, x, y):
    h, w = bm.shape
    return int(bm[y, x]) if 0 <= x < w and 0 <= y < h else 0


NOMINAL_AT = {0: [(3, -1), (-3, -1), (2, -2), (-2, -2)], 1: [(3, -1)], 2: [(2, -1)], 3: [(2, -1)]}
SLTP = {0: 0x9B25, 1: 0x0795, 2: 0x00E5, 3: 0x0195}


def generic_context(bm, x, y, templ, at):
    p = lambda dx, dy: _px(bm, x + dx, y + dy)
    if templ == 0:
        seq = [p(-1, 0), p(-2, 0), p(-3, 0), p(-4, 0), p(*at[0]), p(2, -1), p(1, -1), p(0, -1), p(-1, -1), p(-2, -1), p(*at[1]), p(*at[2]), p(1, -2), p(0, -2), p(-1, -2), p(*at[3])]
    elif templ == 1:
        seq = [p(-1, 0), p(-2, 0), p(-3, 0), p(*at[0]), p(2, -1), p(1, -1), p(0, -1), p(-1, -1), p(-2, -1), p(2, -2), p(1, -2), p(0, -2), p(-1, -2)]
    elif templ == 2:
        seq = [p(-1, 0), p(-2, 0), p(*at[0]), p(1, -1), p(0, -1), p(-1, -1), p(-2, -1), p(1, -2), p(0, -2), p(-1, -2)]
    else:
        seq = [p(-1, 0), p(-2, 0), p(-3, 0), p(-4, 0), p(*at[0]), p(1, -1), p(0, -1), p(-1, -1), p(-2, -1), p(-3, -1)]
    return sum(b << i for i, b in enumerate(seq))


def encode_generic(enc, bm, templ=0, tpgdon=False, at=None):
    at = at or NOMINAL_AT[templ]
    h, w = bm.shape
    ltp = 0
    for y in range(h):
        if tpgdon:
            same = 1 if (y > 0 and (bm[y] == bm[y - 1]).all()) or (y == 0 and not bm[0].any()) else 0
            enc.encode(("GB", SLTP[templ]), same ^ ltp)
            ltp = same
            if same:
                continue
        for x in range(w):
            enc.encode(("GB", generic_context(bm, x, y, templ, at)), int(bm[y, x]))


def encode_refine(enc, bm, ref, dx, dy, templ=0, tpgron=False, at=((-1, -1), (-1, -1))):
    """bm: the target; ref is placed at (dx, dy) relative to it."""
    h, w = bm.shape
    r = lambda x, y: _px(ref, x - dx, y - dy)
    ltp = 0
    for y in range(h):
        typical = []
        for x in range(w):
            nb = [r(x + i, y + j) for j in (-1, 0, 1) for i in (-1, 0, 1)]
            typical.append(len(set(nb)) == 1)
        if tpgron:
            # the row is "typical" when every pixel with a uniform reference neighbourhood has that value
            ok = all((not typical[x]) or int(bm[y, x]) == r(x, y) for x in range(w))
            want = 1 if ok else 0
            enc.encode(("GR", 0x100 if templ == 0 else 0x80), want ^ ltp)
            ltp = want
        for x in range(w):
            if ltp and typical[x]:
                continue
            o = lambda i, j: _px(bm, x + i, y + j)
            if templ == 0:
                seq = [o(-1, 0), o(1, -1), o(0, -1), o(*at[0]), r(x + 1, y + 1), r(x, y + 1), r(x - 1, y + 1), r(x + 1, y), r(x, y), r(x - 1, y), r(x + 1, y - 1), r(x, y - 1),
                       r(x + at[1][0], y + at[1][1])]
            else:
                seq = [o(-1, 0), o(1, -1), o(0, -1), o(-1, -1), r(x + 1, y + 1), r(x, y + 1), r(x + 1, y), r(x, y), r(x - 1, y), r(x, y - 1)]
            enc.encode(("GR", sum(b << i for i, b in enumerate(seq))), int(bm[y, x]))


# ---------------------------------------------------------------------------------- segments

def segment(num, typ, page, data, refs=(), unknown_length=False):
    assert len(refs) < 5
    out = struct.pack(">IB", num, typ) + bytes([len(refs) << 5])
    for r in refs:
        out += struct.pack(">B" if num <= 256 else ">H" if num <= 65536 else ">I", r)
    out += bytes([page]) + struct.pack(">I", 0xFFFFFFFF if unknown_length else len(data))
    return out, data


def file_bytes(segments, sequential=True, pages=1):
    out = bytes([0x97, 0x4A, 0x42, 0x32, 0x0D, 0x0A, 0x1A, 0x0A]) + bytes([1 if sequential else 0]) + struct.pack(">I", pages)
    if sequential:
        return out + b"".join(h + d for h, d in segments)
    return out + b"".join(h for h, _ in segments) + b"".join(d for _, d in segments)


def page_info(w, h, default_pixel=0, combop=0, striped=0):
    return struct.pack(">IIIIBH", w, h, 300, 300, (default_pixel << 2) | (combop << 3), (0x8000 | striped) if striped else 0)


def region_info(w, h, x, y, combop=0):
    return struct.pack(">IIIIB", w, h, x, y, combop)


def generic_region(bm, x=0, y=0, templ=0, tpgdon=False, at=None, combop=0):
    enc = MQEnc()
    encode_generic(enc, bm, templ, tpgdon, at)
    use = at or NOMINAL_AT[templ]
    atb = b"".join(struct.pack("bb", *a) for a in use)
    return region_info(bm.shape[1], bm.shape[0], x, y, combop) + bytes([(templ << 1) | (8 if tpgdon else 0)]) + atb + enc.finish()


def mmr_region(w, h, x, y, data, combop=0):
    return region_info(w, h, x, y, combop) + bytes([1]) + data


def refinement_region(bm, ref, x=0, y=0, templ=0, tpgron=False):
    enc = MQEnc()
    encode_refine(enc, bm, ref, 0, 0, templ, tpgron)
    return region_info(bm.shape[1], bm.shape[0], x, y, 0) + bytes([templ | (2 if tpgron else 0)]) + (b"" if templ else struct.pack("bbbb", -1, -1, -1, -1)) + enc.finish()


def ceil_log2(n):
    k = 0
    while (1 << k) < n:
        k += 1
    return k


def symbol_dict(symbols, templ=0, n_input=0, refined=None, rtempl=0, input_symbols=()):
    """symbols: bitmaps in coding order (heights must not decrease; widths must not decrease inside a height
    class).  refined: {index: (reference id, rdx, rdy)}: that symbol is coded as a refinement of an earlier one."""
    enc = MQEnc()
    refagg = bool(refined)
    flags = (2 if refagg else 0) | (templ << 10) | (rtempl << 12)
    head = struct.pack(">H", flags) + b"".join(struct.pack("bb", *a) for a in NOMINAL_AT[templ])
    if refagg and not rtempl:
        head += struct.pack("bbbb", -1, -1, -1, -1)
    head += struct.pack(">II", len(symbols) + n_input, len(symbols))
    idlen = ceil_log2(n_input + len(symbols))
    every = list(input_symbols) + list(symbols)
    height = 0
    i = 0
    while i < len(symbols):
        h = symbols[i].shape[0]
        enc.integer("IADH", h - height)
        height = h
        width = 0
        while i < len(symbols) and symbols[i].shape[0] == h:
            w = symbols[i].shape[1]
            enc.integer("IADW", w - width)
            width = w
            if not refagg:
                encode_generic(enc, symbols[i], templ)
            else:
                enc.integer("IAAI", 1)
                if refined and i in refined:
                    rid, rdx, rdy = refined[i]
                else:
                    raise ValueError("with refinement / aggregation every symbol needs a reference")
                enc.iaid(idlen, rid)
                enc.integer("IARDX", rdx)
                enc.integer("IARDY", rdy)
                encode_refine(enc, symbols[i], every[rid], rdx, rdy, rtempl)
            i += 1
        enc.integer("IADW", None)
    if n_input:
        enc.integer("IAEX", 0)
        enc.integer("IAEX", n_input + len(symbols))
    else:
        enc.integer("IAEX", 0)
        enc.integer("IAEX", len(symbols))
    return head + enc.finish()


def text_region(w, h, x, y, symbols, instances, refcorner=1, transposed=False, log_strips=0, dsoffset=0, combop=0, defpixel=0, region_combop=0, refine=None, rtempl=0):
    """instances: (symbol id, S, T) in the standard's coordinates, sorted by the caller's wish; they are grouped into
    strips here.  refine: {instance index: (bitmap, rdw, rdh, rdx, rdy)}.  Returns (segment data, drawn region)."""
    strips = 1 << log_strips
    flags = (2 if refine else 0) | (log_strips << 2) | (refcorner << 4) | (0x40 if transposed else 0) | (combop << 7) | (defpixel << 9) | ((dsoffset & 31) << 10) | (rtempl << 15)
    head = region_info(w, h, x, y, region_combop) + struct.pack(">H", flags)
    if refine and not rtempl:
        head += struct.pack("bbbb", -1, -1, -1, -1)
    head += struct.pack(">I", len(instances))
    enc = MQEnc()
    idlen = ceil_log2(len(symbols))
    out = np.full((h, w), defpixel, np.uint8)
    order = sorted(range(len(instances)), key=lambda k: (instances[k][2] // strips, instances[k][1]))
    enc.integer("IADT", 0)
    stript = 0
    firsts = 0
    k = 0
    while k < len(order):
        strip = instances[order[k]][2] // strips
        enc.integer("IADT", strip - stript // strips)
        stript = strip * strips
        first = True
        curs = 0
        while k < len(order) and instances[order[k]][2] // strips == strip:
            idx = order[k]
            sid, s, t = instances[idx]
            bm = symbols[sid]
            if refine and idx in refine:
                bm = refine[idx][0]
            hi, wi = bm.shape
            # the decoder adds the size before placing for the "far" corners: the coded position is the near edge
            pre = (wi - 1) if (not transposed and refcorner in (2, 3)) else (hi - 1) if (transposed and refcorner in (0, 2)) else 0
            if first:
                enc.integer("IAFS", (s - pre) - firsts)
                firsts = s - pre
                first = False
            else:
                enc.integer("IADS", (s - pre) - curs - dsoffset)
            curs = s
            if strips > 1:
                enc.integer("IAIT", t - stript)
            enc.iaid(idlen, sid)
            if refine is not None:
                if idx in refine:
                    _, rdw, rdh, rdx, rdy = refine[idx]
                    enc.integer("IARI", 1)
                    for nm, v in (("IARDW", rdw), ("IARDH", rdh), ("IARDX", rdx), ("IARDY", rdy)):
                        enc.integer(nm, v)
                    encode_refine(enc, bm, symbols[sid], (rdw >> 1) + rdx, (rdh >> 1) + rdy, rtempl)
                else:
                    enc.integer("IARI", 0)
            # where the standard puts the bitmap
            if not transposed:
                px = s - wi + 1 if refcorner in (2, 3) else s
                py = t - hi + 1 if refcorner in (0, 2) else t
            else:
                px = t - wi + 1 if refcorner in (2, 3) else t
                py = s - hi + 1 if refcorner in (0, 2) else s
            for yy in range(hi):
                for xx in range(wi):
                    X, Y = px + xx, py + yy
                    if 0 <= X < w and 0 <= Y < h:
                        a, b = int(out[Y, X]), int(bm[yy, xx])
                        out[Y, X] = (a | b, a & b, a ^ b, 1 - (a ^ b))[combop]
            if not transposed and refcorner in (0, 1):
                curs += wi - 1
            elif transposed and refcorner in (1, 3):
                curs += hi - 1
            k += 1
        enc.integer("IADS", None)
    return head + enc.finish(), out
