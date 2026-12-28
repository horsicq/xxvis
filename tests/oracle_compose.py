# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Oracle for xxvis_frame_pixels / xxvis_compose_frame (via xxvis_dump --compose N).

Still multi-image files (ICO sizes, TIFF pages of different sizes, DCX pages, DDS mipmaps, PSD layers)
must come back
as the requested frame unchanged, at its own size; real animations (GIF disposal modes, APNG blend /
dispose, WebP ANMF, FLI / FLC) must be composed the way Pillow's seek() shows them.

The reference is Pillow (Image.open + seek / ico size), never xxfclib.  DDS mipmaps have no reader
that exposes levels > 0, so the generated DDS is written from the spec with known pixels (level 0 is
also checked against Pillow to prove the fixture is valid).

Pixel comparison: exact (tolerance 0) except where a case states otherwise.  Pixels with alpha 0 match
whatever their RGB is (a transparent pixel has no colour; Pillow keeps the palette RGB there).

Every decoder run goes through capped_run.py.  Usage:
    python -I oracle_compose.py <xxvis_dump> <work_dir> [filter] [--corpus DIR] [--ffmpeg EXE]
The optional Pillow sample corpus defaults to XXVIS_PILLOW_CORPUS. FFmpeg defaults to
XXVIS_FFMPEG or a PATH lookup; --no-ffmpeg disables alternate references. Generated
fixtures are deterministic for the same Pillow build and need no external corpus.
Exit 0 all comparisons pass, 1 failures, 77 missing Pillow/limits or no comparisons.
"""
import argparse
import io
import os
import shutil
import stat
import struct
import subprocess
import sys

try:
    from PIL import Image, ImageDraw, features
except ModuleNotFoundError as exc:  # pragma: no cover
    if exc.name != "PIL":
        raise
    print("SKIP: Pillow not installed")
    sys.exit(77)

HERE = os.path.dirname(os.path.abspath(__file__))
CAPPED_RUN = os.path.join(HERE, "capped_run.py")
MAX_FRAMES = 48  # frames checked per file (long FLI files: the first ones)
# Known divergences, unchanged by this test's subject (they fail the same before and after the
# still / animation split): printed as KNOWN, not counted as failures.
KNOWN = {
    # Frame 0 declares a transparent index, frame 1 (disposal 2) does not.  xxvis restores disposal-2
    # areas to transparent once the image has alpha (what browsers do for every disposal-2 frame);
    # ffmpeg restores them to the opaque global background colour (GIF89a), Pillow to the disposing
    # frame's local palette entry 0 (black).  The two references disagree with each other too.
    "gif_dispose_bgnd_rgba_2": "GIF disposal 2 with alpha: transparent (xxvis) vs background colour (ffmpeg) / black (Pillow)",
    "gif_dispose_bgnd_rgba_3": "same",
    "gif_dispose_bgnd_rgba_4": "same",
}


def run_capped(cmd, out_file, mem_mb=2048, timeout=60, max_out_mb=32):
    r = subprocess.run([sys.executable, "-I", CAPPED_RUN, "--mem-mb", str(mem_mb), "--timeout", str(timeout),
                        "--out", out_file, "--max-out-mb", str(max_out_mb), "--"] + cmd, stdin=subprocess.DEVNULL)
    txt = ""
    if os.path.exists(out_file):
        with open(out_file, "rb") as f:
            txt = f.read(65536).decode(errors="replace")
    return r.returncode, txt


def dump(exe, path, work, tag, frame, mode="--compose"):
    raw = os.path.join(work, tag + ".raw")
    log = os.path.join(work, tag + ".log")
    if os.path.exists(raw):
        os.remove(raw)
    rc, txt = run_capped([exe, mode, str(frame), path, raw], log)
    if rc != 0 or not os.path.exists(raw):
        return rc, txt.strip(), None, None, 0
    count = 0
    first = txt.strip().splitlines()[0].split() if txt.strip() else []
    if len(first) >= 4 and first[3].isdigit():
        count = int(first[3])
    with open(raw, "rb") as f:
        hdr = f.readline(128).split()
        w, h = int(hdr[0]), int(hdr[1])
        body = f.read(w * h * 4 + 4)
    return 0, txt.strip(), (w, h), body, count


class ReferenceFailure(Exception):
    pass


def ffmpeg_frames(executable, path, work, tag, size, count):
    """The first count composed RGBA frames; a configured reader failure is an error."""
    raw = os.path.join(work, tag + "_ffmpeg.raw")
    if os.path.exists(raw):
        os.remove(raw)
    rc, text = run_capped([executable, "-y", "-v", "error", "-threads", "1", "-i", path,
                        "-threads", "1", "-fps_mode", "passthrough", "-frames:v", str(count),
                        "-f", "rawvideo", "-pix_fmt", "rgba", raw], os.path.join(work, tag + "_ffmpeg.log"))
    if rc != 0 or not os.path.exists(raw):
        raise ReferenceFailure(f"ffmpeg rc={rc}, output missing={not os.path.exists(raw)}: {text[:200]}")
    n = size[0] * size[1] * 4
    with open(raw, "rb") as f:
        data = f.read(n * count + 1)
    if len(data) != n * count:
        raise ReferenceFailure(f"ffmpeg wrote {len(data)} bytes, expected {n * count}")
    return [data[i * n:(i + 1) * n] for i in range(count)]


def rgba_of(im):
    return im.convert("RGBA").tobytes()


def diff(a, b, tol):
    """(pixels differing beyond tol, max channel difference); alpha-0 pixels match any RGB."""
    bad = 0
    worst = 0
    for i in range(0, min(len(a), len(b)), 4):
        if a[i + 3] == 0 and b[i + 3] == 0:
            continue
        d = max(abs(a[i + c] - b[i + c]) for c in range(4))
        if d > tol:
            bad += 1
        worst = max(worst, d)
    return bad, worst


class Runner:
    def __init__(self, exe, work, flt, corpus=None, ffmpeg=None):
        self.exe, self.work, self.flt = exe, work, flt
        self.corpus, self.ffmpeg = corpus, ffmpeg
        self.passed = self.failed = self.known = self.skipped = 0
        self.ffmpeg_noted = False
        self.alt_used = []  # frames that matched ffmpeg where Pillow differs

    def report(self, ok, name, msg="", allow_known=False):
        if ok:
            self.passed += 1
        elif allow_known and name in KNOWN:
            self.known += 1
            print(f"KNOWN {name} {msg} ({KNOWN[name]})")
        else:
            self.failed += 1
            print(f"FAIL {name} {msg}")

    def frame(self, name, path, idx, ref_size, ref, tol=0, alt=None):
        """Frame idx composed by xxvis vs ref; alt is a second independent reference (ffmpeg) that is
        also accepted where the two references disagree with each other."""
        tag = f"{name}_{idx}"
        rc, txt, size, got, count = dump(self.exe, path, self.work, tag, idx)
        if rc != 0:
            self.report(False, tag, f"rc={rc} {txt[:200]}")
            return count
        if size != tuple(ref_size):
            self.report(False, tag, f"size {size} != reference {tuple(ref_size)}")
            return count
        if len(got) != len(ref):
            self.report(False, tag, f"pixel buffer has {len(got)} bytes, expected {len(ref)}")
            return count
        bad, worst = diff(got, ref, tol)
        if bad and alt is not None and len(alt) == len(ref):
            bad2, worst2 = diff(got, alt, tol)
            if bad2 == 0:
                self.alt_used.append(tag)
            self.report(bad2 == 0, tag, f"{bad} pixels differ from Pillow (max {worst}), {bad2} from ffmpeg (max {worst2})", allow_known=True)
            return count
        self.report(bad == 0, tag, f"{bad} pixels differ (max {worst}, tolerance {tol})", allow_known=True)
        return count

    def want(self, name):
        return not self.flt or self.flt in name

    def skip(self, name, reason):
        self.skipped += 1
        print(f"SKIP {name}: {reason}")

    def check(self, name, callback, *args, **kwargs):
        if not self.want(name):
            return
        try:
            callback(name, *args, **kwargs)
        except (OSError, ValueError, EOFError, ReferenceFailure) as exc:
            self.report(False, name, f"reference/decoder error: {exc}")

    def sample(self, name, relative, callback, **kwargs):
        if not self.want(name):
            return
        if self.corpus is None:
            self.skip(name, "optional corpus not configured; use --corpus or XXVIS_PILLOW_CORPUS")
            return
        path = os.path.join(self.corpus, relative)
        try:
            mode = os.stat(path).st_mode
        except FileNotFoundError:
            self.skip(name, f"optional sample missing: {path}")
        except OSError as exc:
            self.report(False, name, f"cannot access sample {path}: {exc}")
        else:
            if not stat.S_ISREG(mode):
                self.report(False, name, f"sample is not a regular file: {path}")
            else:
                self.check(name, callback, path, **kwargs)

    # --- Pillow sequences ---------------------------------------------------------------------
    def pillow_sequence(self, name, path, tol=0, ffmpeg=False):
        """Every frame of the file vs Pillow seek(i); frame count must match too.  An APNG whose default
        image is not part of the animation: Pillow's frame 0 is that image, xxfclib's frames are the
        animation, so xxfclib frame i is Pillow frame i + 1.  ffmpeg=True: ffmpeg's decoder is a second
        reference (GIF: Pillow restores disposal-2 areas with the disposing frame's local palette entry,
        ffmpeg and xxfclib with the global background colour), and the only one when Pillow cannot
        decode the file."""
        if not self.want(name):
            return
        refs = []
        skip = n = 0
        size0 = None
        pillow_error = None
        try:
            with Image.open(path) as im:
                n = getattr(im, "n_frames", 1)
                skip = 1 if im.info.get("default_image") else 0
                size0 = im.size
                for i in range(skip, min(n, MAX_FRAMES + skip)):
                    im.seek(i)
                    refs.append((im.size, rgba_of(im)))
        except (OSError, ValueError, EOFError) as exc:
            pillow_error = exc
            if size0 is None or n <= skip:
                self.report(False, name, f"Pillow cannot read the reference: {exc}")
                return
        alts = []
        if ffmpeg and self.ffmpeg:
            alts = ffmpeg_frames(self.ffmpeg, path, self.work, name, size0, min(n - skip, MAX_FRAMES))
            if len(refs) < len(alts):
                refs += [(size0, a) for a in alts[len(refs):]]
        elif ffmpeg and not self.ffmpeg_noted:
            self.skip("ffmpeg", "optional alternate reference unavailable or disabled")
            self.ffmpeg_noted = True
        if pillow_error:
            if len(refs) < min(n - skip, MAX_FRAMES):
                self.report(False, name + "_reference", f"Pillow reference incomplete: {pillow_error}; no complete alternate")
            else:
                print(f"note {name}: Pillow stopped early ({pillow_error}); ffmpeg supplies the remaining reference frames")
        count = 0
        for i, (size, ref) in enumerate(refs):
            count = self.frame(name, path, i, size, ref, tol, alts[i] if i < len(alts) else None) or count
        self.report(count == n - skip, f"{name}_count", f"xxfclib frames {count} != Pillow {n} - {skip}")

    def stored_frames(self, name, path, first=1):
        """Frames first.. of a still: the composed frame must be the frame exactly as stored
        (xxvis_dump --frame k), at its own size, never blended over the earlier frames."""
        rc, txt, size, got, count = dump(self.exe, path, self.work, name + "_n", 0, "--frame")
        if rc != 0 or count <= 0:
            self.report(False, name + "_probe", f"rc={rc}, frames={count}: {txt[:200]}")
            return 0
        for k in range(first, min(count, MAX_FRAMES)):
            rc1, _, s1, raw, _ = dump(self.exe, path, self.work, f"{name}_raw{k}", k, "--frame")
            rc2, _, s2, comp, _ = dump(self.exe, path, self.work, f"{name}_cmp{k}", k)
            self.report(rc1 == 0 and rc2 == 0 and s1 == s2 and raw == comp, f"{name}_{k}",
                        f"composed {s2} != stored {s1}")
        return count

    def pillow_psd(self, name, path):
        """PSD layers exposed as frames (a still): xxfclib frame 0 is the merged image, checked against
        Pillow's image before any seek; frames >= 1 are the layers.  Pillow's layer pixels are not a usable
        reference (on hopper.psd its layer 2 alpha is noise, on negative_top_left_layer.psd it shifts the
        layer), so a layer frame must come back exactly as stored (stored_frames)."""
        if not self.want(name):
            return
        with Image.open(path) as im:
            n = getattr(im, "n_frames", 1)
            self.frame(name, path, 0, im.size, rgba_of(im))
        count = self.stored_frames(name, path)
        self.report(count == n + 1, f"{name}_count", f"xxfclib frames {count} != Pillow layers {n} + 1")

    def pillow_ico(self, name, path):
        """Each ICO size, matched by size, must be returned unchanged at its size."""
        if not self.want(name):
            return
        with Image.open(path) as im:
            sizes = sorted(im.ico.sizes())
            refs = {}
            for s in sizes:
                im.size = s
                im.load()
                refs[s] = rgba_of(im)
        # find the xxfclib frame of each size
        rc, txt, size, got, count = dump(self.exe, path, self.work, name + "_probe", 0, "--frame")
        if rc != 0:
            self.report(False, name, f"rc={rc} {txt[:200]}")
            return
        seen = {}
        for i in range(count):
            rc, txt, size, got, _ = dump(self.exe, path, self.work, f"{name}_raw{i}", i, "--frame")
            if rc == 0 and size in refs and size not in seen:
                seen[size] = i
        self.report(set(seen) == set(refs), f"{name}_sizes", f"xxfclib sizes {sorted(seen)} != Pillow {sizes}")
        for s, i in sorted(seen.items()):
            self.frame(name, path, i, s, refs[s])

    def fixed_frames(self, name, fixture):
        path, refs = fixture
        count = 0
        for i, (size, ref) in enumerate(refs):
            count = self.frame(name, path, i, size, ref) or count
        self.report(count == len(refs), name + "_count", f"xxfclib frames {count} != {len(refs)}")

    def mipmaps(self, name, fixture):
        path, mips = fixture
        with Image.open(path) as im:
            self.report(rgba_of(im) == mips[0][1], name + "_pillow_level0", "Pillow disagrees with the spec fixture")
        for i, (size, ref) in enumerate(mips):
            self.frame(name, path, i, size, ref)

    def pillow_dds(self, name, path):
        with Image.open(path) as im:
            self.frame(name, path, 0, im.size, rgba_of(im))
        self.stored_frames(name, path)


def fixture_ico(work):
    # ICO: three sizes with different pictures (Pillow uses append_images per size)
    pics = []
    for s, col in ((16, (255, 0, 0, 255)), (32, (0, 160, 0, 200)), (48, (0, 0, 255, 255))):
        im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((1, 1, s - 2, s - 2), fill=col)
        ImageDraw.Draw(im).rectangle((s // 4, s // 4, s // 2, s // 2), fill=(255, 255, 0, 128))
        pics.append(im)
    p = os.path.join(work, "sizes.ico")
    pics[2].save(p, sizes=[(16, 16), (32, 32), (48, 48)], append_images=pics[:2])
    return p


def fixture_tiff(work):
    # TIFF: pages of different sizes and modes
    pages = [Image.new("RGBA", (20, 10), (10, 200, 30, 255)), Image.new("RGB", (7, 13), (200, 20, 20)),
             Image.new("L", (30, 30), 90)]
    ImageDraw.Draw(pages[0]).rectangle((2, 2, 9, 7), fill=(0, 0, 0, 0))
    ImageDraw.Draw(pages[1]).line((0, 0, 6, 12), fill=(0, 0, 255))
    ImageDraw.Draw(pages[2]).ellipse((4, 4, 25, 25), fill=220)
    p = os.path.join(work, "pages.tif")
    pages[0].save(p, save_all=True, append_images=pages[1:], compression="tiff_lzw")
    return p


def fixture_dcx(work):
    # DCX: PCX pages of different sizes behind a DCX directory (magic 987654321, offsets, 0)
    pcx = []
    for size, col in (((12, 9), (250, 120, 0)), ((5, 17), (0, 90, 250))):
        im = Image.new("RGB", size, col)
        ImageDraw.Draw(im).point((1, 1), fill=(255, 255, 255))
        b = io.BytesIO()
        im.save(b, format="PCX")
        pcx.append(b.getvalue())
    head = 4 + 4 * (len(pcx) + 1)
    offs, at = [], head
    for b in pcx:
        offs.append(at)
        at += len(b)
    p = os.path.join(work, "pages.dcx")
    with open(p, "wb") as f:
        f.write(struct.pack("<I", 987654321) + b"".join(struct.pack("<I", o) for o in offs) + struct.pack("<I", 0))
        for b in pcx:
            f.write(b)
    # Pillow's DCX reader keeps page 0's size for later pages, so each page's reference is that PCX
    # page decoded on its own by Pillow
    return (p, [(Image.open(io.BytesIO(b)).size, rgba_of(Image.open(io.BytesIO(b)))) for b in pcx])


def fixture_dds(work):
    # DDS: uncompressed A8R8G8B8 with 4 mip levels (16x8 .. 2x1), every level a different pattern
    w, h, levels = 16, 8, 4
    mips = []
    body = b""
    for lv in range(levels):
        lw, lh = max(1, w >> lv), max(1, h >> lv)
        rgba = bytearray()
        bgra = bytearray()
        for y in range(lh):
            for x in range(lw):
                r, g, b, a = (x * 37 + lv * 60) & 255, (y * 53 + lv * 20) & 255, (lv * 70) & 255, 255 - lv * 50
                rgba += bytes((r, g, b, a))
                bgra += bytes((b, g, r, a))
        mips.append(((lw, lh), bytes(rgba)))
        body += bytes(bgra)
    ddpf = struct.pack("<II4sIIIII", 32, 0x41, b"\0\0\0\0", 32, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    hdr = struct.pack("<IIIIIII", 124, 0x1 | 0x2 | 0x4 | 0x1000 | 0x8 | 0x20000, h, w, w * 4, 0, levels)
    hdr += b"\0" * 44 + ddpf + struct.pack("<IIIII", 0x1000 | 0x400000 | 0x8, 0, 0, 0, 0)
    p = os.path.join(work, "mips.dds")
    with open(p, "wb") as f:
        f.write(b"DDS " + hdr + body)
    return (p, mips)


def fixture_gif(work):
    # GIF: partial frames (Pillow crops them to the changed box), disposal 0/1/2/3, transparency
    frames = []
    base = Image.new("RGBA", (24, 16), (200, 10, 10, 255))
    ImageDraw.Draw(base).rectangle((0, 0, 5, 5), fill=(0, 0, 0, 0))
    frames.append(base)
    for i, (box, col) in enumerate((((4, 4, 10, 10), (10, 220, 10, 255)), ((8, 6, 20, 14), (10, 10, 240, 255)),
                                    ((2, 8, 12, 15), (250, 250, 0, 255)), ((14, 1, 22, 6), (0, 200, 200, 255)))):
        im = Image.new("RGBA", (24, 16), (0, 0, 0, 0))
        ImageDraw.Draw(im).rectangle(box, fill=col)
        frames.append(im)
    p = os.path.join(work, "disposal.gif")
    frames[0].save(p, save_all=True, append_images=frames[1:], duration=40, loop=0, disposal=[1, 3, 2, 0, 1])
    return p


def fixture_apng(work):
    # APNG: OVER / SOURCE blending, NONE / BACKGROUND / PREVIOUS disposal (opaque or fully clear pixels,
    # so every reader composes the same bytes)
    af = [Image.new("RGBA", (16, 16), c) for c in ((230, 20, 40, 255), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0))]
    ImageDraw.Draw(af[1]).rectangle((3, 3, 11, 11), fill=(20, 220, 40, 255))
    ImageDraw.Draw(af[2]).rectangle((6, 0, 15, 7), fill=(0, 40, 220, 255))
    ImageDraw.Draw(af[3]).rectangle((1, 1, 8, 8), fill=(220, 140, 20, 255))
    p = os.path.join(work, "blend_dispose.png")
    af[0].save(p, save_all=True, append_images=af[1:], blend=[0, 1, 1, 0], disposal=[0, 2, 1, 0], duration=40)
    return p


def fixture_webp(work):
    # WebP animation (lossless): transparent areas, moving box
    wf = []
    for i in range(4):
        im = Image.new("RGBA", (20, 14), (0, 0, 0, 0))
        ImageDraw.Draw(im).rectangle((i * 3, i * 2, i * 3 + 7, i * 2 + 5), fill=(40 * i, 255 - 40 * i, 90, 255))
        if i % 2:
            ImageDraw.Draw(im).point((19, 13), fill=(255, 255, 255, 255))
        wf.append(im)
    p = os.path.join(work, "anim.webp")
    wf[0].save(p, save_all=True, append_images=wf[1:], duration=50, loop=0, lossless=True)
    return p


def fixture_ani(work):
    # ANI (RIFF ACON): two ICO steps, the second mostly transparent.  A cursor player shows each step
    # on its own, so composed step 1 must be Pillow's decode of icon 1 (not icon 1 over icon 0).
    icons = []
    a0 = Image.new("RGBA", (16, 16), (220, 30, 30, 255))
    a1 = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    ImageDraw.Draw(a1).rectangle((5, 5, 10, 10), fill=(30, 200, 60, 255))
    for im in (a0, a1):
        b = io.BytesIO()
        im.save(b, format="ICO", sizes=[(16, 16)])
        icons.append(b.getvalue())
    def chunk(cid, data):
        return cid + struct.pack("<I", len(data)) + data + (b"\0" if len(data) & 1 else b"")
    anih = struct.pack("<9I", 36, 2, 2, 0, 0, 0, 0, 6, 1)
    fram = b"fram" + b"".join(chunk(b"icon", b) for b in icons)
    body = b"ACON" + chunk(b"anih", anih) + chunk(b"LIST", fram)
    p = os.path.join(work, "steps.ani")
    with open(p, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", len(body)) + body)
    return (p, [((16, 16), rgba_of(Image.open(io.BytesIO(b)))) for b in icons])


def fixture_xcursor(work):
    # Xcursor: an animated 2-step cursor (delay 50 ms) written from the format description; the
    # pixels are premultiplied ARGB, the reference is the straight RGBA they stand for.
    steps = []
    for k in range(2):
        px = []
        for y in range(8):
            for x in range(8):
                if k == 0:
                    px.append((255, 200, 40, 40))
                elif 2 <= x <= 5 and 2 <= y <= 5:
                    px.append((255, 40, 40, 220))
                else:
                    px.append((0, 0, 0, 0))
        steps.append(px)
    toc = b""
    chunks = b""
    at = 16 + 12 * len(steps)
    for px in steps:
        data = struct.pack("<9I", 36, 0xFFFD0002, 8, 1, 8, 8, 0, 0, 50)
        data += b"".join(struct.pack("<I", (a << 24) | (r << 16) | (g << 8) | b) for a, r, g, b in px)
        toc += struct.pack("<III", 0xFFFD0002, 8, at)
        chunks += data
        at += len(data)
    p = os.path.join(work, "steps.xcursor")
    with open(p, "wb") as f:
        f.write(b"Xcur" + struct.pack("<III", 16, 0x10000, len(steps)) + toc + chunks)
    return (p, [((8, 8), b"".join(bytes((r, g, b, a)) for a, r, g, b in px)) for px in steps])


def make_fixtures(work, runner=None):
    fixtures = {}
    for name, key, build in (
        ("gen_ico", "ico", fixture_ico),
        ("gen_tiff_pages", "tiff", fixture_tiff),
        ("gen_dcx_pages", "dcx", fixture_dcx),
        ("gen_dds_mips", "dds", fixture_dds),
        ("gen_gif_disposal", "gif", fixture_gif),
        ("gen_apng_blend_dispose", "apng", fixture_apng),
        ("gen_webp_anim", "webp", fixture_webp),
        ("gen_ani_steps", "ani", fixture_ani),
        ("gen_xcursor_steps", "xcursor", fixture_xcursor)):
        if runner is not None and not runner.want(name):
            continue
        if key == "webp":
            Image.init()
        if key == "webp" and (not features.check("webp") or "WEBP" not in Image.SAVE_ALL):
            if runner is None:
                raise ReferenceFailure("Pillow WebP animation support unavailable")
            runner.skip(name, "Pillow WebP animation support unavailable")
            continue
        try:
            fixtures[key] = build(work)
        except (OSError, ValueError) as exc:
            if runner is None:
                raise
            runner.report(False, name, f"fixture generation failed: {exc}")
    return fixtures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", help="xxvis_dump executable")
    parser.add_argument("work", help="directory for generated fixtures, raw pixels and logs")
    parser.add_argument("filter", nargs="?", default="", help="case-name substring")
    parser.add_argument("--corpus", default=os.environ.get("XXVIS_PILLOW_CORPUS"),
                        help="optional Pillow Tests/images directory (or XXVIS_PILLOW_CORPUS)")
    ff = parser.add_mutually_exclusive_group()
    ff.add_argument("--ffmpeg", default=os.environ.get("XXVIS_FFMPEG"),
                    help="optional ffmpeg path/command (or XXVIS_FFMPEG; default: PATH)")
    ff.add_argument("--no-ffmpeg", action="store_true", help="use Pillow references only")
    args = parser.parse_args()
    ffmpeg = None
    if not args.no_ffmpeg:
        ffmpeg = shutil.which(args.ffmpeg if args.ffmpeg is not None else "ffmpeg")
        if args.ffmpeg and ffmpeg is None:
            parser.error(f"configured ffmpeg executable not found: {args.ffmpeg}")
    corpus = os.path.abspath(args.corpus) if args.corpus else None
    if corpus and os.path.exists(corpus) and not os.path.isdir(corpus):
        parser.error(f"corpus is not a directory: {corpus}")
    probe = subprocess.run([sys.executable, "-I", CAPPED_RUN, "--check"],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    if probe.returncode == 77:
        print("SKIP: oracle process limits unavailable: " + probe.stdout.strip())
        return 77
    if probe.returncode:
        print("FAIL process-limit probe: " + probe.stdout.strip() + probe.stderr.strip())
        return 1
    exe, work = os.path.abspath(args.exe), os.path.abspath(args.work)
    os.makedirs(work, exist_ok=True)
    r = Runner(exe, work, args.filter, corpus, ffmpeg)
    print(f"note: Pillow {getattr(Image, '__version__', 'unknown')}; corpus={corpus or 'not configured'}; ffmpeg={ffmpeg or 'disabled/unavailable'}")
    fx = make_fixtures(work, r)

    for name, key, callback in (
        ("gen_ico", "ico", r.pillow_ico), ("gen_tiff_pages", "tiff", r.pillow_sequence),
        ("gen_dcx_pages", "dcx", r.fixed_frames), ("gen_dds_mips", "dds", r.mipmaps),
        ("gen_apng_blend_dispose", "apng", r.pillow_sequence), ("gen_webp_anim", "webp", r.pillow_sequence),
        ("gen_ani_steps", "ani", r.fixed_frames), ("gen_xcursor_steps", "xcursor", r.fixed_frames)):
        if key in fx:
            r.check(name, callback, fx[key])
    if "gif" in fx:
        r.check("gen_gif_disposal", r.pillow_sequence, fx["gif"], ffmpeg=True)

    for sample in ("python.ico", "pillow.ico", "hopper.ico"):
        r.sample("ico_" + sample.split(".")[0], sample, r.pillow_ico)
    for sample in ("multipage.tiff", "multipage-lastframe.tif"):
        r.sample("tif_" + sample.split(".")[0].replace("-", "_"), sample, r.pillow_sequence)
    for sample in ("negative_top_left_layer.psd", "negative_layer_count.psd", "rgba.psd", "hopper.psd"):
        r.sample("psd_" + sample.split(".")[0], sample, r.pillow_psd)
    for sample in ("argb-32bpp_MipMaps-1.dds", "dxt1-rgb-4bbp-noalpha_MipMaps-1.dds", "dxt5-argb-8bbp-interpolatedalpha_MipMaps-1.dds"):
        r.sample("dds_" + sample.split("_")[0].replace("-", "_"), sample, r.pillow_dds)
    for sample in ("dispose_none.gif", "dispose_bgnd.gif", "dispose_prev.gif", "dispose_bgnd_transparency.gif",
                   "dispose_bgnd_rgba.gif", "dispose_prev_first_frame.gif", "transparent_dispose.gif", "iss634.gif"):
        r.sample("gif_" + sample.split(".")[0], sample, r.pillow_sequence, ffmpeg=True)
    for sample in ("dispose_op_none.png", "dispose_op_none_region.png", "dispose_op_background.png",
                   "dispose_op_background_region.png", "dispose_op_background_final.png", "dispose_op_previous.png",
                   "dispose_op_previous_region.png", "dispose_op_previous_final.png", "dispose_op_previous_first.png",
                   "blend_op_source_solid.png", "blend_op_source_transparent.png", "blend_op_over.png"):
        r.sample("apng_" + sample.split(".")[0], os.path.join("apng", sample), r.pillow_sequence)
    r.sample("webp_iss634", "iss634.webp", r.pillow_sequence)
    for sample in ("hopper.fli", "a.fli", "2422.flc"):
        r.sample("fli_" + sample.split(".")[0], sample, r.pillow_sequence, ffmpeg=True)

    if r.alt_used:
        print(f"note: {len(r.alt_used)} frames match ffmpeg where Pillow differs: {' '.join(r.alt_used[:40])}")
    print(f"oracle_compose: {r.passed} passed, {r.failed} failed, {r.known} known divergences, {r.skipped} skipped")
    if r.failed:
        return 1
    if not (r.passed or r.known):
        print("SKIP: no selected comparisons were available")
        return 77
    return 0


if __name__ == "__main__":
    sys.exit(main())
