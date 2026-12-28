# Run one command with a hard memory cap, a time limit and an output-size cap (Windows job object).
#
#   python -I capped_run.py [--mem-mb 4096] [--timeout 120] [--out FILE] [--max-out-mb 64] -- cmd args...
#
# The child (and everything it starts) is killed when it commits more than --mem-mb, runs longer than
# --timeout seconds, or writes more than --max-out-mb to --out (stdout+stderr go to --out, never to memory).
# Exit code: the child's, or 124 timeout, 125 output cap, 126 memory cap (best effort), 127 start failure.
import ctypes
import ctypes.wintypes as w
import os
import subprocess
import sys
import time

k32 = ctypes.windll.kernel32


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "wr", "o", "rb", "wb", "ob")]


class BASIC(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]


class EXT(ctypes.Structure):
    _fields_ = [("Basic", BASIC), ("Io", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


def main():
    a = sys.argv[1:]
    if "--" not in a:
        print(__doc__ or "usage: capped_run.py [opts] -- cmd", file=sys.stderr)
        return 2
    opts, cmd = a[:a.index("--")], a[a.index("--") + 1:]
    def opt(name, default):
        return opts[opts.index(name) + 1] if name in opts else default
    mem = int(opt("--mem-mb", "4096")) << 20
    timeout = float(opt("--timeout", "120"))
    out = opt("--out", os.devnull)
    max_out = int(opt("--max-out-mb", "64")) << 20

    job = k32.CreateJobObjectW(None, None)
    info = EXT()
    # 0x100 PROCESS_MEMORY, 0x200 JOB_MEMORY, 0x2000 KILL_ON_JOB_CLOSE
    info.Basic.LimitFlags = 0x100 | 0x200 | 0x2000
    info.ProcessMemoryLimit = mem
    info.JobMemoryLimit = mem * 2
    if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        print("capped_run: SetInformationJobObject failed", file=sys.stderr)
        return 127
    with open(out, "wb") as f:
        try:
            p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 creationflags=0x4)  # CREATE_SUSPENDED
        except OSError as e:
            print("capped_run: start failed: %s" % e, file=sys.stderr)
            return 127
        h = k32.OpenProcess(0x1F0FFF, False, p.pid)
        k32.AssignProcessToJobObject(job, h)
        # resume the main thread
        ntdll = ctypes.windll.ntdll
        ntdll.NtResumeProcess(h)
        k32.CloseHandle(h)
        t0 = time.time()
        code = None
        while True:
            r = p.poll()
            if r is not None:
                code = r
                break
            if time.time() - t0 > timeout:
                code = 124
                break
            if out != os.devnull and os.path.getsize(out) > max_out:
                code = 125
                break
            time.sleep(0.05)
    k32.TerminateJobObject(job, code if code is not None else 1)
    k32.CloseHandle(job)
    if code not in (124, 125) and code is not None and code & 0xFFFFFFFF in (0xC0000017, 0xC000012D):
        code = 126
    return code


if __name__ == "__main__":
    sys.exit(main())
