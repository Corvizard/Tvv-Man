"""
winjob.py — "when this goes, everything it started goes too" (Windows)
======================================================================

On Linux the supervisor starts each channel in its own process group and
can kill the whole group — the broadcaster and the FFmpeg it started — in
one go. Windows has no process groups; its equivalent is a Job Object: a
container that processes are placed in, with a rule that when the container
is closed, everything in it is ended. Children of a process in a job join
the same job automatically, so FFmpeg is covered too.

Each channel gets one Job. It is closed, ending everything in it, when:
  - the supervisor asks (terminate), after a channel stops or crashes, or
  - TVV Man itself exits or is killed: Windows closes its handles for it.

On any other system Job does nothing, so callers need no platform checks.

Written on Linux. Has run in production on Windows since 2026-10-06: killing
TVV Man takes each channel and its FFmpeg down within a second. The Job
around cloudflared (tunnel.py) has not been checked there.
"""

import os
import subprocess

_KILL_ON_JOB_CLOSE = 0x2000
_EXTENDED_LIMIT_INFORMATION = 9


class Job:

    def __init__(self):
        self.handle = None
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes

            class BasicLimits(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                            ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD),
                            ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t),
                            ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t),
                            ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class IoCounters(ctypes.Structure):
                _fields_ = [(name, ctypes.c_uint64) for name in (
                    "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

            class ExtendedLimits(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", BasicLimits),
                            ("IoInfo", IoCounters),
                            ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]

            self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._k32.CreateJobObjectW.restype = wintypes.HANDLE
            self._k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            self._k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            self._k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            self._k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            self._k32.CloseHandle.argtypes = [wintypes.HANDLE]

            handle = self._k32.CreateJobObjectW(None, None)
            limits = ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
            if handle and self._k32.SetInformationJobObject(
                    handle, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)):
                self.handle = handle
        except Exception:
            self.handle = None      # no job: channels still run, just without this safety net

    def add(self, proc: subprocess.Popen):
        """Put a just-started child (and so everything it starts) in the job."""
        if self.handle:
            self._k32.AssignProcessToJobObject(self.handle, int(proc._handle))

    def terminate(self):
        """End everything in the job now."""
        if self.handle:
            self._k32.TerminateJobObject(self.handle, 1)

    def close(self):
        if self.handle:
            self._k32.CloseHandle(self.handle)
            self.handle = None
