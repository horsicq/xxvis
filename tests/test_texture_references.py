# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Bounded checks for Pillow BC2/BC3 references and visible oracle failures."""
import contextlib
import io
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oracle_textures as T
import oracle_fu_codecs as F


class TextureReferences(unittest.TestCase):
    def setUp(self):
        T._pillow_bc_dxgi.cache_clear()
        self.block = struct.pack("<QHHI", 0xFEDCBA9876543210, 0xF800, 0x07E0, 0xE4E4E4E4)
        colors = ((255, 0, 0), (0, 255, 0), (170, 85, 0), (85, 170, 0))
        self.pixels = b"".join(bytes(colors[i % 4] + (17 * i,)) for i in range(16))
        self.bc3 = b"\xff\0" + b"\0" * 6 + self.block[8:]
        self.bc3_pixels = b"".join(bytes(colors[i % 4] + (255,)) for i in range(16))

    def tearDown(self):
        T._pillow_bc_dxgi.cache_clear()

    def test_specification_pixels_and_partial_block(self):
        for dxgi, block, pixels in ((74, self.block, self.pixels), (77, self.bc3, self.bc3_pixels)):
            with self.subTest(dxgi=dxgi):
                self.assertEqual(T.pillow_bc(dxgi, 4, 4, block), pixels)
                cropped = b"".join(pixels[y * 16:y * 16 + 12] for y in range(2))
                self.assertEqual(T.pillow_bc(dxgi, 3, 2, block), cropped)

    def test_legacy_references_and_cached_capabilities(self):
        real_open = T.Image.open
        headers = []

        def legacy_only(stream):
            header = stream.getvalue()[84:88]
            headers.append(header)
            if header == b"DX10":
                raise NotImplementedError("Unimplemented DXGI format")
            return real_open(stream)

        with mock.patch.object(T.Image, "open", side_effect=legacy_only):
            for dxgi, block, pixels in ((74, self.block, self.pixels), (77, self.bc3, self.bc3_pixels)):
                for _ in range(2):
                    self.assertEqual(T.pillow_bc(dxgi, 4, 4, block), pixels)
        self.assertEqual(headers, [b"DX10", b"DXT3", b"DXT3", b"DX10", b"DXT5", b"DXT5"])

    def test_supported_references_keep_dx10(self):
        with mock.patch.object(T.Image, "open") as image_open:
            image_open.return_value.__enter__.return_value.convert.return_value.tobytes.return_value = self.pixels
            for dxgi in (74, 77):
                for _ in range(2):
                    self.assertEqual(T.pillow_bc(dxgi, 4, 4, self.block), self.pixels)
            self.assertEqual([call.args[0].getvalue()[84:88] for call in image_open.call_args_list], [b"DX10"] * 6)

    def test_unexpected_probe_error_is_not_capability_skip(self):
        with mock.patch.object(T.Image, "open", side_effect=OSError("broken reference reader")):
            with self.assertRaisesRegex(OSError, "broken reference reader"):
                T.pillow_bc(74, 4, 4, self.block)

    def test_real_decode_failures_remain_errors(self):
        for dxgi in (71, 74, 77):
            with self.subTest(dxgi=dxgi), mock.patch.object(T, "_pillow_bc_dxgi", return_value=True):
                with mock.patch.object(T.Image, "open", side_effect=NotImplementedError("fixture failure")):
                    with self.assertRaisesRegex(NotImplementedError, "fixture failure"):
                        T.pillow_bc(dxgi, 4, 4, self.block)
        with mock.patch.object(T.Image, "open", side_effect=NotImplementedError("no DXT3 reader")):
            with self.assertRaisesRegex(NotImplementedError, "no DXT3 reader"):
                T.pillow_bc(74, 4, 4, self.block)

    def test_other_block_formats_remain_available(self):
        for fmt in ("bc1", "bc3", "etc1"):
            with self.subTest(fmt=fmt):
                data, pixels = T.block_data(fmt, 3, 2, seed=92)
                self.assertEqual(len(data), T.BLOCKS[fmt][2])
                self.assertEqual(len(pixels), 3 * 2 * 4)

    def test_pixel_mismatch_remains_a_failed_case(self):
        with tempfile.TemporaryDirectory(prefix="xxvis-reference-") as temporary:
            raw = Path(temporary) / "_run.raw"
            raw.write_bytes(b"4 4\n" + b"\0" * 64)
            with mock.patch.multiple(F, g_work=temporary, g_pass=0, g_fail=0):
                with mock.patch.object(F, "decode", return_value=(None, (4, 4, b"\0" * 64))):
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        self.assertFalse(F.check("bc2 mismatch", "unused.dds", "dds", 4, 4, self.pixels))
                    self.assertEqual((F.g_pass, F.g_fail), (0, 1))
                    self.assertIn("FAIL bc2 mismatch", output.getvalue())
                    self.assertIn("pixels off", output.getvalue())

    def test_missing_and_broken_pillow_are_distinct(self):
        cases = ((None, 77, "Pillow not installed: skipping"),
                 ('raise ImportError("broken Pillow fixture")\n', 1, "broken Pillow fixture"),
                 ('import PIL.missing_test_dependency\n', 1, "PIL.missing_test_dependency"))
        for package, status, message in cases:
            with self.subTest(package=package), tempfile.TemporaryDirectory(prefix="xxvis-pillow-") as temporary:
                command = [sys.executable, "-I", "-S"]
                if package is not None:
                    pillow = Path(temporary) / "PIL"
                    pillow.mkdir()
                    (pillow / "__init__.py").write_text(package, encoding="utf-8")
                    driver = ('import runpy,sys; sys.path.insert(0,sys.argv[1]); '
                              'runpy.run_path(sys.argv[2],run_name="__main__")')
                    command += ["-c", driver, temporary]
                result = subprocess.run(command + [T.__file__], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        universal_newlines=True, timeout=10)
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                self.assertIn(message, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
