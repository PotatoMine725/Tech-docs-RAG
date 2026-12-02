"""Memory counters of one Windows process, in MB (memory Phase 0). Standard library only (ctypes), no psutil.

`memory_mb()` reads this process; `memory_mb(pid)` reads another one (e.g. llama-server). Keys, as in
`embedding_bench.memory_mb`:
- `working_set` / `peak_working_set`: RAM the process touches now / at most so far (the project's budget metric, A1).
- `private` / `peak_private`: memory committed to the process (counts against RAM + pagefile even when untouched).
An empty dict means "not measurable" (not Windows, no such process, no access); callers report it as missing.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
MB = 1024 * 1024


class _Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t)
        for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
        )
    ]


def memory_mb(pid: int | None = None) -> dict[str, float]:
    if os.name != "nt":
        return {}
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
    kernel32.K32GetProcessMemoryInfo.restype = wintypes.BOOL

    own = pid is None or pid == os.getpid()
    if own:
        handle = kernel32.GetCurrentProcess()
    else:
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
        if not handle:
            return {}
    try:
        counters = _Counters()
        counters.cb = ctypes.sizeof(counters)
        if not kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return {}
    finally:
        if not own:
            kernel32.CloseHandle(handle)
    return {
        "working_set": counters.WorkingSetSize / MB,
        "peak_working_set": counters.PeakWorkingSetSize / MB,
        "private": counters.PagefileUsage / MB,
        "peak_private": counters.PeakPagefileUsage / MB,
    }
