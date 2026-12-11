"""Opt-in only. Starts bounded, disposable Python processes and no Sam services."""

import asyncio
import ctypes
import os
import select
import subprocess
import sys
from contextlib import ExitStack
from ctypes import wintypes
from pathlib import Path

import pytest

from sam_ambient.adapters.process import SubprocessAdapter, WindowsJobSubprocessAdapter
from sam_ambient.adapters.windows_job import WindowsJobProcess, _WindowsJobApi
from sam_ambient.core.turns import CancellationToken, OperationCancelled

pytestmark = pytest.mark.skipif(
    os.environ.get("SAM_S25H_NATIVE_RETIREMENT") != sys.platform,
    reason="set SAM_S25H_NATIVE_RETIREMENT to win32 or linux for that authorized run",
)

EXE = Path(sys._base_executable if sys.platform == "win32" else sys.executable).resolve()
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SLEEP_ARGS = ("-I", "-c", "import time; time.sleep(8)")
HELPER = """
import os, pathlib, subprocess, sys, time
path = pathlib.Path(sys.argv[1])
child = subprocess.Popen(
    [sys.executable, "-I", "-c", "import time; time.sleep(8)"],
    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
)
temp = path.with_suffix(".tmp")
temp.write_text(f"{os.getpid()} {child.pid}")
temp.replace(path)
time.sleep(8)
"""
STREAM_HELPER = """
import os, pathlib, subprocess, sys, time
path = pathlib.Path(sys.argv[1])
sys.stdout.write("output\\n")
sys.stdout.flush()
sys.stderr.write("error\\n")
sys.stderr.flush()
child = subprocess.Popen(
    [sys.executable, "-I", "-c", "import time; time.sleep(10)"],
    stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr,
    creationflags=subprocess.CREATE_NO_WINDOW,
)
temp = path.with_suffix(".tmp")
temp.write_text(f"{os.getpid()} {child.pid}")
temp.replace(path)
deadline = time.monotonic() + 5
while not path.with_suffix(".exit").exists() and time.monotonic() < deadline:
    time.sleep(0.01)
raise SystemExit(17)
"""


@pytest.fixture
def external_control():
    with subprocess.Popen([str(EXE), *SLEEP_ARGS], stdin=subprocess.DEVNULL) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=3)


async def started(path):
    async with asyncio.timeout(3):
        while not path.exists():  # noqa: ASYNC110 - Marker written by a separate process.
            await asyncio.sleep(0.01)
    return tuple(map(int, path.read_text().split()))


def job_contains(job, process_handle):
    query = job._api.kernel.IsProcessInJob
    query.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
    query.restype = wintypes.BOOL
    member = wintypes.BOOL()
    assert query(process_handle, job._job, ctypes.byref(member))
    return bool(member.value)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object fixture")
def test_job_observes_owned_members_retire(tmp_path, external_control):
    import _winapi

    async def run():
        marker = tmp_path / "owned"
        job = WindowsJobProcess.launch(
            EXE,
            ("-I", "-c", HELPER, str(marker)),
            cwd=tmp_path,
            env={"SystemRoot": os.environ["SystemRoot"]},
        )
        try:
            parent, child_pid = await started(marker)
            assert parent == job.pid and child_pid not in {parent, external_control.pid}
            child = _winapi.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, child_pid)
            try:
                assert job_contains(job, job._process) and job_contains(job, child)
                # Windows may also associate an owned console host with the job.
                assert job._api.active_processes(job._job) >= 2
            finally:
                _winapi.CloseHandle(child)
        finally:
            assert await job.retire(timeout_s=2)
        assert external_control.poll() is None

    asyncio.run(run())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object fixture")
def test_native_child_never_runs_when_assignment_is_rejected(tmp_path):
    class RejectAssignment(_WindowsJobApi):
        def assign(self, job, process):
            raise OSError("fixture refuses assignment")

        def terminate_process(self, process):
            super().terminate_process(process)
            assert self.winapi.WaitForSingleObject(process, 2_000) == self.winapi.WAIT_OBJECT_0

    marker = tmp_path / "unexpected-start"
    with pytest.raises(OSError, match="fixture refuses assignment"):
        WindowsJobProcess.launch(
            EXE,
            ("-I", "-c", HELPER, str(marker)),
            cwd=tmp_path,
            env={"SystemRoot": os.environ["SystemRoot"]},
            api=RejectAssignment(),
        )
    assert not marker.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object fixture")
def test_windows_owned_streams_drain_both_pipes_with_bounded_capture(tmp_path):
    outcome = asyncio.run(
        WindowsJobSubprocessAdapter().run(
            str(EXE),
            (
                "-I",
                "-c",
                "import sys; assert not sys.stdin.buffer.read(); "
                "sys.stdout.buffer.write(b'o' * 40000); "
                "sys.stderr.buffer.write(b'e' * 50000); raise SystemExit(19)",
            ),
            cwd=tmp_path,
            timeout_s=4,
            stdout_limit=9,
            stderr_limit=11,
            cancellation=CancellationToken(),
        )
    )
    assert outcome.exit_code == 19
    assert not outcome.timed_out and not outcome.cleanup_incomplete
    assert outcome.stdout == "o" * 9 and outcome.stdout_bytes == 40_000
    assert outcome.stderr == "e" * 11 and outcome.stderr_bytes == 50_000
    assert outcome.stdout_truncated and outcome.stderr_truncated


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object fixture")
@pytest.mark.parametrize("ending", ["timeout", "token-cancel", "task-cancel"])
def test_windows_owned_descendant_holding_pipes_retires_after_parent_exit(
    tmp_path, external_control, ending
):
    import _winapi

    async def wait_for_exit(handle):
        async with asyncio.timeout(2):
            while _winapi.WaitForSingleObject(handle, 0) != _winapi.WAIT_OBJECT_0:  # noqa: ASYNC110
                await asyncio.sleep(0.01)

    async def run():
        marker = tmp_path / "owned-streams"
        token = CancellationToken()
        task = asyncio.create_task(
            WindowsJobSubprocessAdapter().run(
                str(EXE),
                ("-I", "-c", STREAM_HELPER, str(marker)),
                cwd=tmp_path,
                timeout_s=4,
                stdout_limit=256,
                stderr_limit=256,
                cancellation=token,
            )
        )
        with ExitStack() as observers:
            try:
                handles = []
                for pid in await started(marker):
                    assert pid != external_control.pid
                    handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
                    observers.callback(_winapi.CloseHandle, handle)
                    handles.append(handle)
                parent, child = handles
                marker.with_suffix(".exit").touch()
                await wait_for_exit(parent)
                assert not task.done()
                assert _winapi.WaitForSingleObject(child, 0) == _winapi.WAIT_TIMEOUT
                if ending == "token-cancel":
                    token.cancel("fixture cancellation")
                    with pytest.raises(OperationCancelled):
                        await asyncio.wait_for(task, 6)
                elif ending == "task-cancel":
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await asyncio.wait_for(task, 6)
                else:
                    outcome = await asyncio.wait_for(task, 6)
                    assert outcome.timed_out and not outcome.cleanup_incomplete
                    assert outcome.exit_code == 17
                    assert outcome.stdout.strip() == "output"
                    assert outcome.stderr.strip() == "error"
                await wait_for_exit(child)
                assert external_control.poll() is None
            finally:
                token.cancel("fixture cleanup")
                await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 6)

    asyncio.run(run())


@pytest.mark.skipif(not hasattr(os, "pidfd_open"), reason="Linux pidfd observation required")
@pytest.mark.parametrize("cancel", [False, True], ids=["timeout", "cancel"])
def test_linux_cooperative_group_retires_both_pipe_owners(tmp_path, external_control, cancel):
    async def run():
        marker = tmp_path / "owned"
        token = CancellationToken()
        task = asyncio.create_task(
            SubprocessAdapter().run(
                str(EXE),
                ("-I", "-c", HELPER, str(marker)),
                cwd=tmp_path,
                timeout_s=4,
                stdout_limit=256,
                stderr_limit=256,
                cancellation=token,
            )
        )
        descriptors = []
        try:
            for pid in await started(marker):
                descriptors.append(os.pidfd_open(pid))
            if cancel:
                token.cancel("fixture cancellation")
                with pytest.raises(OperationCancelled):
                    await asyncio.wait_for(task, 6)
            else:
                outcome = await asyncio.wait_for(task, 6)
                assert outcome.timed_out and not outcome.cleanup_incomplete
            for fd in descriptors:
                poll = select.poll()
                poll.register(fd, select.POLLIN)
                assert poll.poll(500), "owned member did not exit"
            assert external_control.poll() is None
        finally:
            token.cancel("fixture cleanup")
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 6)
            for fd in descriptors:
                os.close(fd)

    asyncio.run(run())
