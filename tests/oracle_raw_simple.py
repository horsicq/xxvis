# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Independent format-spec fixtures for PFM/PIX/MTV/AVS/Softimage PIC.

Usage: python -I oracle_raw_simple.py <xxvis_dump.exe> <work-directory> [filter]
Lossless comparisons use tolerance zero, including high-byte 16-bit reduction.
PFM uses a documented linear clamp/round display policy. FFmpeg verifies PIX
RGBA and PFM floats; Pillow additionally verifies gray PFM float orientation.
MTV, AVS and PIC use spec-written fixtures with known source pixels, as the
installed Pillow/FFmpeg have no decoder for those image formats.
FFmpeg reference reads have a thirty second timeout; codec/damage calls
have a five second timeout. Damage tests require only
clean success/failure, since some changed byte streams remain valid images.
"""
import math
import os
from pathlib import Path
import random
import struct
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from raw_capped import run as capped_run

FFMPEG = r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"


def pattern(w, h, alpha=False, uniform=False):
    return [((y * 61 if uniform else (x // 3 * 43 + y * 61)) & 255,
             (y * 23 if uniform else (x // 3 * 17 + y * 23)) & 255,
             (y * 89 if uniform else (x // 3 * 101 + y * 89)) & 255,
             (x // 3 * 19 + y * 31) & 255 if alpha else 255)
            for y in range(h) for x in range(w)]


def rgba(px):
    return bytes(c for p in px for c in p)


def pfm(w, h, channels, little, scale=1, special=False, comments=False):
    values = [[((x * 3 + y * 7 + c * 11) % 17 - 2) / 16 for c in range(channels)]
              for y in range(h) for x in range(w)]
    if special:
        values[0] = [float("nan")] * channels
        values[1] = [float("inf")] * channels
        values[2] = [-float("inf")] * channels
    head = (b"PF\n" if channels == 3 else b"Pf\n")
    if comments:
        head += b"# dimensions comment\n"
    head += f"{w} {h}\n{('-' if little else '')}{scale}.0\n".encode()
    data = b"".join(struct.pack(("<" if little else ">") + "f" * channels, *values[y*w+x])
                    for y in reversed(range(h)) for x in range(w))
    def display(v):
        v /= scale
        return 0 if math.isnan(v) or v <= 0 else 255 if v >= 1 else int(v * 255 + 0.5)
    pixels = []
    for v in values:
        v = list(map(display, v))
        pixels.append(tuple((v * 3 if channels == 1 else v) + [255]))
    return head + data, pixels, values


def pix(w, h, gray=False):
    px = pattern(w, h)
    if gray:
        px = [(p[0],) * 3 + (255,) for p in px]
    out = bytearray(struct.pack(">5H", w, h, 11, 23, 8 if gray else 24))
    for y in range(h):
        x = 0
        while x < w:
            run = 1
            while run < min(255, w-x) and px[y*w+x+run] == px[y*w+x]:
                run += 1
            r, g, b, _ = px[y*w+x]
            out += bytes([run, b] if gray else [run, b, g, r])
            x += run
    return bytes(out), px


def pic(w, h, packets, alpha=False, uniform=False, version=1.0):
    px = pattern(w, h, alpha, uniform)
    out = bytearray(struct.pack(">If", 0x5380F634, version) + b"independent PIC specification fixture".ljust(80, b"\0") + b"PICT")
    out += struct.pack(">HHfHH", w, h, 1.0, 3, 0)
    for i, (bits, typ, mask) in enumerate(packets):
        out += bytes([int(i + 1 < len(packets)), bits, typ, mask])
    for y in range(h):
        for bits, typ, mask in packets:
            samples = []
            for x in range(w):
                v = [px[y*w+x][k] for k in range(4) if mask & (128 >> k)]
                samples.append(bytes(v) if bits == 8 else b"".join(struct.pack(">H", (c << 8) | (((0 if uniform else x // 3) + y * 13) & 255)) for c in v))
            x = 0
            if typ == 0:
                out += b"".join(samples)
                continue
            while x < w:
                # Preserve varying low 16-bit bytes in literals; repeated packet
                # values only form runs where every encoded sample agrees.
                run = 1
                while x + run < w and samples[x+run] == samples[x] and run < 65535:
                    run += 1
                if typ == 1:
                    run = min(run, 255)
                    out += bytes([run]) + samples[x]
                elif run > 1:
                    out += (bytes([run+127]) if run <= 128 else b"\x80" + struct.pack(">H", run)) + samples[x]
                else:
                    run = min(3, w-x)
                    out += bytes([run-1]) + b"".join(samples[x:x+run])
                x += run
    return bytes(out), px


def fixtures():
    for c in (1, 3):
        for little in (False, True):
            data, px, values = pfm(7, 3, c, little)
            yield f"pfm_{c}_{'le' if little else 'be'}", "pfm", 7, 3, data, px, 1, ("pfm", c, values, 1)
    for scale, special, comments in ((2, False, False), (1, True, False), (1, False, True)):
        data, px, values = pfm(7, 3, 1, True, scale, special, comments)
        yield f"pfm_scale{scale}_special{special}_comments{comments}", "pfm", 7, 3, data, px, 1, (("pfm", 1, values, scale) if not special and not comments else None)
    for gray in (False, True):
        for w in (7, 259):
            data, px = pix(w, 3, gray)
            yield f"pix_{'gray' if gray else 'rgb'}_{w}", "pix", w, 3, data, px, 1, ("pix",)
    for ext in ("mtv", "avs"):
        for seq in (False, True):
            px = pattern(7, 3, ext == "avs")
            if ext == "mtv":
                data = b"7 3\r\n" + bytes(c for p in px for c in p[:3])
                second = b"1 1\n\xff\x20\x80"
            else:
                data = struct.pack(">II", 7, 3) + bytes(c for p in px for c in (p[3], *p[:3]))
                second = struct.pack(">II", 1, 1) + b"\x80\xff\x20\x80"
            yield f"{ext}_{'sequence' if seq else 'single'}", ext, 7, 3, data + (second if seq else b""), px, 2 if seq else 1, None
    profiles = [
        ("rgb_raw8", 7, [(8, 0, 0xe0)], False, False, 1.0),
        ("rgba_raw8", 7, [(8, 0, 0xf0)], True, False, 1.6),
        ("rgb_pure8", 7, [(8, 1, 0xe0)], False, False, 1.0),
        ("rgba_split", 7, [(8, 2, 0xe0), (8, 1, 0x10)], True, False, 1.0),
        ("rgba_four", 7, [(8, 0, 0x80), (8, 1, 0x40), (8, 2, 0x20), (8, 0, 0x10)], True, False, 1.0),
        ("rgb_extended", 260, [(8, 2, 0xe0)], False, True, 1.0),
        ("rgb_pure255", 260, [(8, 1, 0xe0)], False, True, 1.0),
        ("rgba_raw16", 7, [(16, 0, 0xf0)], True, False, 1.6),
        ("rgb_extended16", 260, [(16, 2, 0xe0)], False, True, 1.0),
        ("rgba_mixed16", 7, [(16, 2, 0xe0), (16, 1, 0x10)], True, False, 1.0),
        ("rgb_mixeddepth", 7, [(8, 1, 0x80), (16, 0, 0x60)], False, False, 1.0),
    ]
    for name, w, packets, alpha, uniform, version in profiles:
        data, px = pic(w, 3, packets, alpha, uniform, version)
        yield "pic_" + name, "pic", w, 3, data, px, 1, None


def independent(path, ref, expected, w, h):
    if ref is None:
        return "spec source pixels"
    if ref[0] == "pix":
        r = capped_run([FFMPEG, "-v", "error", "-threads", "1", "-c:v", "alias_pix", "-i", str(path), "-frames:v", "1", "-threads", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"], capture_output=True, timeout=30)
        if r.returncode or r.stdout != expected:
            raise AssertionError("FFmpeg PIX disagrees: " + r.stderr.decode(errors="replace"))
        return "FFmpeg RGBA exact"
    _, channels, values, scale = ref
    r = capped_run([FFMPEG, "-v", "error", "-threads", "1", "-i", str(path), "-frames:v", "1", "-threads", "1", "-f", "rawvideo", "-pix_fmt", "grayf32le" if channels == 1 else "gbrpf32le", "pipe:1"], capture_output=True, timeout=30)
    if r.returncode or len(r.stdout) != w*h*channels*4:
        raise AssertionError("FFmpeg PFM failure: " + r.stderr.decode(errors="replace"))
    actual = struct.unpack("<" + "f"*(w*h*channels), r.stdout)
    target = [values[i][k if channels == 3 else 0] / scale for k in ((1, 2, 0) if channels == 3 else (0,)) for i in range(w*h)]
    if tuple(target) != actual:
        raise AssertionError("FFmpeg PFM float samples/orientation disagree")
    if channels == 1:
        from PIL import Image
        im = Image.open(path)
        if list(im.get_flattened_data()) != [v[0] for v in values]:
            raise AssertionError("Pillow PFM float samples/orientation disagree")
    return "FFmpeg float exact" + (" + Pillow" if channels == 1 else "")


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    dump = os.path.abspath(sys.argv[1])
    work = Path(sys.argv[2]).resolve()
    work.mkdir(parents=True, exist_ok=True)
    flt = sys.argv[3] if len(sys.argv) > 3 else ""
    rng = random.Random(932979978)
    passed = failed = damaged = 0
    for name, ext, w, h, data, px, count, ref in fixtures():
        if flt and flt not in name:
            continue
        path, out = work/(name + "." + ext), work/(name + ".raw")
        path.write_bytes(data)
        try:
            expected = rgba(px)
            source = independent(path, ref, expected, w, h)
            r = capped_run([dump, str(path), str(out)], capture_output=True, timeout=5)
            if r.returncode:
                raise AssertionError("decode failed: " + r.stdout.decode(errors="replace") + r.stderr.decode(errors="replace"))
            header, raw = out.read_bytes().split(b"\n", 1)
            if header != f"{w} {h}".encode() or raw != expected:
                first = next((i for i, (a, b) in enumerate(zip(raw, expected)) if a != b), None)
                raise AssertionError(f"RGBA mismatch first byte {first}, lengths {len(raw)}/{len(expected)}")
            if int(r.stdout.split()[3]) != count:
                raise AssertionError("frame count mismatch")
            if count > 1:
                second = capped_run([dump, str(path), str(out), "1"], capture_output=True, timeout=5)
                if second.returncode:
                    raise AssertionError("frame 1 decode failed")
                head2, raw2 = out.read_bytes().split(b"\n", 1)
                want2 = bytes([255, 32, 128, 128 if ext == "avs" else 255])
                if head2 != b"1 1" or raw2 != want2:
                    raise AssertionError("frame 1 pixels mismatch")
            print(f"PASS {name}: {source}; tolerance 0; frames {count}")
            passed += 1
            cuts = sorted({0, 1, 2, 8, 10, len(data)//4, len(data)//2, len(data)-1})
            variants = [data[:cut] for cut in cuts if cut < len(data)]
            for _ in range(8):
                b = bytearray(data)
                for _ in range(1 + rng.randrange(3)):
                    b[rng.randrange(len(b))] ^= 1 << rng.randrange(8)
                variants.append(bytes(b))
            for changed in variants:
                bad = work/("damaged_" + name + "." + ext)
                bad.write_bytes(changed)
                result = capped_run([dump, str(bad), str(out)], capture_output=True, timeout=5)
                if result.returncode not in (0, 2):
                    raise AssertionError(f"damaged input crashed: exit {result.returncode}")
                damaged += 1
        except Exception as e:
            print(f"FAIL {name}: {e}")
            failed += 1
    print(f"simple oracle: {passed} fixtures passed, {failed} failed, {damaged} damaged inputs clean (5s timeout each)")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
