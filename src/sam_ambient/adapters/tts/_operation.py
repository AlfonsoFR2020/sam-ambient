"""One retained system-TTS operation, confined to its owning asyncio loop.

Caller waits never cancel this owner. It owns all child tasks and observes errors.
Unresolved cleanup occupies the adapter's single admission slot until confirmed.
"""

import asyncio
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any
from uuid import uuid4

from sam_ambient.core.cleanup import CleanupOutcome, CleanupState


class SpeechOperation:
    def __init__(self, released: Callable[["SpeechOperation"], None], processes: set):
        self.operation_id = str(uuid4())
        self.process: asyncio.subprocess.Process | None = None
        self.spawn: asyncio.Task | None = None
        self.work: asyncio.Task | None = None
        self.owner: asyncio.Task | None = None
        self.pipe: asyncio.Task | None = None
        self.native: asyncio.Task | None = None
        self.readers: list[asyncio.Task] = []
        self.drains: list[asyncio.Task] = []
        self.file_read: asyncio.Task | None = None
        self.output_path: Path | None = None
        self.revoked = asyncio.Event()
        self.revocation_wait = asyncio.get_running_loop().create_future()
        self.result: bytes | None = None
        self.error: BaseException | None = None
        self.errors: list[str] = []
        self.kill_requested = False
        self.retiring = False
        self.released = False
        self._released = released
        self._processes = processes

    def start(self, work: Coroutine[Any, Any, bytes]) -> None:
        self.work = asyncio.create_task(work)
        self.owner = asyncio.create_task(self._own())
        self.owner.add_done_callback(lambda _task: self._released(self))

    def revoke(self) -> None:
        self.revoked.set()
        if not self.revocation_wait.done():
            self.revocation_wait.set_result(None)
        if self.work is not None and not self.work.done() and not self.work.cancelling():
            self.work.cancel()

    def _observe(self, task: asyncio.Task) -> None:
        if task.cancelled():
            self.errors.append("UnexpectedCleanupCancellation")
        elif (error := task.exception()) is not None:
            self.errors.append(type(error).__name__)

    def track(self, coroutine) -> asyncio.Task:
        task = asyncio.create_task(coroutine)
        task.add_done_callback(self._observe)
        return task

    async def wait(self, budget_s: float) -> None:
        assert self.owner is not None
        await asyncio.wait((self.owner,), timeout=budget_s)

    def snapshot(self) -> CleanupOutcome:
        process = self.process
        native = None if process is None else process.returncode is not None
        pipe = None if self.pipe is None else self.pipe.done() and not self.pipe.cancelled()
        if pipe and self.pipe.exception() is not None:
            pipe = False
        state = (
            CleanupState.FAILED
            if self.errors
            else CleanupState.COMPLETED
            if self.released
            else CleanupState.PENDING_QUARANTINED
        )
        return CleanupOutcome(
            self.operation_id,
            state,
            native,
            pipe,
            bool(self.owner and self.owner.done()),
            self.released,
            tuple(self.errors[:8]),
        )

    async def _own(self) -> None:
        assert self.work is not None
        try:
            self.result = await self.work
        except BaseException as error:
            self.error = error
        finally:
            self.retiring = True
            try:
                await self._retire()
            except BaseException as error:
                # Retain the record even if cleanup itself fails. Never erase the
                # operation just because a waiter, task or native wait failed.
                self.errors.append(type(error).__name__)

    async def _retire(self) -> None:
        # Spawn may finish after work cancellation; retain it until we can kill
        # exactly that child. Shielding work never transfers spawn ownership.
        if self.spawn is not None:
            try:
                self.process = await self.spawn
                self._processes.add(self.process)
            except Exception:
                pass  # Spawn error is returned to the synthesis caller.
        process = self.process
        if process is not None:
            if process.stdin is not None and self.pipe is None:
                try:
                    process.stdin.close()
                    self.pipe = self.track(process.stdin.wait_closed())
                except (OSError, AttributeError) as error:
                    self.errors.append(type(error).__name__)
            if process.returncode is None and not self.kill_requested:
                self.kill_requested = True
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                except OSError as error:
                    self.errors.append(type(error).__name__)
            for reader in self.readers:
                if not reader.done():
                    reader.cancel()
            await asyncio.gather(*self.readers, return_exceptions=True)
            # A paused stdout transport can otherwise hold process.wait() after
            # native exit. Drain/discard only after the original readers stop;
            # never compete for the same StreamReader or retain more PCM.
            for stream in (process.stdout, process.stderr):
                if stream is not None and not stream.at_eof():
                    self.drains.append(self.track(_discard(stream)))
            # One native waiter, shared between successful work and retirement.
            if self.native is None:
                self.native = self.track(process.wait())
            waiting = [self.native]
            if self.pipe is not None:
                waiting.append(self.pipe)
            if self.file_read is not None:
                waiting.append(self.file_read)
            waiting.extend(self.drains)
            await asyncio.gather(*waiting, return_exceptions=True)
        if self.output_path is not None:
            try:
                self.output_path.unlink(missing_ok=True)
            except OSError as error:
                self.errors.append(type(error).__name__)
        self.released = not self.errors and (process is None or process.returncode is not None)


async def _discard(reader: asyncio.StreamReader) -> None:
    remaining = 32 * 1024 * 1024
    while chunk := await reader.read(min(65536, remaining + 1)):
        remaining -= len(chunk)
        if remaining < 0:
            raise RuntimeError("system TTS cleanup drain limit exceeded")
