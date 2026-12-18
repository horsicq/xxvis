# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""A small OpenEXR writer from the file layout specification, for the variants
no tool on the test machine writes: tiled files, UINT channels, data windows
with an offset, subsampled channels, multi-part files.  Compression NONE, RLE,
ZIPS, ZIP and PXR24 (HALF / UINT only).  The files are validated by decoding
them with OpenCV's OpenEXR in oracle_hard_fixtures.py.
"""
import struct
import zlib

import numpy as np

UINT, HALF, FLOAT = 0, 1, 2
NONE, RLE, ZIPS, ZIP, PIZ, PXR24 = 0, 1, 2, 3, 4, 5
LINES = {NONE: 1, RLE: 1, ZIPS: 1, ZIP: 16, PXR24: 16}
DTYPE = {UINT: "<u4", HALF: "<f2", FLOAT: "<f4"}


def _attr(name, typ, value):
    return name.encode() + b"\0" + typ.encode() + b"\0" + struct.pack("<i", len(value)) + value


def _floordiv(a, b):
    return a // b  # Python floors


def _samples(s, a, b):
    return 0 if b < a else b // s - (a - 1) // s


def _reorder_predict(raw):
    t = np.frombuffer(raw, dtype=np.uint8)
    t = np.concatenate([t[0::2], t[1::2]]).astype(np.int32)
    d = t.copy()
    d[1:] = (t[1:] - t[:-1] + 128 + 256) & 255
    return d.astype(np.uint8).tobytes()


def _rle(data):
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        run = 1
        while i + run < n and data[i + run] == data[i] and run < 127:
            run += 1
        if run >= 3:
            out.append(run - 1)
            out.append(data[i])
            i += run
        else:
            j = i
            while j < n and j - i < 127:
                if j + 2 < n and data[j] == data[j + 1] == data[j + 2]:
                    break
                j += 1
            out.append((-(j - i)) & 255)
            out += data[i:j]
            i = j
    return bytes(out)


class Part:
    def __init__(self, channels, compression=NONE, data_window=None, tiled=None, name=None, line_order=0, display_window=None):
        """channels: list of (name, type, xs, ys, array) ; array holds the samples
        of the channel inside the data window (already subsampled)."""
        self.channels = sorted(channels, key=lambda c: c[0])
        self.compression = compression
        self.dw = data_window
        self.tiled = tiled
        self.name = name
        self.line_order = line_order
        self.disp = display_window or data_window

    def header(self, multipart):
        chl = b""
        for name, typ, xs, ys, _ in self.channels:
            chl += name.encode() + b"\0" + struct.pack("<iB3xii", typ, 0, xs, ys)
        chl += b"\0"
        h = _attr("channels", "chlist", chl)
        h += _attr("compression", "compression", bytes([self.compression]))
        h += _attr("dataWindow", "box2i", struct.pack("<4i", *self.dw))
        h += _attr("displayWindow", "box2i", struct.pack("<4i", *self.disp))
        h += _attr("lineOrder", "lineOrder", bytes([self.line_order]))
        h += _attr("pixelAspectRatio", "float", struct.pack("<f", 1.0))
        h += _attr("screenWindowCenter", "v2f", struct.pack("<2f", 0.0, 0.0))
        h += _attr("screenWindowWidth", "float", struct.pack("<f", 1.0))
        if self.tiled:
            h += _attr("tiles", "tiledesc", struct.pack("<IIB", self.tiled[0], self.tiled[1], 0))
        if multipart:
            h += _attr("name", "string", self.name.encode())
            h += _attr("type", "string", b"tiledimage" if self.tiled else b"scanlineimage")
            h += _attr("chunkCount", "int", struct.pack("<i", len(self.chunks())))
        return h + b"\0"

    def _raw(self, x0, x1, y0, y1):
        mx, my = self.dw[0], self.dw[1]
        out = bytearray()
        for y in range(y0, y1 + 1):
            for name, typ, xs, ys, arr in self.channels:
                if y % ys:
                    continue
                row = y // ys - (my + ys - 1) // ys
                c0 = (x0 + xs - 1) // xs - (mx + xs - 1) // xs
                n = _samples(xs, x0, x1)
                out += np.ascontiguousarray(arr[row, c0:c0 + n]).astype(DTYPE[typ]).tobytes()
        return bytes(out)

    def _pxr24(self, x0, x1, y0, y1):
        mx, my = self.dw[0], self.dw[1]
        out = bytearray()
        for y in range(y0, y1 + 1):
            for name, typ, xs, ys, arr in self.channels:
                if y % ys:
                    continue
                row = y // ys - (my + ys - 1) // ys
                c0 = (x0 + xs - 1) // xs - (mx + xs - 1) // xs
                n = _samples(xs, x0, x1)
                v = np.ascontiguousarray(arr[row, c0:c0 + n])
                if typ == HALF:
                    u = v.astype("<f2").view("<u2").astype(np.uint32)
                    d = u.copy()
                    d[1:] = (u[1:] - u[:-1]) & 0xffff
                    out += (d >> 8).astype(np.uint8).tobytes() + (d & 255).astype(np.uint8).tobytes()
                elif typ == UINT:
                    u = v.astype(np.uint32)
                    d = u.copy()
                    d[1:] = u[1:] - u[:-1]
                    for sh in (24, 16, 8, 0):
                        out += ((d >> sh) & 255).astype(np.uint8).tobytes()
                else:
                    raise ValueError("PXR24 float is written by OpenCV, not here")
        return zlib.compress(bytes(out))

    def chunks(self):
        if hasattr(self, "_chunks"):
            return self._chunks
        x0, y0, x1, y1 = self.dw
        blocks = []
        if self.tiled:
            tw, th = self.tiled
            for ty in range((y1 - y0 + th) // th):
                for tx in range((x1 - x0 + tw) // tw):
                    bx0, by0 = x0 + tx * tw, y0 + ty * th
                    blocks.append((struct.pack("<4i", tx, ty, 0, 0), bx0, min(bx0 + tw - 1, x1), by0, min(by0 + th - 1, y1)))
        else:
            lines = LINES[self.compression]
            for y in range(y0, y1 + 1, lines):
                blocks.append((struct.pack("<i", y), x0, x1, y, min(y + lines - 1, y1)))
            if self.line_order == 1:
                blocks.reverse()  # decreasing y: the chunks are stored bottom-up
        out = []
        for head, bx0, bx1, by0, by1 in blocks:
            raw = self._raw(bx0, bx1, by0, by1)
            if self.compression == NONE:
                data = raw
            elif self.compression in (ZIPS, ZIP):
                data = zlib.compress(_reorder_predict(raw))
            elif self.compression == RLE:
                data = _rle(_reorder_predict(raw))
            elif self.compression == PXR24:
                data = self._pxr24(bx0, bx1, by0, by1)
            else:
                raise ValueError("compression")
            if len(data) >= len(raw):
                data = raw
            out.append((head, data, by0))
        self._chunks = out
        return out


def write_exr(path, parts):
    multipart = len(parts) > 1
    version = 2
    if multipart:
        version |= 0x1000
    elif parts[0].tiled:
        version |= 0x200
    head = struct.pack("<II", 20000630, version)
    for p in parts:
        head += p.header(multipart)
    if multipart:
        head += b"\0"
    tables_size = sum(len(p.chunks()) for p in parts) * 8
    pos = len(head) + tables_size
    tables = b""
    body = b""
    for pi, p in enumerate(parts):
        ch = p.chunks()
        offs = []
        for chead, data, y in ch:
            offs.append((y, pos))
            blob = (struct.pack("<i", pi) if multipart else b"") + chead + struct.pack("<i", len(data)) + data
            body += blob
            pos += len(blob)
        if not p.tiled:
            offs.sort()  # the offset table is always in increasing y
        tables += b"".join(struct.pack("<Q", o) for _, o in offs)
    with open(path, "wb") as f:
        f.write(head + tables + body)
