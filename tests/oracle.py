# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Decoder oracle: Pillow writes fixtures, xxvis_dump decodes them, pixels
are compared with Pillow's own RGBA decode.

usage: python -I oracle.py <xxvis_dump> <work dir> [filter]

Exit 0 when every fixture whose format xxvis decodes matches, 1 on a
mismatch, 77 when Pillow is missing.  Fixtures whose format has no xxvis
codec yet are listed as SKIP and do not fail the run.
"""
import os
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from layered_capped import capped

try:
    from PIL import Image, ImageDraw
except ImportError:
    print("Pillow not installed: skipping")
    sys.exit(77)


def base_image(w=67, h=45):
    im = Image.new("RGBA", (w, h))
    px = im.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = ((x * 255) // (w - 1), (y * 255) // (h - 1), (x * 7 + y * 3) & 255, (x * 3 + y * 11) & 255)
    d = ImageDraw.Draw(im)
    d.ellipse((5, 5, 40, 30), fill=(255, 0, 0, 255))
    d.rectangle((44, 8, 60, 40), fill=(0, 0, 0, 0))
    d.line((0, h - 1, w - 1, 0), fill=(255, 255, 255, 128), width=3)
    return im


# (name, extension, mode, save kwargs, tolerance)  mode None = keep RGBA
FIXTURES = [
    ("bmp_1", "bmp", "1", {}, 0),
    ("bmp_4", "bmp", "P4", {}, 0),
    ("bmp_8", "bmp", "P", {}, 0),
    ("bmp_8_rle", "bmp", "P", {"compression": 1}, 0),
    ("bmp_gray", "bmp", "L", {}, 0),
    ("bmp_24", "bmp", "RGB", {}, 0),
    ("bmp_32", "bmp", "RGBA", {}, 0),
    ("png_gray1", "png", "1", {}, 0),
    ("png_gray8", "png", "L", {}, 0),
    ("png_gray16", "png", "I;16", {}, 0),
    ("png_la", "png", "LA", {}, 0),
    ("png_rgb", "png", "RGB", {}, 0),
    ("png_rgba", "png", "RGBA", {}, 0),
    ("png_pal", "png", "P", {}, 0),
    ("png_pal_trns", "png", "PA", {}, 0),
    ("png_interlaced", "png", "RGBA", {"interlace": 1}, 0),
    ("png_rgb_interlaced", "png", "RGB", {"interlace": 1}, 0),
    ("png_rgb_level0", "png", "RGB", {"compress_level": 0}, 0),
    ("ppm", "ppm", "RGB", {}, 0),
    ("pgm", "pgm", "L", {}, 0),
    ("pbm", "pbm", "1", {}, 0),
    ("gif", "gif", "P", {}, 0),
    ("gif_trns", "gif", "PA", {}, 0),
    ("gif_interlace", "gif", "P", {"interlace": True}, 0),
    ("tga_rgb", "tga", "RGB", {}, 0),
    ("tga_rgba", "tga", "RGBA", {}, 0),
    ("tga_rgba_rle", "tga", "RGBA", {"compression": "tga_rle"}, 0),
    ("tga_gray", "tga", "L", {}, 0),
    ("tga_pal", "tga", "P", {}, 0),
    ("pcx_rgb", "pcx", "RGB", {}, 0),
    ("pcx_pal", "pcx", "P", {}, 0),
    ("pcx_1", "pcx", "1", {}, 0),
    ("pcx_gray", "pcx", "L", {}, 0),
    ("ico", "ico", "RGBA", {"sizes": [(32, 32)]}, 0),
    ("sgi_rgb", "sgi", "RGB", {}, 0),
    ("sgi_rgba", "sgi", "RGBA", {}, 0),
    ("sgi_gray", "sgi", "L", {}, 0),
    ("ras_rgb", "ras", "RGB", {}, 0),
    ("xbm", "xbm", "1", {}, 0),
    ("qoi_rgb", "qoi", "RGB", {}, 0),
    ("qoi_rgba", "qoi", "RGBA", {}, 0),
    ("tif_rgb", "tif", "RGB", {}, 0),
    ("tif_rgba", "tif", "RGBA", {}, 0),
    ("tif_lzw", "tif", "RGB", {"compression": "tiff_lzw"}, 0),
    ("tif_deflate", "tif", "RGBA", {"compression": "tiff_adobe_deflate"}, 0),
    ("tif_packbits", "tif", "RGB", {"compression": "packbits"}, 0),
    ("tif_gray", "tif", "L", {}, 0),
    ("tif_pal", "tif", "P", {}, 0),
    ("tif_1", "tif", "1", {}, 0),
    ("dds_rgba", "dds", "RGBA", {}, 0),
    ("dds_dxt1", "dds", "RGB", {"pixel_format": "DXT1"}, 0),
    ("dds_dxt5", "dds", "RGBA", {"pixel_format": "DXT5"}, 0),
    ("jpg_baseline", "jpg", "RGB", {"quality": 90}, 6),
    ("jpg_gray", "jpg", "L", {"quality": 90}, 6),
    ("jpg_progressive", "jpg", "RGB", {"quality": 90, "progressive": True}, 6),
    ("jpg_444", "jpg", "RGB", {"quality": 95, "subsampling": 0}, 6),
    ("jpg_422", "jpg", "RGB", {"quality": 95, "subsampling": 1}, 8),
    ("jpg_restart", "jpg", "RGB", {"quality": 85, "restart_marker_blocks": 3}, 6),
    ("jpg_cmyk", "jpg", "CMYK", {"quality": 95}, 8),
    ("im", "im", "RGB", {}, 0),
    ("hdr_skip", "hdr", None, {}, 0),
]


def convert(im, mode):
    if mode is None:
        return im
    if mode == "P4":
        return im.convert("RGB").quantize(16)
    if mode == "P":
        return im.convert("RGB").quantize(200)
    if mode == "PA":
        p = im.convert("RGB").quantize(200)
        p.info["transparency"] = 0
        return p
    if mode == "I;16":
        return im.convert("L").point(lambda v: v * 257, "I").convert("I;16")
    return im.convert(mode)


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    dump, work = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    flt = sys.argv[3] if len(sys.argv) > 3 else ""
    os.makedirs(work, exist_ok=True)
    base = base_image()
    failed = passed = skipped = 0
    for name, ext, mode, kw, tol in FIXTURES:
        if flt and flt not in name:
            continue
        path = os.path.join(work, name + "." + ext)
        try:
            im = convert(base, mode)
            if mode is None:
                raise ValueError("no Pillow writer")
            im.save(path, **kw)
        except Exception as e:  # Pillow cannot write this variant
            print("SKIP %-22s Pillow cannot write: %s" % (name, e))
            skipped += 1
            continue
        raw = os.path.join(work, name + ".raw")
        r = capped([dump, path, raw], raw + '.log')
        out = r.stdout.decode(errors='replace').strip()
        if r.returncode == 2 and ("unknown format" in out or "no decoder" in out):
            print("SKIP %-22s no xxvis codec (%s)" % (name, out))
            skipped += 1
            continue
        if r.returncode != 0:
            print("FAIL %-22s xxvis (exit %s): %s" % (name, r.returncode, out))
            failed += 1
            continue
        ref = Image.open(path)
        ref.seek(0)
        if ref.mode.startswith("I;16") or ref.mode == "I":
            # Pillow clips 16-bit samples to 255; xxvis keeps the high byte
            ref = Image.frombytes("L", ref.size, bytes(max(0, min(255, int(v) >> 8))
                                                      for v in ref.get_flattened_data()))
        ref = ref.convert("RGBA")
        reference_size = ref.size
        refb = ref.tobytes()
        with open(raw, "rb") as f:
            head = f.readline().split()
            w, h = int(head[0]), int(head[1])
            data = f.read()
        if (w, h) != reference_size:
            print("FAIL %-22s size %dx%d, Pillow %dx%d" % (name, w, h, reference_size[0], reference_size[1]))
            failed += 1
            continue
        worst = 0
        bad = 0
        first = None
        for i in range(0, len(refb), 4):
            a = refb[i:i + 4]
            b = data[i:i + 4]
            if a[3] == 0 and b[3] == 0:
                continue  # fully transparent: colour is irrelevant
            d = max(abs(a[k] - b[k]) for k in range(4))
            if d > worst:
                worst = d
            if d > tol:
                bad += 1
                if first is None:
                    first = (i // 4 % w, i // 4 // w, tuple(a), tuple(b))
        if bad:
            print("FAIL %-22s %d pixels off (max %d, tolerance %d), first at %s Pillow %s xxvis %s" % (name, bad, worst, tol, first[:2], first[2], first[3]))
            failed += 1
        else:
            print("PASS %-22s %s (max diff %d)" % (name, out.split()[0], worst))
            passed += 1
    print("oracle: %d passed, %d failed, %d skipped" % (passed, failed, skipped))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
