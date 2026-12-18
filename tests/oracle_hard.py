# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Decoder oracle for the hard codecs: OpenEXR, JPEG 2000 (JP2 / J2K / PGX),
WebP and JBIG2.

usage: python -I oracle_hard.py <xxvis_dump> <work dir> [filter] [--damage]

Every fixture is written by an independent tool (OpenCV's OpenEXR, ffmpeg,
Pillow's OpenJPEG / libwebp / libtiff) or from the format specification by the
writers in this folder (oracle_hard_exr.py, oracle_hard_jbig2.py), and the
pixels xxvis_dump decodes are compared with an independent decoder's pixels
(never with xxvis itself).  The tolerance per fixture is in the table printed
at the end of each line.

--damage: every fixture is also truncated at several points and hit with
random byte flips (fixed seed); xxvis_dump must exit 0 or 2 within 5 s.

Exit 0 when all fixtures pass, 1 otherwise, 77 when Pillow / numpy are missing.
"""
import os
import random
import sys

os.environ["OPENCV_IO_ENABLE_OPENEXR"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import numpy as np
    from PIL import Image
except ImportError:
    print("Pillow / numpy not installed: skipping")
    sys.exit(77)

FFMPEG = os.environ.get("XX_FFMPEG", r"C:\ProgramData\chocolatey\bin\ffmpeg.exe")


class Fixture:
    def __init__(self, name, path, expect, tol, why, frame=0, meta=None):
        self.name = name
        self.path = path
        self.expect = expect  # numpy uint8 (h, w, 4) or a callable returning it, or None (decode must merely succeed)
        self.tol = tol
        self.why = why
        self.frame = frame
        self.meta = meta  # dict of expected dump fields


def base_rgba(w=67, h=45):
    """The same test picture as oracle.py: gradients, an ellipse, a transparent box."""
    from PIL import ImageDraw
    im = Image.new("RGBA", (w, h))
    px = im.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = ((x * 255) // max(1, w - 1), (y * 255) // max(1, h - 1), (x * 7 + y * 3) & 255, (x * 3 + y * 11) & 255)
    d = ImageDraw.Draw(im)
    d.ellipse((5, 5, 40, 30), fill=(255, 0, 0, 255))
    d.rectangle((44, 8, 60, 40), fill=(0, 0, 0, 0))
    d.line((0, h - 1, w - 1, 0), fill=(255, 255, 255, 128), width=3)
    return im


def noise_rgba(w, h, seed=1):
    rng = np.random.RandomState(seed)
    return Image.fromarray(rng.randint(0, 256, (h, w, 4)).astype(np.uint8), "RGBA")


def photo_rgba(w=96, h=80, seed=3):
    """Smooth 'photographic' content with some texture: better for lossy codecs."""
    rng = np.random.RandomState(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)
    r = 128 + 100 * np.sin(x / 9.0) * np.cos(y / 7.0)
    g = 128 + 110 * np.sin((x + y) / 13.0)
    b = 128 + 90 * np.cos(x / 5.0 + y / 17.0)
    a = 255 * (0.5 + 0.5 * np.sin(x / 11.0) * np.sin(y / 9.0))
    img = np.stack([r, g, b, a], axis=2) + rng.normal(0, 6, (h, w, 4))
    img[10:30, 20:50, :3] = (250, 20, 30)
    img[40:60, 60:90, 3] = 0
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGBA")


from hard_run import capped


# --------------------------------------------------------------------------- compare

def compare(fx, dump, work):
    raw = os.path.join(work, "_out.raw")
    cmd = [dump, fx.path, raw]
    if fx.frame:
        cmd.append(str(fx.frame))
    rc, out = capped(cmd, timeout=120)
    out = out.strip()
    if rc == 124:
        return "FAIL", "xxvis_dump timed out"
    if rc != 0:
        return "FAIL", "xxvis: rc %d %s" % (rc, out[:200])
    fields = out.split()
    expect = fx.expect() if callable(fx.expect) else fx.expect
    if fx.meta:
        got = {"codec": fields[0], "frames": int(fields[3]), "canvas": (int(fields[4]), int(fields[5])), "x": int(fields[6]), "y": int(fields[7]),
               "delay": int(fields[8]), "dispose": int(fields[9])}
        for k, v in fx.meta.items():
            if got[k] != v:
                return "FAIL", "%s is %s, expected %s" % (k, got[k], v)
    if expect is None:
        return "PASS", "%s decoded (no pixel reference)" % fields[0]
    with open(raw, "rb") as f:
        head = f.readline().split()
        w, h = int(head[0]), int(head[1])
        data = np.frombuffer(f.read(), dtype=np.uint8)
    eh, ew = expect.shape[:2]
    if (w, h) != (ew, eh):
        return "FAIL", "size %dx%d, reference %dx%d" % (w, h, ew, eh)
    got = data.reshape(h, w, 4).astype(np.int32)
    ref = expect.astype(np.int32)
    diff = np.abs(got - ref).max(axis=2)
    both_clear = (got[:, :, 3] == 0) & (ref[:, :, 3] == 0)  # fully transparent: colour is irrelevant
    diff[both_clear] = 0
    worst = int(diff.max())
    bad = int((diff > fx.tol).sum())
    if bad:
        yy, xx = np.argwhere(diff > fx.tol)[0]
        return "FAIL", "%d pixels off (max %d, tolerance %d), first at (%d,%d) reference %s xxvis %s" % (
            bad, worst, fx.tol, xx, yy, tuple(int(v) for v in ref[yy, xx]), tuple(int(v) for v in got[yy, xx]))
    return "PASS", "%s max diff %d (tolerance %d: %s)" % (fields[0], worst, fx.tol, fx.why)


def damage(fx, dump, work, rng):
    """Truncations and byte flips: no crash, no hang."""
    with open(fx.path, "rb") as f:
        data = f.read()
    n = len(data)
    variants = []
    for cut in sorted(set([0, 1, 4, 11, 16, 33, n // 7, n // 3, n // 2, (n * 2) // 3, (n * 9) // 10, n - 9, n - 2, n - 1])):
        if 0 <= cut < n:
            variants.append(("cut%d" % cut, data[:cut]))
    for k in range(40):
        b = bytearray(data)
        flips = 1 + (k % 4) * 3
        for _ in range(flips):
            pos = rng.randrange(n) if k % 3 else rng.randrange(min(n, 96))  # every third variant damages the header
            b[pos] = rng.randrange(256) if k % 2 else b[pos] ^ (1 << rng.randrange(8))
        variants.append(("flip%d" % k, bytes(b)))
    bad = []
    ext = os.path.splitext(fx.path)[1]
    tmp = os.path.join(work, "_damaged" + ext)
    raw = os.path.join(work, "_damaged.raw")
    for label, blob in variants:
        with open(tmp, "wb") as f:
            f.write(blob)
        rc, _ = capped([dump, tmp, raw], timeout=5)
        if rc == 124:
            bad.append("%s hang" % label)
            with open(os.path.join(work, "hang_%s_%s%s" % (fx.name, label, ext)), "wb") as f:
                f.write(blob)
        elif rc not in (0, 2):
            bad.append("%s rc=%d" % (label, rc))
            with open(os.path.join(work, "crash_%s_%s%s" % (fx.name, label, ext)), "wb") as f:
                f.write(blob)
    return len(variants), bad


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    do_damage = any(a.startswith("--damage") for a in sys.argv)
    every = max([int(a.split("=")[1]) for a in sys.argv if a.startswith("--damage-every=")] + [1])
    seen_paths = set()
    dmg_index = 0
    if len(args) < 2:
        print(__doc__)
        return 1
    dump, work = os.path.abspath(args[0]), os.path.abspath(args[1])
    flt = args[2] if len(args) > 2 else ""
    os.makedirs(work, exist_ok=True)
    import oracle_hard_fixtures as fxs
    fixtures = []
    for gen in fxs.GENERATORS:
        if flt and not any(flt in tag or tag in flt for tag in gen.tags):
            continue
        try:
            fixtures += gen(work)
        except Exception as e:  # a missing tool: report, do not hide
            import traceback
            traceback.print_exc()
            print("GENERATOR %s failed: %s" % (gen.__name__, e))
            return 1
    passed = failed = 0
    dmg_total = dmg_bad = 0
    rng = random.Random(20261218)
    for fx in fixtures:
        if flt and flt not in fx.name:
            continue
        status, text = compare(fx, dump, work)
        print("%s %-34s %s" % (status, fx.name, text))
        if status == "PASS":
            passed += 1
        else:
            failed += 1
        if do_damage and fx.path not in seen_paths and (seen_paths.add(fx.path) or True) and (dmg_index := dmg_index + 1) % every == 0:
            n, bad = damage(fx, dump, work, rng)
            dmg_total += n
            dmg_bad += len(bad)
            if bad:
                print("DAMAGE %-32s %d of %d variants: %s" % (fx.name, len(bad), n, ", ".join(bad[:8])))
    print("oracle_hard: %d passed, %d failed" % (passed, failed))
    if do_damage:
        print("damaged input: %d variants, %d crashes or hangs" % (dmg_total, dmg_bad))
    return 1 if failed or dmg_bad else 0


if __name__ == "__main__":
    sys.exit(main())
