"""Keeps Windows from slowing ARCON down.

Windows 11 saves power by running programs without a window more slowly. For ARCON that made speech
recognition and the voice two to four times slower: 2.1 s until an answer instead of 1.6 s. This asks for
normal speed. It costs nothing while ARCON is idle.
"""

import ctypes
import sys
from ctypes import wintypes

PROCESS_SET_INFORMATION = 0x200
POWER_THROTTLING = 4  # ProcessPowerThrottling
EXECUTION_SPEED, TIMER_RESOLUTION = 1, 4


class _State(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


def full_speed(pid: int) -> bool:
    """Whether Windows accepted it."""
    if sys.platform != "win32":
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not handle:
        return False
    state = _State(1, EXECUTION_SPEED | TIMER_RESOLUTION, 0)
    done = kernel32.SetProcessInformation(handle, POWER_THROTTLING, ctypes.byref(state), ctypes.sizeof(state))
    kernel32.CloseHandle(handle)
    return bool(done)


class Family:
    """A program and everything it starts, also later."""

    def __init__(self):
        self._done: set[int] = set()

    def look(self):
        import psutil

        for process in psutil.Process().children(recursive=True):
            if process.pid not in self._done and full_speed(process.pid):
                self._done.add(process.pid)
