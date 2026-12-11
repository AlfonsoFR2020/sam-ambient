"""Cross-platform structured subprocess adapter with bounded output."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import time
from collections.abc import Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from sam_ambient.adapters.windows_job import WindowsJobProcess
from sam_ambient.core.tools.process import ProcessOutcome
from sam_ambient.core.turns import CancellationToken

_SAFE_ENVIRONMENT = frozenset(
    {
        "COMSPEC",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "WINDIR",
    }
)


class SubprocessAdapter:
    async def run(
        self,
        executable: str,
        arguments: Sequence[str],
        *,
        cwd: Path,
        timeout_s: float,
        stdout_limit: int,
        stderr_limit: int,
        cancellation: CancellationToken,
    ) -> ProcessOutcome:
        cancellation.raise_if_cancelled()
        started = time.monotonic_ns()
        deadline = asyncio.get_running_loop().time() + timeout_s
        process = await self._spawn(executable, arguments, cwd, cancellation)
        stdout, stderr = _CapturedOutput(stdout_limit), _CapturedOutput(stderr_limit)
        completion = asyncio.gather(
            process.wait(),
            stdout.drain(process.stdout),
            stderr.drain(process.stderr),
            return_exceptions=True,
        )
        cancellation_task = asyncio.create_task(cancellation.wait())
        cleanup_incomplete = False
        retirement = None
        try:
            done, _pending = await asyncio.wait(
                {completion, cancellation_task},
                timeout=max(0, deadline - asyncio.get_running_loop().time()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancellation_task in done:
                cancellation.raise_if_cancelled()
            timed_out = completion not in done
            if not timed_out:
                for result in completion.result():
                    if isinstance(result, BaseException):
                        raise result
            if timed_out or isinstance(process, _WindowsStreamProcess):
                retirement = asyncio.create_task(_retire(process, completion))
                cleanup_incomplete = not await asyncio.shield(retirement)
        except BaseException:
            if retirement is None:
                retirement = asyncio.create_task(_retire(process, completion))
            await asyncio.shield(retirement)
            raise
        finally:
            cancellation_task.cancel()
            await asyncio.gather(cancellation_task, return_exceptions=True)
        duration_ms = max(0, (time.monotonic_ns() - started) // 1_000_000)
        return ProcessOutcome(
            exit_code=process.returncode,
            stdout=stdout.data.decode("utf-8", errors="replace"),
            stderr=stderr.data.decode("utf-8", errors="replace"),
            stdout_bytes=stdout.total_bytes,
            stderr_bytes=stderr.total_bytes,
            stdout_truncated=stdout.truncated,
            stderr_truncated=stderr.truncated,
            duration_ms=duration_ms,
            timed_out=timed_out,
            cleanup_incomplete=cleanup_incomplete,
        )

    async def _spawn(
        self,
        executable: str,
        arguments: Sequence[str],
        cwd: Path,
        cancellation: CancellationToken,
    ) -> asyncio.subprocess.Process | _WindowsStreamProcess:
        cancellation.raise_if_cancelled()
        platform_options: dict[str, object] = {}
        if os.name == "nt":
            platform_options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            platform_options["start_new_session"] = True
        process = await asyncio.create_subprocess_exec(
            executable,
            *arguments,
            cwd=str(cwd),
            env=_safe_environment(),
            stdin=subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **platform_options,
        )
        if process.stdout is None or process.stderr is None:
            await _stop_process(process)
            process._transport.close()
            raise RuntimeError("subprocess pipes were not created")
        return process


class WindowsJobSubprocessAdapter(SubprocessAdapter):
    """Run a trusted absolute executable with job-owned descendants and captured streams."""

    async def _spawn(
        self,
        executable: str,
        arguments: Sequence[str],
        cwd: Path,
        cancellation: CancellationToken,
    ) -> _WindowsStreamProcess:
        if os.name != "nt":
            raise OSError("Windows Job Object capture requires Windows")
        return await _WindowsStreamProcess.launch(Path(executable), arguments, cwd, cancellation)


@dataclass(slots=True)
class _WindowsStreamProcess:
    job: WindowsJobProcess
    stdout: asyncio.StreamReader
    stderr: asyncio.StreamReader
    readers: ExitStack

    @property
    def returncode(self) -> int | None:
        return self.job.returncode

    async def wait(self) -> int | None:
        return await self.job.wait()

    @classmethod
    async def launch(
        cls, executable: Path, arguments: Sequence[str], cwd: Path, cancellation: CancellationToken
    ) -> _WindowsStreamProcess:
        import _winapi
        import msvcrt
        from asyncio import windows_utils

        loop = asyncio.get_running_loop()
        job = None
        with ExitStack() as read_transports:
            try:
                with ExitStack() as child_ends:
                    stdin_fd = os.open(os.devnull, os.O_RDONLY | os.O_BINARY)
                    child_ends.callback(os.close, stdin_fd)
                    child_handles = [msvcrt.get_osfhandle(stdin_fd)]
                    readers = []
                    for _ in range(2):
                        # The proactor reads overlapped handles. Child stdio uses ordinary writes.
                        read_handle, write_handle = windows_utils.pipe(overlapped=(True, False))
                        child_ends.callback(_winapi.CloseHandle, write_handle)
                        child_handles.append(write_handle)
                        pipe = windows_utils.PipeHandle(read_handle)
                        reader = asyncio.StreamReader()
                        protocol = asyncio.StreamReaderProtocol(reader)
                        try:
                            transport, _ = await loop.connect_read_pipe(
                                lambda protocol=protocol: protocol, pipe
                            )
                        except BaseException:
                            pipe.close()
                            raise
                        read_transports.callback(transport.close)
                        readers.append(reader)
                    cancellation.raise_if_cancelled()
                    startup = subprocess.STARTUPINFO()
                    startup.dwFlags |= subprocess.STARTF_USESTDHANDLES
                    startup.hStdInput, startup.hStdOutput, startup.hStdError = child_handles
                    startup.lpAttributeList = {"handle_list": child_handles}
                    for handle in child_handles:
                        os.set_handle_inheritable(handle, True)
                    job = WindowsJobProcess.launch(
                        executable,
                        arguments,
                        cwd=cwd,
                        env=_safe_environment(),
                        startup_info=startup,
                    )
            except BaseException:
                if job is not None:
                    await asyncio.shield(job.retire(timeout_s=1.0))
                raise
            return cls(job, readers[0], readers[1], read_transports.pop_all())


class _CapturedOutput:
    def __init__(self, limit: int) -> None:
        self.data = bytearray()
        self.total_bytes = 0
        self.limit = limit

    @property
    def truncated(self) -> bool:
        return self.total_bytes > self.limit

    async def drain(self, reader: asyncio.StreamReader) -> None:
        while chunk := await reader.read(16_384):
            self.total_bytes += len(chunk)
            remaining = self.limit - len(self.data)
            if remaining > 0:
                self.data.extend(chunk[:remaining])


def _safe_environment() -> dict[str, str]:
    if os.name == "nt":
        return {
            name: value for name, value in os.environ.items() if name.upper() in _SAFE_ENVIRONMENT
        }
    return {name: value for name, value in os.environ.items() if name in _SAFE_ENVIRONMENT}


async def _retire(
    process: asyncio.subprocess.Process | _WindowsStreamProcess, completion: asyncio.Future
) -> bool:
    try:
        try:
            if isinstance(process, _WindowsStreamProcess):
                if not await process.job.retire(timeout_s=1.0):
                    return False
            else:
                await _stop_process(process)
        except OSError:
            return False
        done, _ = await asyncio.wait((completion,), timeout=0.25)
        return (
            process.returncode is not None
            and bool(done)
            and not any(isinstance(result, BaseException) for result in completion.result())
        )
    finally:
        if isinstance(process, _WindowsStreamProcess):
            process.readers.close()
        elif not completion.done():
            # asyncio's Process exposes readers but no public close for their pipes.
            # Close this process's transport without signalling a detached group by PID.
            process._transport.close()
        if not completion.done():
            completion.cancel()
        await asyncio.gather(completion, return_exceptions=True)


async def _stop_process(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    try:
        if os.name == "nt":
            process.terminate()
        else:
            os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=0.5)
        return
    except TimeoutError:
        pass
    try:
        if os.name == "nt":
            process.kill()
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=0.5)
    except TimeoutError:
        pass
