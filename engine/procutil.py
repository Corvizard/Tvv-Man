"""
procutil.py — the few process operations that differ between systems
====================================================================

Unix has signals for "freeze this process" and "carry on"; Windows has no
signals but offers the same two operations as system calls. Everything
that needs them goes through here, so the rest of the engine has no
platform checks.

The Windows paths were written on Linux and have since run in production on
Windows (Pause really freezes FFmpeg; Resume carries on). See the notes on
each function.
"""

import os
import signal
import subprocess

# On Windows a program started by a windowless app would otherwise flash a
# console window of its own. 0 on other systems, where the flag doesn't exist.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _nt_call(name: str, proc: subprocess.Popen) -> bool:
    """NtSuspendProcess / NtResumeProcess on a child's process handle."""
    import ctypes
    from ctypes import wintypes
    function = getattr(ctypes.windll.ntdll, name)
    function.argtypes = [wintypes.HANDLE]
    function.restype = ctypes.c_long
    # Popen keeps the handle Windows gave it for the child in _handle.
    return function(int(proc._handle)) == 0


def suspend(proc: subprocess.Popen) -> bool:
    """Freeze a running child process. Returns False if it couldn't be."""
    if proc is None or proc.poll() is not None:
        return False
    try:
        if os.name == "nt":
            return _nt_call("NtSuspendProcess", proc)
        proc.send_signal(signal.SIGSTOP)
        return True
    except (OSError, AttributeError, ValueError):
        return False


def resume(proc: subprocess.Popen) -> bool:
    """Let a frozen child process carry on."""
    if proc is None or proc.poll() is not None:
        return False
    try:
        if os.name == "nt":
            return _nt_call("NtResumeProcess", proc)
        proc.send_signal(signal.SIGCONT)
        return True
    except (OSError, AttributeError, ValueError):
        return False
