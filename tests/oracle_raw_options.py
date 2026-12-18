# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Run API option/integration checks on representative lane oracle fixtures.
Usage: python -I oracle_raw_options.py <xxvis_raw_options.exe> <lane-root>
Run the four pixel oracle generators first. Tests use their existing files.
"""
from pathlib import Path
import json
import subprocess
import sys
import struct

sys.path.insert(0, str(Path(__file__).resolve().parent))
from raw_capped import run as capped_run

exe, lane = str(Path(sys.argv[1]).resolve()), Path(sys.argv[2]).resolve()
cases = [
    ('netpbm_pfm', 'resume_simple/pfm_1_be.pfm'),
    ('alias_pix', 'resume_simple/pix_rgb_7.pix'),
    ('mtv_image', 'resume_simple/mtv_sequence.mtv'),
    ('avs_image', 'resume_simple/avs_sequence.avs'),
    ('softimage_pic', 'resume_simple/pic_rgba_mixed16.pic'),
    ('dpx', 'resume_dpx/ffmpeg_rgb24.dpx'),
    ('cineon', 'resume_dpx/cineon_10_p0_be_pixel.cin'),
    ('xwd', 'resume_dpx/ffmpeg_xwd_rgb24.xwd'),
    ('sony_tim', 'resume_raw/tim_0.tim'),
    ('sony_tim2', 'resume_raw/tim2_multi.tm2'),
    ('khoros_viff', 'resume_raw/viff_multi.viff'),
    ('utah_rle', 'resume_raw/urt_multi.rle'),
    ('evd', 'resume_unclear/evd_v1_multi_png_first.evd'),
    ('mskn1', 'resume_unclear/mskn1_multi_ab.mskn'),
    ('mskn2', 'resume_unclear/mskn2_multi_ab.mskn'),
    ('mskn3', 'resume_unclear/mskn3_multi_ab.mskn'),
    ('sony_tim', 'resume_raw/tim_1.tim'),
    ('sony_tim', 'resume_raw/tim_2.tim'),
    ('sony_tim', 'resume_raw/tim_3.tim'),
    ('sony_tim2', 'resume_raw/tim2_5_3_0.tm2'),
    ('khoros_viff', 'resume_raw/viff_map_4_True.viff'),
    ('khoros_viff', 'resume_raw/viff_numeric_9_True.viff'),
]
failed = []
for codec, relative in cases:
    path = lane / 'out' / relative
    try:
        assert path.is_file(), path
        r = capped_run([exe, codec, str(path)], capture_output=True, timeout=5)
        assert r.returncode == 0, (r.returncode, r.stdout.decode(errors='replace'), r.stderr.decode(errors='replace'))
        print('PASS', codec, path.name, flush=True)
    except Exception as e:
        failed.append((codec, path.name, repr(e)))
        print('FAIL', codec, path.name, repr(e), flush=True)
# A 1 MiB indexed TIM can amplify to >2^28 pixels through its CLUT rows.
# Raising the caller budget must not bypass the codec's fixed aggregate cap.
hard = lane / 'out' / 'tim_hard_limit.tim'
clut = bytes(16 * 129 * 2)
raster = bytes(1024 * 512 * 2)
hard.write_bytes(struct.pack('<II', 16, 8) +
                 struct.pack('<I4H', 12 + len(clut), 0, 0, 16, 129) + clut +
                 struct.pack('<I4H', 12 + len(raster), 0, 0, 1024, 512) + raster)
try:
    r = capped_run([exe, 'sony_tim', str(hard), '--hard-limit'], timeout=5)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    print('PASS sony_tim fixed aggregate limit with max_pixels=UINT64_MAX', flush=True)
except Exception as e:
    failed.append(('sony_tim', hard.name, repr(e)))
print(json.dumps(dict(passed=len(cases) + 1 - len(failed), failed=failed)), flush=True)
sys.exit(bool(failed))
