"""Memory cap of the conversion child (ADR-0011 D5). Standard library only.

Windows: a Job Object, set up by the parent before the child is told to start. The kernel refuses every allocation that
would take the process over the cap, and closing the job (also when the parent dies) ends the child. The child asks the
kernel for its own cap before it opens a file, so a cap that is not active is an error, never a silent gap.
Other systems: the child sets RLIMIT_AS on itself. NOT VERIFIED: the app is developed and tested on Windows.
"""
import ctypes
import os

MB = 1024 * 1024

if os.name == "nt":
    from ctypes import wintypes

    _EXTENDED_LIMITS = 9  # JobObjectExtendedLimitInformation
    _ACTIVE_PROCESS, _PROCESS_MEMORY, _DIE_ON_EXCEPTION, _KILL_ON_CLOSE = 0x8, 0x100, 0x400, 0x2000

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("Basic", _BasicLimits), ("IoCounters", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    def _check(ok) -> None:
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())

    def _query(job) -> _ExtendedLimits:
        info = _ExtendedLimits()
        _check(_kernel32.QueryInformationJobObject(job, _EXTENDED_LIMITS, ctypes.byref(info), ctypes.sizeof(info), None))
        return info

    class ChildLimits:
        """Parent side: one job for one child process."""

        def __init__(self, process, memory_bytes: int) -> None:
            self._job = _kernel32.CreateJobObjectW(None, None)
            _check(self._job)
            try:
                info = _ExtendedLimits()
                info.Basic.LimitFlags = _ACTIVE_PROCESS | _PROCESS_MEMORY | _DIE_ON_EXCEPTION | _KILL_ON_CLOSE
                info.Basic.ActiveProcessLimit = 1
                info.ProcessMemoryLimit = memory_bytes
                _check(_kernel32.SetInformationJobObject(
                    self._job, _EXTENDED_LIMITS, ctypes.byref(info), ctypes.sizeof(info)))
                _check(_kernel32.AssignProcessToJobObject(self._job, int(process._handle)))
            except BaseException:
                self.close()
                raise

        def peak_memory_mb(self) -> float | None:
            return _query(self._job).PeakProcessMemoryUsed / MB

        def kill(self) -> None:
            _kernel32.TerminateJobObject(self._job, 1)

        def close(self) -> None:
            if self._job:
                _kernel32.CloseHandle(self._job)
                self._job = None

    def apply_in_child(memory_bytes: int) -> bool:
        """Child side: is the cap the parent promised active on this process?"""
        try:
            info = _query(None)  # None = the job of the calling process
        except OSError:
            return False
        return bool(info.Basic.LimitFlags & _PROCESS_MEMORY) and info.ProcessMemoryLimit <= memory_bytes
else:
    class ChildLimits:
        def __init__(self, process, memory_bytes: int) -> None:
            self._process = process

        def peak_memory_mb(self) -> float | None:
            return None

        def kill(self) -> None:
            self._process.kill()

        def close(self) -> None:
            if self._process.poll() is None:
                self._process.kill()

    def apply_in_child(memory_bytes: int) -> bool:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
        return True
