# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Small child processes exercise limits without running decoder stress cases."""
import contextlib
import io
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import capped_run
import layered_capped


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.log = self.root / 'child.log'

    def child(self, source, timeout=5, memory=256):
        supported, reason = capped_run.limits_available()
        if not supported:
            self.skipTest(reason)
        result = subprocess.run(
            [sys.executable, '-I', str(HERE / 'capped_run.py'), '--mem-mb', str(memory),
             '--timeout', str(timeout), '--out', str(self.log), '--max-out-mb', '1',
             '--', sys.executable, '-I', '-c', source], capture_output=True, timeout=15)
        with self.log.open('rb') as stream:
            output = stream.read((1 << 20) + 1)
        return result, output

    def test_success_and_stderr(self):
        result, output = self.child("import sys; print('stdout'); print('stderr', file=sys.stderr)")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b'stdout', output)
        self.assertIn(b'stderr', output)

    def test_child_failure_is_preserved(self):
        result, output = self.child("print('real failure'); raise SystemExit(23)")
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertIn(b'real failure', output)

    def test_timeout(self):
        result, unused = self.child('import time; time.sleep(20)', timeout=0.3)
        self.assertEqual(result.returncode, 124, result.stderr)

    def test_output_limit(self):
        result, output = self.child("import os,time; block=b'x'*65536\nwhile True: os.write(1, block); time.sleep(.001)")
        self.assertEqual(result.returncode, 125, result.stderr)
        if os.name == 'posix':
            self.assertLessEqual(len(output), 1 << 20)

    def test_start_failure(self):
        supported, reason = capped_run.limits_available()
        if not supported:
            self.skipTest(reason)
        result = subprocess.run(
            [sys.executable, '-I', str(HERE / 'capped_run.py'), '--out', str(self.log),
             '--', str(self.root / 'missing-executable')], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 127, result.stderr)
        self.assertIn(b'start failed', result.stderr)

    @unittest.skipUnless(os.name == 'posix', 'POSIX process groups')
    def test_timeout_kills_descendants(self):
        marker = self.root / 'escaped-child'
        grandchild = 'import time; from pathlib import Path; time.sleep(1.5); Path(%r).touch()' % str(marker)
        source = 'import subprocess,sys,time; subprocess.Popen([sys.executable,"-c",%r]); time.sleep(20)' % grandchild
        result, unused = self.child(source, timeout=0.3)
        self.assertEqual(result.returncode, 124, result.stderr)
        time.sleep(1.6)
        self.assertFalse(marker.exists(), 'descendant survived the process-group timeout')

    @unittest.skipUnless(os.name == 'posix', 'POSIX RSS monitoring')
    def test_rss_limit(self):
        import capped_run_posix
        supported, reason = capped_run_posix.limits_available()
        if not supported:
            self.skipTest(reason)
        # Isolate the RSS monitor from Linux's additional address-space limit.
        with mock.patch.object(capped_run_posix, 'linux_address_limit', return_value=None):
            code = capped_run_posix.run(
                [sys.executable, '-I', '-c', 'import time; a=bytearray(64<<20); time.sleep(10)'],
                self.log, 32 << 20, 5, 1 << 20)
        self.assertEqual(code, 126)
        self.assertIn(b'resident memory limit exceeded', self.log.read_bytes())

    @unittest.skipUnless(os.name == 'posix', 'POSIX monitoring availability')
    def test_missing_monitor_skips_before_child(self):
        import capped_run_posix
        marker = self.root / 'must-not-run'
        with mock.patch.object(capped_run_posix.shutil, 'which', return_value=None):
            code = capped_run_posix.run(
                [sys.executable, '-c', 'from pathlib import Path; Path(%r).touch()' % str(marker)],
                self.log, 128 << 20, 1, 1 << 20)
        self.assertEqual(code, 77)
        self.assertIn(b'SKIP:', self.log.read_bytes())
        self.assertFalse(marker.exists())

    def test_oracle_skip_and_failure_propagation(self):
        script = self.root / 'oracle.py'
        script.write_text('raise SystemExit(23)\n')
        with mock.patch.object(sys, 'argv', [str(HERE / 'run_oracle.py'), str(script)]):
            with mock.patch.object(capped_run, 'limits_available', return_value=(False, 'test monitor unavailable')):
                output = io.StringIO()
                with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as caught:
                    runpy.run_path(str(HERE / 'run_oracle.py'), run_name='__main__')
                self.assertEqual(caught.exception.code, 77)
                self.assertIn('SKIP:', output.getvalue())
        with mock.patch.object(sys, 'argv', [str(HERE / 'run_oracle.py'), str(script)]):
            with mock.patch.object(capped_run, 'limits_available', return_value=(True, 'test monitor')):
                with self.assertRaises(SystemExit) as caught:
                    runpy.run_path(str(HERE / 'run_oracle.py'), run_name='__main__')
                self.assertEqual(caught.exception.code, 23)

    def test_missing_log_keeps_runner_failure(self):
        broken = self.root / 'broken-runner.py'
        broken.write_text('raise SystemExit(31)\n')
        with mock.patch.object(layered_capped, 'CAP', broken):
            result = layered_capped.capped(['unused'], self.log)
        self.assertEqual(result.returncode, 31)
        self.assertIn(b'failed before creating', result.stdout)

    @unittest.skipUnless(os.name == 'posix', 'POSIX process groups')
    def test_cleanup_permission_errors_are_not_hidden(self):
        import capped_run_posix
        process = mock.Mock(pid=12345)
        with mock.patch.object(capped_run_posix.os, 'killpg', side_effect=PermissionError):
            process.poll.return_value = None
            with self.assertRaises(PermissionError):
                capped_run_posix.kill_group(process)
            process.poll.return_value = 0
            with mock.patch.object(capped_run_posix, 'group_rss', return_value=4096):
                with self.assertRaises(PermissionError):
                    capped_run_posix.kill_group(process)
            with mock.patch.object(capped_run_posix, 'group_rss', return_value=0):
                capped_run_posix.kill_group(process)


if __name__ == '__main__':
    unittest.main()
