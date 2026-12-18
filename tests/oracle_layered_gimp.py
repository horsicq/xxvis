# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""GIMP fixtures: exact Pillow GBR pixels and specification PAT/GIH/XCF bytes.

XCF expected images use Pillow's independent alpha compositor. The XCF
container/tile fixture writer follows the published XCF structure, not the C
decoder. All cases are lossless and require zero pixel tolerance.
"""
import struct
import zlib
from PIL import Image


def u32(v):
    return struct.pack(">I", v & 0xFFFFFFFF)


def pattern(w, h, channels):
    return bytes((x * 53 + y * 31 + c * 71) & 255
                 for y in range(h) for x in range(w) for c in range(channels))


def rgba(raw, channels):
    mode = {1: "L", 2: "LA", 3: "RGB", 4: "RGBA"}[channels]
    return Image.frombytes(mode, (len(raw) // channels, 1), raw).convert("RGBA").tobytes()


def gbr(w, h, channels, raw, version=2):
    name = b"oracle brush\0"
    fixed = 20 if version == 1 else 28
    head = b"".join(u32(v) for v in (fixed + len(name), version, w, h, channels))
    if version == 2:
        head += b"GIMP" + u32(25)
    return head + name + raw


def prop(kind, payload=b""):
    return u32(kind) + u32(len(payload)) + payload


def xcf(w, h, base, layers, compression=1, version=0, palette=None, extended=False):
    """Layers are in top-to-bottom order and carry raw stored sample bytes."""
    ptr_size = 8 if version >= 11 else 4
    pack_ptr = lambda v: struct.pack(">Q" if ptr_size == 8 else ">I", v)
    data = bytearray(b"gimp xcf " + (b"file\0" if version == 0 else f"v{version:03}\0".encode()))
    data += u32(w) + u32(h) + u32(base)
    if version >= 4:
        data += u32(0 if version == 4 else 150)
    data += prop(17, bytes([compression]))
    if palette is not None:
        data += prop(1, u32(len(palette) // 3) + palette)
    data += prop(0)
    directory = len(data)
    data += bytes(ptr_size * (len(layers) + 2))

    def patch(at, value):
        data[at:at + ptr_size] = pack_ptr(value)

    def encode_rle(tile, bpp):
        out = bytearray()
        for c in range(bpp):
            plane = tile[c::bpp]
            if extended:
                if len(set(plane)) == 1:
                    out += bytes([127]) + struct.pack(">H", len(plane)) + plane[:1]
                else:
                    out += bytes([128]) + struct.pack(">H", len(plane)) + plane
            else:
                at = 0
                while at < len(plane):
                    run = 1
                    while at + run < len(plane) and run < 127 and plane[at + run] == plane[at]:
                        run += 1
                    if run > 1:
                        out += bytes([run - 1, plane[at]])
                        at += run
                    else:
                        count = min(127, len(plane) - at)
                        out += bytes([256 - count]) + plane[at:at + count]
                        at += count
        return out

    def hierarchy(lw, lh, bpp, raw):
        start = len(data)
        data.extend(u32(lw) + u32(lh) + u32(bpp))
        level_ptr = len(data)
        data.extend(bytes(ptr_size * 2))
        patch(level_ptr, len(data))
        data.extend(u32(lw) + u32(lh))
        tiles = ((lw + 63) // 64) * ((lh + 63) // 64)
        table = len(data)
        data.extend(bytes(ptr_size * (tiles + 1)))
        i = 0
        for ty in range(0, lh, 64):
            for tx in range(0, lw, 64):
                tw, th = min(64, lw - tx), min(64, lh - ty)
                tile = b"".join(raw[((ty + y) * lw + tx) * bpp:((ty + y) * lw + tx + tw) * bpp]
                                for y in range(th))
                patch(table + i * ptr_size, len(data))
                data.extend(tile if compression == 0 else encode_rle(tile, bpp) if compression == 1 else zlib.compress(tile))
                i += 1
        return start

    for i, layer in enumerate(layers):
        patch(directory + i * ptr_size, len(data))
        lw, lh = layer.get("size", (w, h))
        kind = layer["type"]
        bpp = 3 + (kind & 1) if kind < 2 else 1 + (kind & 1)
        name = f"layer {i}".encode() + b"\0"
        data += u32(lw) + u32(lh) + u32(kind) + u32(len(name)) + name
        if layer.get("float_opacity_first"):
            data += prop(33, struct.pack(">f", layer["float_opacity"]))
        data += prop(6, u32(layer.get("opacity", 255)))
        data += prop(7, u32(layer.get("mode", 0)))
        data += prop(8, u32(layer.get("visible", 1)))
        ox, oy = layer.get("offset", (0, 0))
        data += prop(15, u32(ox) + u32(oy))
        if "composite_space" in layer:
            data += prop(36, u32(layer["composite_space"]))
        if "blend_space" in layer:
            data += prop(37, u32(layer["blend_space"]))
        if "float_opacity" in layer and not layer.get("float_opacity_first"):
            data += prop(33, struct.pack(">f", layer["float_opacity"]))
        data += prop(0)
        hp = len(data)
        data += bytes(ptr_size * 2)
        if not layer.get("empty_hierarchy"):
            patch(hp, hierarchy(lw, lh, bpp, layer["raw"]))
        if "mask" in layer:
            patch(hp + ptr_size, len(data))
            data += u32(lw) + u32(lh) + u32(5) + b"mask\0" + prop(0)
            mp = len(data)
            data += bytes(ptr_size)
            patch(mp, hierarchy(lw, lh, 1, layer["mask"]))
    return bytes(data)


def composite(w, h, layers, palette=None):
    result = Image.new("RGBA", (w, h))
    for layer in reversed(layers):
        if not layer.get("visible", 1):
            continue
        lw, lh = layer.get("size", (w, h))
        kind, raw = layer["type"], layer["raw"]
        if kind >= 4:
            bpp = 1 + (kind & 1)
            indices = raw[::bpp]
            pix = bytearray()
            for i, value in enumerate(indices):
                pix += palette[value * 3:value * 3 + 3]
                pix.append(raw[i * 2 + 1] if bpp == 2 else 255)
            image = Image.frombytes("RGBA", (lw, lh), bytes(pix))
        else:
            mode = {0: "RGB", 1: "RGBA", 2: "L", 3: "LA"}[kind]
            image = Image.frombytes(mode, (lw, lh), raw).convert("RGBA")
        alpha = image.getchannel("A")
        opacity = (int(layer["float_opacity"] * 255 + 0.5) if "float_opacity" in layer
                   else layer.get("opacity", 255))
        alpha = alpha.point(lambda value: (value * opacity + 127) // 255)
        if "mask" in layer:
            alpha = Image.frombytes("L", (lw, lh), bytes((a * m + 127) // 255
                                    for a, m in zip(alpha.tobytes(), layer["mask"])))
        image.putalpha(alpha)
        # Pillow alpha_composite clips layers at negative/outside offsets.
        result.alpha_composite(image, dest=layer.get("offset", (0, 0)))
    return result.tobytes()


def fixtures():
    for version, channels in ((1, 1), (1, 4), (2, 1), (2, 4)):
        w, h = 7, 3
        raw = pattern(w, h, channels)
        encoded = gbr(w, h, channels, raw, version)
        expected = rgba(raw, channels)  # independently cross-checked by capped Pillow
        yield (f"gbr_v{version}_{channels}ch", "gbr", encoded, w, h, [expected], "pillow")
    for channels in range(1, 5):
        w, h = 5, 3
        raw = pattern(w, h, channels)
        name = b"oracle pattern\0"
        encoded = b"".join(u32(v) for v in (24 + len(name), 1, w, h, channels)) + b"GPAT" + name + raw
        yield (f"pat_{channels}ch", "pat", encoded, w, h, [rgba(raw, channels)], "spec")
    frames, records = [], []
    for channels in (1, 4, 1):
        raw = pattern(5, 3, channels)
        records.append(gbr(5, 3, channels, raw))
        frames.append(rgba(raw, channels))
    encoded = b"oracle hose\n3 ncells:3 cellwidth:5 cellheight:3 step:100 dim:1 cols:3 rows:1 placement:constant rank0:3 sel0:incremental\n" + b"".join(records)
    yield ("gih_multiframe", "gih", encoded, 5, 3, frames, "spec")

    for kind in range(6):
        w, h = 7, 3
        bpp = 3 + (kind & 1) if kind < 2 else 1 + (kind & 1)
        raw = pattern(w, h, bpp)
        palette = None
        if kind >= 4:
            palette = bytes([255, 0, 10, 0, 255, 20, 0, 0, 255, 240, 240, 240])
            raw = bytes((value % 4 if i % bpp == 0 else value) for i, value in enumerate(raw))
        layers = [{"type": kind, "raw": raw}]
        for compression in (0, 1, 2):
            version = 8 if compression == 2 else 0
            encoded = xcf(w, h, kind // 2, layers, compression, version, palette)
            expected = composite(w, h, layers, palette)
            yield (f"xcf_type{kind}_comp{compression}", "xcf", encoded, w, h, [expected], "spec")

    w, h = 65, 67
    layers = [{"type": 1, "raw": pattern(w, h, 4)}]
    for compression in (0, 1, 2):
        encoded = xcf(w, h, 0, layers, compression, 11, extended=True)
        yield (f"xcf_tiles64_comp{compression}_64bit", "xcf", encoded, w, h, [composite(w, h, layers)], "spec")

    w, h = 5, 4
    layers = [
        {"type": 1, "size": (4, 3), "offset": (-1, 1), "opacity": 127,
         "raw": bytes([200, 30, 70, 255]) * 12, "mask": bytes([0, 128, 255, 255]) * 3},
        {"type": 0, "visible": 0, "raw": bytes([0, 255, 0]) * (w * h), "mode": 3},
        {"type": 0, "raw": bytes([20, 60, 120]) * (w * h)}]
    for version in (0, 3, 4, 5, 11, 13):
        encoded = xcf(w, h, 0, layers, 1, version, extended=True)
        yield (f"xcf_layers_mask_offset_v{version}", "xcf", encoded, w, h, [composite(w, h, layers)], "spec")
    layers = [{"type": 1, "mode": 28, "composite_space": 2, "opacity": 127,
               "float_opacity": 1.0, "float_opacity_first": True, "raw": pattern(3, 2, 4)}]
    encoded = xcf(3, 2, 0, layers, 2, 11)
    yield ("xcf_modern_normal_nonlinear", "xcf", encoded, 3, 2, [composite(3, 2, layers)], "spec")
    layers = [{"type": 1, "raw": bytes(3 * 2 * 4), "empty_hierarchy": True}]
    encoded = xcf(3, 2, 0, layers, 1)
    yield ("xcf_empty_hierarchy", "xcf", encoded, 3, 2, [bytes(3 * 2 * 4)], "spec")


def rejection_fixtures():
    """Structurally formed files which must return unsupported, not pixels."""
    for mode in (3, 28):
        layers = [{"type": 1, "mode": mode, "raw": bytes([200, 80, 20, 255]) * 6}]
        yield (f"xcf_unsupported_mode{mode}", "xcf", xcf(3, 2, 0, layers, 1, 11))
    layers = [{"type": 1, "raw": bytes([200, 80, 20, 255]) * 6}]
    encoded = bytearray(xcf(3, 2, 0, layers, 1))
    encoded[34] = 3  # compression property payload (fractal)
    yield ("xcf_unsupported_fractal", "xcf", bytes(encoded))
    layers = [{"type": 1, "blend_space": 1, "raw": bytes([200, 80, 20, 255]) * 6}]
    yield ("xcf_unsupported_linear_blend_space", "xcf", xcf(3, 2, 0, layers, 1, 11))
    layers = [{"type": 1, "float_opacity": 0.5, "raw": bytes([200, 80, 20, 255]) * 6}]
    yield ("xcf_unsupported_fractional_float_opacity", "xcf", xcf(3, 2, 0, layers, 1, 11))
