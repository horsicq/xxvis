# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Exercise the layered oracle's dependency boundary without decoder fixtures."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ORACLE = Path(__file__).with_name('oracle_layered.py').resolve()


class LayeredDependencies(unittest.TestCase):
    def invoke(self, package=None):
        with tempfile.TemporaryDirectory(prefix='xxvis-layered-dependency-') as temporary:
            work = Path(temporary)
            arguments = [str(ORACLE), str(work / 'missing-decoder'), str(work / 'output')]
            command = [sys.executable, '-I', '-S']
            if package is not None:
                pillow = work / 'PIL'
                pillow.mkdir()
                (pillow / '__init__.py').write_text(package, encoding='utf8')
                driver = ('import runpy,sys; sys.path.insert(0,sys.argv[1]); '
                          'sys.argv=sys.argv[2:]; runpy.run_path(sys.argv[0],run_name="__main__")')
                command += ['-c', driver, str(work)]
            result = subprocess.run(command + arguments, capture_output=True, text=True, timeout=10)
            self.assertFalse((work / 'output').exists())
            return result

    def test_missing_pillow_skips(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 77, result.stderr)
        self.assertIn('Pillow not installed: skipping', result.stdout)
        self.assertNotIn('Traceback', result.stderr)

    def test_broken_pillow_import_fails(self):
        result = self.invoke('raise ImportError("broken Pillow fixture")\n')
        self.assertEqual(result.returncode, 1)
        self.assertIn('broken Pillow fixture', result.stderr)

    def test_missing_internal_dependency_fails(self):
        result = self.invoke('import PIL.missing_test_dependency\n')
        self.assertEqual(result.returncode, 1)
        self.assertIn('PIL.missing_test_dependency', result.stderr)

    def test_other_oracle_errors_fail(self):
        result = self.invoke('Image = object()\n')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Missing decoder executable:', result.stdout)
        self.assertNotIn('Pillow not installed', result.stdout)


if __name__ == '__main__':
    unittest.main()
