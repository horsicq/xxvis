# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Valid, small variant fixtures; independent Pillow/ffmpeg pixel references.

python -I oracle_audit_variants.py DUMP WORK
All decoder children use capped_run. Lossless tolerance is zero; BC6 HDR
float-to-RGBA8 conversion allows one unit for numerical quantization.
"""
import io
import json
from pathlib import Path
import random
import struct
import sys
import zlib

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oracle_audit as oracle


def png_chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def png_fixture(ct, depth, transparent=False):
    width, height = 9, 5
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ct]
    maxval = (1 << depth) - 1
    raster = bytearray()
    for y in range(height):
        raster.append(0)
        samples = []
        for x in range(width):
            for c in range(channels):
                # Multiples of 257 keep 16-to-8 bit quantization unambiguous.
                value = ((x * 37 + y * 19 + c * 83) & 255) if depth >= 8 else ((x + y + c) & maxval)
                samples.append(value * 257 if depth == 16 else value)
        if depth == 16:
            raster.extend(struct.pack('>' + str(len(samples)) + 'H', *samples))
        elif depth == 8:
            raster.extend(samples)
        else:
            row = bytearray((len(samples) * depth + 7) // 8)
            for i, value in enumerate(samples):
                row[i * depth // 8] |= value << (8 - depth - (i * depth % 8))
            raster.extend(row)
    output = b'\x89PNG\r\n\x1a\n' + png_chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, depth, ct, 0, 0, 0))
    if ct == 3:
        output += png_chunk(b'PLTE', bytes(v for i in range(1 << depth) for v in (i, 255 - i, i ^ 127)))
    if transparent:
        if ct == 3:
            output += png_chunk(b'tRNS', bytes([0] + [255] * ((1 << depth) - 1)))
        elif ct == 0:
            output += png_chunk(b'tRNS', struct.pack('>H', 0))
        elif ct == 2:
            output += png_chunk(b'tRNS', struct.pack('>3H', 0, 83 * (257 if depth == 16 else 1), 166 * (257 if depth == 16 else 1)))
    return output + png_chunk(b'IDAT', zlib.compress(raster)) + png_chunk(b'IEND', b'')


def main():
    dump = str(Path(sys.argv[1]).resolve())
    work = Path(sys.argv[2]).resolve()
    work.mkdir(parents=True, exist_ok=True)
    records = []

    def pillow(path, frame=0):
        with Image.open(path) as im:
            im.seek(frame)
            im.load()
            if im.mode.startswith('I;16') or im.mode == 'I':
                size = im.size
                trans = im.info.get('transparency')
                raw = bytearray()
                for value in im.get_flattened_data():
                    v8 = value >> 8
                    raw.extend([v8, v8, v8, 0 if value == trans else 255])
                return size, bytes(raw)
            return im.size, im.convert('RGBA').tobytes()

    def check(name, codec, path, reference=None, source='Pillow', frame=None, compose=None, tolerance=0):
        try:
            if reference is None:
                reference = pillow(path, frame or compose or 0)
            rc, txt, _, size, got = oracle.dump_xxvis(dump, str(path), str(work), name, frame, compose)
            rec = {'name': name, 'codec': codec, 'oracle': source, 'tolerance': tolerance, 'exit': rc}
            if rc:
                rec.update(status='fail', detail=txt[:512])
            elif size != reference[0]:
                rec.update(status='fail', detail=f'dimensions {size}, expected {reference[0]}')
            else:
                bad, worst, first = oracle.compare_rgba(reference[1], got, *size, tol=tolerance)
                rec.update(status='pass' if bad == 0 else 'fail', bad_pixels=bad,
                           worst=worst, first=first)
        except Exception as e:
            rec = {'name': name, 'codec': codec, 'status': 'reference_error', 'detail': str(e)[:1024]}
        records.append(rec)
        print(json.dumps(rec), flush=True)

    for ct, depths in [(0, (1, 2, 4, 8, 16)), (2, (8, 16)), (3, (1, 2, 4, 8)),
                       (4, (8, 16)), (6, (8, 16))]:
        for depth in depths:
            for transparent in ((False, True) if ct in (0, 2, 3) else (False,)):
                name = f'png_ct{ct}_d{depth}' + ('_trns' if transparent else '')
                path = work / (name + '.png')
                path.write_bytes(png_fixture(ct, depth, transparent))
                check(name, 'png', path)

    # OS/2 headers, 555/565, and genuinely transparent alpha bitfields.
    for dib in (12, 64):
        path = work / f'bmp_os2_{dib}.bmp'
        path.write_bytes(oracle.build_bmp_header_variant(4, 2, 24, 0,
                         bytes([10, 70, 200] * 8), dib_size=dib))
        check(path.stem, 'bmp', path)
    for dib, bpp, comp, masks in [(40, 16, 0, None), (40, 16, 3, (0xF800, 0x7E0, 0x1F, 0)),
                                 (108, 32, 3, (0xFF0000, 0xFF00, 0xFF, 0xFF000000)),
                                 (124, 32, 6, (0xFF0000, 0xFF00, 0xFF, 0xFF000000))]:
        path = work / f'bmp_{dib}_{bpp}_{comp}.bmp'
        raster = b''.join(struct.pack('<H', v << 10) for v in range(32)) if bpp == 16 else bytes([30, 70, 200, 0] * 32)
        path.write_bytes(oracle.build_bmp_header_variant(32, 1, bpp, comp, raster, dib_size=dib, masks=masks))
        # ffmpeg and Pillow disagree by one on 5/6-bit expansion; this codec uses bit replication.
        if bpp == 16:
            ref = oracle.run_ffmpeg_decode(str(path), str(work))
            check(path.stem, 'bmp', path, ref, 'ffmpeg')
        elif comp == 6:
            data = bytearray(path.read_bytes())
            struct.pack_into('<I', data, 30, 3)
            with Image.open(io.BytesIO(data)) as ref:
                check(path.stem, 'bmp', path, (ref.size, ref.convert('RGBA').tobytes()),
                      'Pillow (equivalent V5 BI_BITFIELDS)')
        else:
            check(path.stem, 'bmp', path)

    # Planar and low-bit PCX including uncompressed input.
    for bpp, planes in [(1, 1), (1, 2), (1, 3), (1, 4), (2, 1), (4, 1), (8, 1), (8, 3), (8, 4)]:
        path = work / f'pcx_b{bpp}_p{planes}.pcx'
        width, height = 8, 3
        bpl = ((width * bpp + 15) // 16) * 2
        head = bytearray(128)
        head[:4] = bytes([10, 5, 0, bpp])
        struct.pack_into('<4H', head, 4, 0, 0, width - 1, height - 1)
        head[16:64] = bytes(c for i in range(16) for c in (i * 17, 255 - i * 17, i * 11))
        head[65] = planes
        struct.pack_into('<H', head, 66, bpl)
        raster = bytes(((y * 17 + c * 43 + i * 29) & 255)
                       for y in range(height) for c in range(planes) for i in range(bpl))
        vga = b'\x0c' + bytes(c for i in range(256) for c in (i, 255 - i, i ^ 127)) if (bpp, planes) == (8, 1) else b''
        path.write_bytes(head + raster + vga)
        try:
            if (bpp, planes) == (1, 1):
                check(path.stem, 'pcx', path)
            elif (bpp, planes) == (8, 4):
                # The RGBA PCX extension has no decoder in the supplied oracles.
                expected = bytes((y * 17 + c * 43 + x * 29) & 255
                                 for y in range(height) for x in range(width) for c in range(4))
                check(path.stem, 'pcx', path, ((width, height), expected), 'format specification')
            else:
                ref = oracle.run_ffmpeg_decode(str(path), str(work))
                check(path.stem, 'pcx', path, ref, 'ffmpeg')
        except RuntimeError as e:
            records.append({'name': path.stem, 'codec': 'pcx', 'status': 'reference_error', 'detail': str(e)[:256]})

    # ICO AND masks at every required DIB depth and CUR hotspot layout.
    for bpp in (1, 4, 8, 24, 32):
        for cur in (False, True):
            path = work / f'icon_b{bpp}'
            path = path.with_suffix('.cur' if cur else '.ico')
            width, height = 16, 16
            palette = bytes(c for i in range(1 << bpp) for c in (i, i ^ 127, 255 - i, 0)) if bpp <= 8 else b''
            stride = ((width * bpp + 31) // 32) * 4
            raster = bytes(stride * height) if bpp <= 8 else (bytes([40, 100, 220, 255] * width * height) if bpp == 32 else bytes([40, 100, 220] * width * height))
            mask = b'\xff\x00\x00\x00' * height
            dib = struct.pack('<IiiHHIIiiII', 40, width, height * 2, 1, bpp, 0, len(raster), 0, 0, 0, 0) + palette + raster + mask
            directory = struct.pack('<BBBBHHII', width, height, (1 << bpp) if bpp < 8 else 0, 0,
                                    3 if cur else 1, 4 if cur else bpp, len(dib), 22)
            path.write_bytes(struct.pack('<HHH', 0, 2 if cur else 1, 1) + directory + dib)
            if cur:
                companion = bytearray(path.read_bytes())
                struct.pack_into('<H', companion, 2, 1)
                struct.pack_into('<HH', companion, 10, 1, bpp)
                with Image.open(io.BytesIO(companion)) as ref:
                    check(path.stem + path.suffix, 'ico', path, (ref.size, ref.convert('RGBA').tobytes()),
                          'Pillow (same DIB/AND in ICO; CUR reader ignores mask)')
            else:
                check(path.stem + path.suffix, 'ico', path)

    # DDS BC7 all modes with 64 independently encoded blocks per mode.
    rng = random.Random(20261218)
    for mode in range(8):
        blocks = []
        for partition in range(64):
            value = (rng.getrandbits(128) & ~((1 << (mode + 1)) - 1)) | (1 << mode)
            if mode in (0, 1, 2, 3, 7):
                partition_bits = 4 if mode == 0 else 6
                mask = (1 << partition_bits) - 1
                value = (value & ~(mask << (mode + 1))) | ((partition & mask) << (mode + 1))
            elif mode in (4, 5):
                value = (value & ~(3 << (mode + 1))) | ((partition & 3) << (mode + 1))
                if mode == 4:
                    value = (value & ~(1 << 7)) | (((partition >> 2) & 1) << 7)
            blocks.append(value.to_bytes(16, 'little'))
        body = b''.join(blocks)
        path = work / f'dds_bc7_mode{mode}.dds'
        path.write_bytes(oracle.build_dds_dx10(98, 32, 32, body))
        check(path.stem, 'dds', path)
    for mode in (0, 1, 2, 6, 10, 14, 18, 22, 26, 30, 3, 7, 11, 15):
        bits = 2 if mode in (0, 1) else 5
        blocks = []
        for partition in range(64):
            value = (rng.getrandbits(128) & ~((1 << bits) - 1)) | mode
            if mode not in (3, 7, 11, 15):
                value = (value & ~(31 << 77)) | ((partition & 31) << 77)
            blocks.append(value.to_bytes(16, 'little'))
        body = b''.join(blocks)
        path = work / f'dds_bc6u_mode{mode}.dds'
        path.write_bytes(oracle.build_dds_dx10(95, 32, 32, body))
        check(path.stem, 'dds', path, tolerance=1)

    surfaces = []
    refs = []
    for face in range(6):
        for mip, edge in enumerate((8, 4, 2)):
            rgba = bytes([face * 40, mip * 80, 120, 255]) * (edge * edge)
            surfaces.append(rgba)
            with Image.open(io.BytesIO(oracle.build_dds_dx10(28, edge, edge, rgba))) as im:
                refs.append((im.size, im.convert('RGBA').tobytes()))
    path = work / 'dds_cube_mips.dds'
    path.write_bytes(oracle.build_dds_dx10(28, 8, 8, b''.join(surfaces), mips=3, cube=True))
    for frame, ref in enumerate(refs):
        check(f'dds_cube_mip_{frame}', 'dds', path, ref, 'Pillow (individual surface)', frame=frame)

    for width in (9, 129):
        path = work / f'wbmp_w{width}.wbmp'
        dim = bytes([width]) if width < 128 else bytes([0x81, 1])
        path.write_bytes(b'\x00\x00' + dim + b'\x03' + bytes([0xAA] * (((width + 7) // 8) * 3)))
        ref = oracle.run_ffmpeg_decode(str(path), str(work))
        check(path.stem, 'wbmp', path, ref, 'ffmpeg')

    # Explicit SGI 16-bit fixtures, including controlled 16-bit RLE words.
    for rle in (False, True):
        for channels in (1, 3, 4):
            width, height = 5, 3
            header = bytearray(512)
            struct.pack_into('>HBB4HII', header, 0, 474, int(rle), 2,
                             3 if channels > 1 else 2, width, height, channels, 0, 65535)
            rows = []
            for c in range(channels):
                for y in range(height):
                    samples = [(x * 31 + y * 17 + c * 53) % 256 * 257 for x in range(width)]
                    raw = struct.pack('>' + str(width) + 'H', *samples)
                    rows.append(struct.pack('>H', 0x80 | width) + raw + b'\x00\x00' if rle else raw)
            path = work / f'sgi_16_{channels}ch_rle{int(rle)}.sgi'
            if rle:
                position = 512 + len(rows) * 8
                offsets = []
                for row in rows:
                    offsets.append(position)
                    position += len(row)
                tables = struct.pack('>' + str(len(rows)) + 'I', *offsets)
                tables += struct.pack('>' + str(len(rows)) + 'I', *map(len, rows))
            else:
                tables = b''
            path.write_bytes(header + tables + b''.join(rows))
            ref = oracle.run_ffmpeg_decode(str(path), str(work), high_byte=True)
            check(path.stem, 'sgi', path, ref, 'ffmpeg')

    for magic, header, raster in [
        ('P1', '3 2', '0 1 0\n1 0 1\n'),
        ('P2', '3 2\n255', '0 128 255\n255 0 128\n'),
        ('P3', '2 1\n255', '255 0 128 0 255 128\n'),
    ]:
        path = work / f'pnm_ascii_{magic}.pnm'
        path.write_text(magic + '\n# comment\n' + header + '\n' + raster, encoding='ascii')
        check(path.stem, 'pnm', path)
    path = work / 'pnm_cr_delimiter_lf_pixel.pgm'
    path.write_bytes(b'P5\r\n3 1\r\n255\r' + bytes([10, 0, 128]))
    check(path.stem, 'pnm', path)

    # A real 4:1:1 JPEG SOF, independently decoded, rather than a silently ignored
    # Pillow save keyword. Six DC-only blocks form one 32-by-8 MCU.
    def marker(kind, payload):
        return bytes([255, kind]) + struct.pack('>H', len(payload) + 2) + payload
    dc = bytes([0, 1] + [0] * 15 + [0])
    ac = bytes([16, 1] + [0] * 15 + [0])
    sof = struct.pack('>BHHB', 8, 8, 32, 3) + bytes([1, 0x41, 0, 2, 0x11, 0, 3, 0x11, 0])
    sos = bytes([3, 1, 0, 2, 0, 3, 0, 0, 63, 0])
    path = work / 'jpeg_411_dc.jpg'
    path.write_bytes(b'\xff\xd8' + marker(0xDB, b'\x00' + b'\x01' * 64) + marker(0xC0, sof)
                     + marker(0xC4, dc) + marker(0xC4, ac) + marker(0xDA, sos) + b'\x00\x0f\xff\xd9')
    check(path.stem, 'jpeg', path)

    sof12 = struct.pack('>BHHB', 12, 8, 8, 1) + bytes([1, 0x11, 0])
    path = work / 'jpeg_12bit_dc.jpg'
    path.write_bytes(b'\xff\xd8' + marker(0xDB, b'\x10' + b'\x00\x01' * 64) + marker(0xC1, sof12)
                     + marker(0xC4, dc) + marker(0xC4, ac)
                     + marker(0xDA, bytes([1, 1, 0, 0, 63, 0])) + b'\x3f\xff\xd9')
    ref = oracle.run_ffmpeg_decode(str(path), str(work))
    check(path.stem, 'jpeg', path, ref, 'ffmpeg')

    source = Image.new('RGB', (4, 3))
    source.putdata([(x * 50, y * 80, (x + y) * 30) for y in range(3) for x in range(4)])
    for orientation in range(1, 9):
        path = work / f'tiff_orientation_{orientation}.tif'
        source.save(path, tiffinfo={274: orientation})
        check(path.stem, 'tiff', path)

    # Uncompressed FillOrder=2 reverses bits within each stored byte.
    for bits in (1, 2, 4, 16):
        raw = bytearray()
        for y in range(2):
            if bits == 16:
                row = b''.join(struct.pack('<H', ((x * 29 + y * 17) & 255) * 257) for x in range(8))
            else:
                row = bytearray(bits)
                for x in range(8):
                    value = (x + y) & ((1 << bits) - 1)
                    row[x * bits // 8] |= value << (8 - bits - (x * bits % 8))
            raw.extend(int(f'{value:08b}'[::-1], 2) for value in row)
        path = work / f'tiff_fillorder2_{bits}bit.tif'
        path.write_bytes(oracle.build_tiff_tiled_or_planar(8, 2, bits, 1, 1, 1, 1,
                                                         [bytes(raw)], fill_order=2))
        check(path.stem, 'tiff', path)

    path = work / 'qoi_run_then_index.qoi'
    path.write_bytes(b'qoif' + struct.pack('>II', 2, 1) + bytes([4, 0, 0xC0, 53])
                     + b'\x00\x00\x00\x00\x00\x00\x00\x01')
    # Pillow and ffmpeg disagree on this RUN/INDEX edge case. ffmpeg caches
    # the opaque black RUN pixel before the subsequent index lookup.
    ref = oracle.run_ffmpeg_decode(str(path), str(work))
    check(path.stem, 'qoi', path, ref, 'ffmpeg')

    with (work / 'results.json').open('w', encoding='utf-8') as f:
        json.dump(records, f, indent=2)
    passed = sum(r['status'] == 'pass' for r in records)
    failed = sum(r['status'] == 'fail' for r in records)
    skipped = sum(r['status'] == 'reference_error' for r in records)
    print(f'variant_oracle: {passed} passed, {failed} failed, {skipped} reference errors')
    return 1 if failed or skipped else 0


if __name__ == '__main__':
    sys.exit(main())
