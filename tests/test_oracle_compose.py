# Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT
"""Bounded composition-oracle configuration, fixture and visible-failure checks."""
import contextlib
import hashlib
import importlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ORACLE = HERE / "oracle_compose.py"


class Dependencies(unittest.TestCase):
    def invoke(self, package=None):
        with tempfile.TemporaryDirectory(prefix="xxvis-compose-dependency-") as temporary:
            root = Path(temporary)
            args = [str(ORACLE), str(root / "missing-decoder"), str(root / "output"), "ico_python"]
            command = [sys.executable, "-I", "-S"]
            if package is not None:
                (root / "PIL").mkdir()
                (root / "PIL/__init__.py").write_text(package, encoding="ascii")
                driver = ("import runpy,sys; sys.path.insert(0,sys.argv[1]); "
                          "sys.argv=sys.argv[2:]; runpy.run_path(sys.argv[0],run_name='__main__')")
                command += ["-c", driver, str(root)]
            result = subprocess.run(command + args, capture_output=True, text=True, timeout=10)
            self.assertFalse((root / "output").exists())
            return result

    def test_missing_pillow_skips(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 77, result.stderr)
        self.assertIn("Pillow not installed", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_broken_pillow_import_fails(self):
        result = self.invoke("raise ImportError('broken Pillow fixture')\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("broken Pillow fixture", result.stderr)

    def test_missing_internal_dependency_fails(self):
        result = self.invoke("import PIL.missing_test_dependency\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("PIL.missing_test_dependency", result.stderr)


class Configuration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(HERE))
        try:
            cls.oracle = importlib.import_module("oracle_compose")
        except SystemExit as exc:
            if exc.code != 77:
                raise
            raise unittest.SkipTest("optional Pillow is not installed")
        probe = subprocess.run([sys.executable, "-I", cls.oracle.CAPPED_RUN, "--check"],
                               capture_output=True, text=True, timeout=10)
        if probe.returncode not in (0, 77):
            raise RuntimeError(probe.stdout + probe.stderr)
        cls.limits_available = probe.returncode == 0

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="xxvis-compose-config-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.runner = self.oracle.Runner("unused-decoder", str(self.root), "")

    def invoke(self, *args, env=None):
        if not self.limits_available:
            self.skipTest("oracle process limiter is unavailable")
        environment = os.environ.copy()
        environment.pop("XXVIS_PILLOW_CORPUS", None)
        environment.pop("XXVIS_FFMPEG", None)
        environment.update(env or {})
        return subprocess.run([sys.executable, "-I", str(ORACLE), "missing-decoder", str(self.root / "out"),
                               "ico_python", *args], env=environment,
                              capture_output=True, text=True, timeout=15)

    def test_original_filter_skips_missing_optional_corpus(self):
        for args in ((), ("--corpus", str(self.root / "missing corpus"))):
            with self.subTest(args=args):
                result = self.invoke(*args, "--no-ffmpeg")
                self.assertEqual(result.returncode, 77, result.stderr)
                self.assertIn("SKIP ico_python", result.stdout)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse((self.root / "out/sizes.ico").exists())

    def test_configured_existing_bad_reference_is_a_failure(self):
        (self.root / "python.ico").write_bytes(b"not an image")
        result = self.invoke("--no-ffmpeg", env={"XXVIS_PILLOW_CORPUS": str(self.root)})
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("FAIL ico_python", result.stdout)
        self.assertNotIn("SKIP ico_python", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_invalid_explicit_ffmpeg_is_a_configuration_error(self):
        result = self.invoke("--ffmpeg", str(self.root / "missing ffmpeg"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("configured ffmpeg executable not found", result.stderr)

    def test_optional_sample_type_errors_and_failure_continuation(self):
        self.runner.corpus = str(self.root)
        callback = mock.Mock()
        self.runner.sample("absent", "absent.ico", callback)
        self.assertEqual((self.runner.skipped, self.runner.failed), (1, 0))
        (self.root / "directory.ico").mkdir()
        self.runner.sample("directory", "directory.ico", callback)
        self.assertEqual(self.runner.failed, 1)
        callback.assert_not_called()
        with mock.patch.object(self.oracle.os, "stat", side_effect=PermissionError("denied")):
            self.runner.sample("denied", "unreadable.ico", callback)
        self.assertEqual((self.runner.skipped, self.runner.failed), (1, 2))
        self.runner.check("bad", lambda name: (_ for _ in ()).throw(ValueError("bad reference")))
        self.runner.check("later", lambda name: self.runner.report(True, name))
        self.assertEqual((self.runner.failed, self.runner.passed), (3, 1))

    def test_known_pixel_divergence_does_not_hide_decoder_failures(self):
        name = "gif_dispose_bgnd_rgba"
        with mock.patch.object(self.oracle, "dump", return_value=(1, "decoder failed", None, None, 0)):
            self.runner.frame(name, "unused", 2, (1, 1), b"\0\0\0\xff")
        self.assertEqual((self.runner.failed, self.runner.known), (1, 0))
        with mock.patch.object(self.oracle, "dump", return_value=(0, "", (1, 1), b"\0", 5)):
            self.runner.frame(name, "unused", 2, (1, 1), b"\0\0\0\xff")
        self.assertEqual((self.runner.failed, self.runner.known), (2, 0))
        with mock.patch.object(self.oracle, "dump", return_value=(0, "", (1, 1), b"\xff\0\0\xff", 5)):
            self.runner.frame(name, "unused", 2, (1, 1), b"\0\0\0\xff")
        self.assertEqual((self.runner.failed, self.runner.known), (2, 1))
        with mock.patch.object(self.oracle, "dump", return_value=(1, "probe failed", None, None, 0)):
            self.runner.stored_frames("stored", "unused")
        self.assertEqual((self.runner.failed, self.runner.known), (3, 1))

    def test_partial_pillow_reference_needs_a_complete_alternate(self):
        pixels = b"\x01\x02\x03\xff"
        class Partial:
            size, n_frames, info = (1, 1), 3, {}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def seek(self, frame):
                if frame:
                    raise OSError("reference stopped")
        with mock.patch.object(self.oracle.Image, "open", return_value=Partial()), \
             mock.patch.object(self.oracle, "rgba_of", return_value=pixels), \
             mock.patch.object(self.oracle, "dump", return_value=(0, "", (1, 1), pixels, 3)):
            self.runner.pillow_sequence("partial", "unused", ffmpeg=True)
            self.assertEqual(self.runner.failed, 1)
            runner = self.oracle.Runner("unused", str(self.root), "", ffmpeg="configured")
            with mock.patch.object(self.oracle, "ffmpeg_frames", return_value=[pixels] * 3):
                runner.pillow_sequence("partial", "unused", ffmpeg=True)
            self.assertEqual((runner.failed, runner.passed), (0, 4))

    def test_webp_registration_is_optional_but_generation_errors_fail(self):
        self.oracle.Image.init()
        self.runner.flt = "gen_webp_anim"
        with mock.patch.object(self.oracle.features, "check", return_value=True), \
             mock.patch.dict(self.oracle.Image.SAVE_ALL, clear=True):
            self.assertEqual(self.oracle.make_fixtures(str(self.root), self.runner), {})
        self.assertEqual((self.runner.skipped, self.runner.failed), (1, 0))
        self.runner.flt = "gen_ico"
        with mock.patch.object(self.oracle, "fixture_ico", side_effect=OSError("generation failed")):
            self.assertEqual(self.oracle.make_fixtures(str(self.root), self.runner), {})
        self.assertEqual((self.runner.skipped, self.runner.failed), (1, 1))

    def test_configured_ffmpeg_runner_and_truncated_results(self):
        executable = str(self.root / "ffmpeg path with spaces")
        captured = []
        def fake(command, log):
            captured.append(command)
            Path(command[-1]).write_bytes(b"\x01\x02\x03\xff" * 2)
            return 0, ""
        with mock.patch.object(self.oracle, "run_capped", side_effect=fake):
            frames = self.oracle.ffmpeg_frames(executable, "input.gif", str(self.root), "test", (1, 1), 2)
        self.assertEqual(frames, [b"\x01\x02\x03\xff"] * 2)
        self.assertEqual(captured[0][0], executable)
        self.assertIn("-threads", captured[0])
        with mock.patch.object(self.oracle, "run_capped", return_value=(9, "tool failed")):
            with self.assertRaisesRegex(self.oracle.ReferenceFailure, "rc=9"):
                self.oracle.ffmpeg_frames(executable, "input.gif", str(self.root), "failure", (1, 1), 2)
        def short(command, log):
            Path(command[-1]).write_bytes(b"\0")
            return 0, ""
        with mock.patch.object(self.oracle, "run_capped", side_effect=short):
            with self.assertRaisesRegex(self.oracle.ReferenceFailure, "expected 8"):
                self.oracle.ffmpeg_frames(executable, "input.gif", str(self.root), "short", (1, 1), 2)

    def test_generated_fixtures_are_repeatable_and_filtered(self):
        self.runner.flt = "ico_python"
        self.assertEqual(self.oracle.make_fixtures(str(self.root), self.runner), {})
        self.assertEqual(list(self.root.iterdir()), [])
        self.runner.flt = "gen_"
        def hashes():
            fixtures = self.oracle.make_fixtures(str(self.root), self.runner)
            self.assertEqual(self.runner.failed, 0)
            self.assertTrue({"ico", "tiff", "dcx", "dds", "gif", "apng", "ani", "xcursor"} <= fixtures.keys())
            return {key: hashlib.sha256(Path(value if isinstance(value, str) else value[0]).read_bytes()).digest()
                    for key, value in fixtures.items()}
        self.assertEqual(hashes(), hashes())


if __name__ == "__main__":
    with contextlib.redirect_stdout(io.StringIO()) as output:
        result = unittest.main(exit=False)
    if not result.result.wasSuccessful():
        print(output.getvalue())
    raise SystemExit(0 if result.result.wasSuccessful() else 1)
