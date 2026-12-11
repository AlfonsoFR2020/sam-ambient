"""Owned Windows job launch primitive for trusted structured process adapters."""

from __future__ import annotations

import asyncio
import ctypes
import math
import subprocess
from collections.abc import Mapping, Sequence
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class JobApi(Protocol):
    def create_job(self) -> int: ...
    def create_suspended(
        self,
        executable: Path,
        arguments: Sequence[str],
        cwd: Path,
        env: Mapping[str, str],
        startup_info: subprocess.STARTUPINFO | None,
    ) -> tuple[int, int, int]: ...
    def assign(self, job: int, process: int) -> None: ...
    def resume(self, thread: int) -> None: ...
    def terminate_process(self, process: int) -> None: ...
    def terminate_job(self, job: int) -> None: ...
    def exited(self, process: int) -> bool: ...
    def exit_code(self, process: int) -> int: ...
    def active_processes(self, job: int) -> int: ...
    def close(self, handle: int) -> None: ...


@dataclass(slots=True)
class WindowsJobProcess:
    pid: int
    _api: JobApi
    _job: int
    _process: int
    returncode: int | None = None
    _retirement: asyncio.Task[bool] | None = None

    @classmethod
    def launch(
        cls,
        executable: Path,
        arguments: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        startup_info: subprocess.STARTUPINFO | None = None,
        api: JobApi | None = None,
    ) -> WindowsJobProcess:
        """The caller provides trusted paths, environment, and an explicit handle allowlist."""
        api = api or _WindowsJobApi()
        job = api.create_job()
        process = thread = None
        assigned = False
        try:
            process, thread, pid = api.create_suspended(
                executable, arguments, cwd, env, startup_info
            )
            api.assign(job, process)
            assigned = True
            api.resume(thread)
            closed_thread, thread = thread, None
            api.close(closed_thread)
            return cls(pid, api, job, process)
        except BaseException:
            try:
                if assigned:
                    api.terminate_job(job)
                elif process is not None:
                    api.terminate_process(process)
            finally:
                try:
                    if process is not None:
                        api.close(process)
                finally:
                    api.close(job)
            raise
        finally:
            if thread is not None:
                api.close(thread)

    async def wait(self) -> int | None:
        while self.returncode is None:
            if self._retirement is not None and self._retirement.done():
                break
            if self._observe_exit():
                break
            await asyncio.sleep(0.025)
        return self.returncode

    def _observe_exit(self) -> bool:
        if self.returncode is None and self._api.exited(self._process):
            self.returncode = self._api.exit_code(self._process)
        return self.returncode is not None

    async def retire(self, *, timeout_s: float) -> bool:
        """Terminate our job and report whether process exit and zero members were observed."""
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("job retirement needs a finite positive timeout")
        if self._retirement is None:
            self._retirement = asyncio.create_task(self._retire(timeout_s))
        return await asyncio.shield(self._retirement)

    async def _retire(self, timeout_s: float) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        try:
            self._api.terminate_job(self._job)
            while True:
                if self._observe_exit() and self._api.active_processes(self._job) == 0:
                    return True
                remaining = deadline - loop.time()
                if remaining <= 0:
                    return False
                await asyncio.sleep(min(0.025, remaining))
        except OSError:
            return False
        finally:
            try:
                self._api.close(self._process)
            finally:
                self._api.close(self._job)


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("per_process_time", ctypes.c_int64),
        ("per_job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_limit", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling_class", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicLimits),
        ("io_counters", ctypes.c_uint64 * 6),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    ]


class _Accounting(ctypes.Structure):
    _fields_ = [
        ("times", ctypes.c_int64 * 4),
        ("page_faults", wintypes.DWORD),
        ("total_processes", wintypes.DWORD),
        ("active_processes", wintypes.DWORD),
        ("terminated_processes", wintypes.DWORD),
    ]


class _WindowsJobApi:
    def __init__(self) -> None:
        import _winapi

        self.winapi = _winapi
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle, dword, pointer = wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p
        functions = (
            ("CreateJobObjectW", (pointer, wintypes.LPCWSTR), handle),
            ("SetInformationJobObject", (handle, ctypes.c_int, pointer, dword), wintypes.BOOL),
            ("AssignProcessToJobObject", (handle, handle), wintypes.BOOL),
            ("TerminateJobObject", (handle, wintypes.UINT), wintypes.BOOL),
            (
                "QueryInformationJobObject",
                (handle, ctypes.c_int, pointer, dword, pointer),
                wintypes.BOOL,
            ),
            ("ResumeThread", (handle,), dword),
        )
        for name, args, result in functions:
            function = getattr(kernel, name)
            function.argtypes = args
            function.restype = result
        self.kernel = kernel

    def create_job(self) -> int:
        job = self.kernel.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedLimits()
        # KILL_ON_JOB_CLOSE. No breakaway flags or inherited job handle.
        limits.basic.flags = 0x2000
        if not self.kernel.SetInformationJobObject(
            job, 9, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close(job)
            raise error
        return job

    def create_suspended(self, executable, arguments, cwd, env, startup_info):
        if (
            not executable.is_absolute()
            or not cwd.is_absolute()
            or executable.suffix.lower() != ".exe"
        ):
            raise ValueError("managed Windows launch requires absolute executable and CWD paths")
        startup_info = startup_info or subprocess.STARTUPINFO()
        handles = (startup_info.lpAttributeList or {}).get("handle_list", [])
        if startup_info.dwFlags & subprocess.STARTF_USESTDHANDLES and not all(
            handle is not None and handle in handles
            for handle in (startup_info.hStdInput, startup_info.hStdOutput, startup_info.hStdError)
        ):
            raise ValueError("all standard handles must be explicitly allowed")
        program = str(executable)
        process, thread, pid, _ = self.winapi.CreateProcess(
            program,
            subprocess.list2cmdline([program, *arguments]),
            None,
            None,
            bool(handles),
            0x00000004 | subprocess.CREATE_NO_WINDOW,
            dict(env),
            str(cwd),
            startup_info,
        )
        return process, thread, pid

    def assign(self, job: int, process: int) -> None:
        if not self.kernel.AssignProcessToJobObject(job, process):
            raise ctypes.WinError(ctypes.get_last_error())

    def resume(self, thread: int) -> None:
        if self.kernel.ResumeThread(thread) != 1:
            raise OSError("could not release the initial suspend on the owned process")

    def terminate_process(self, process: int) -> None:
        if not self.exited(process):
            self.winapi.TerminateProcess(process, 1)

    def terminate_job(self, job: int) -> None:
        if not self.kernel.TerminateJobObject(job, 1):
            raise ctypes.WinError(ctypes.get_last_error())

    def exited(self, process: int) -> bool:
        return self.winapi.WaitForSingleObject(process, 0) == self.winapi.WAIT_OBJECT_0

    def exit_code(self, process: int) -> int:
        return self.winapi.GetExitCodeProcess(process)

    def active_processes(self, job: int) -> int:
        accounting = _Accounting()
        if not self.kernel.QueryInformationJobObject(
            job,
            1,
            ctypes.byref(accounting),
            ctypes.sizeof(accounting),
            None,
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return accounting.active_processes

    def close(self, handle: int) -> None:
        self.winapi.CloseHandle(handle)
