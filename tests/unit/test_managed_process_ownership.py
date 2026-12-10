import asyncio
import subprocess
from pathlib import Path

import pytest

from sam_ambient.adapters.process import SubprocessAdapter
from sam_ambient.adapters.windows_job import WindowsJobProcess
from sam_ambient.core.turns import CancellationToken


class JobApi:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail
        self.active = 0

    def record(self, name, *args):
        self.calls.append((name, *args))
        if self.fail == name:
            raise OSError(name)

    def create_job(self):
        self.record("job")
        return 1

    def create_suspended(self, executable, arguments, cwd, env, startup_info):
        self.record("create", executable, tuple(arguments), cwd, env, startup_info)
        return 2, 3, 4

    def assign(self, job, process):
        self.record("assign", job, process)

    def resume(self, thread):
        self.record("resume", thread)

    def terminate_process(self, process):
        self.record("terminate_process", process)

    def terminate_job(self, job):
        self.record("terminate_job", job)

    def exited(self, process):
        self.record("exited", process)
        return True

    def exit_code(self, process):
        self.record("exit_code", process)
        return 17

    def active_processes(self, job):
        self.record("active", job)
        return self.active

    def close(self, handle):
        self.record("close", handle)


def launch(api):
    return WindowsJobProcess.launch(
        Path("trusted-tool"),
        ("status",),
        cwd=Path("workspace"),
        env={},
        startup_info=subprocess.STARTUPINFO() if hasattr(subprocess, "STARTUPINFO") else None,
        api=api,
    )


def test_paused_process_is_assigned_before_resume_and_retirement_observes_whole_job():
    api = JobApi()
    process = launch(api)
    assert [call[0] for call in api.calls] == ["job", "create", "assign", "resume", "close"]
    assert asyncio.run(process.retire(timeout_s=0.01))
    assert process.returncode == 17
    assert api.calls[-6:] == [
        ("terminate_job", 1),
        ("exited", 2),
        ("exit_code", 2),
        ("active", 1),
        ("close", 2),
        ("close", 1),
    ]


@pytest.mark.parametrize("failure", ["create", "assign", "resume"])
def test_failed_launch_never_runs_without_job_and_closes_only_owned_handles(failure):
    api = JobApi(fail=failure)
    with pytest.raises(OSError):
        launch(api)
    assert ("close", 1) in api.calls
    if failure == "assign":
        assert ("resume", 3) not in api.calls and ("terminate_process", 2) in api.calls
    if failure == "resume":
        assert ("terminate_job", 1) in api.calls
    if failure == "create":
        assert not any(call[0].startswith("terminate") for call in api.calls)


def test_uncertain_retirement_closes_kill_on_close_job_without_claiming_empty():
    api = JobApi()
    api.active = 1
    process = launch(api)
    assert not asyncio.run(process.retire(timeout_s=0.001))
    assert api.calls[-2:] == [("close", 2), ("close", 1)]


@pytest.mark.parametrize("open_pipe", [False, True])
def test_subprocess_deadline_also_covers_pipes_after_exit(monkeypatch, open_pipe):
    async def run():
        closed = []

        class Transport:
            def close(self):
                closed.append(True)

        class Process:
            returncode = 0
            stdout = asyncio.StreamReader()
            stderr = asyncio.StreamReader()
            _transport = Transport()

            async def wait(self):
                return self.returncode

        process = Process()
        process.stdout.feed_data(b"0123456789")
        if not open_pipe:
            process.stdout.feed_eof()
        process.stderr.feed_eof()

        async def spawn(*_args, **_kwargs):
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
        result = await SubprocessAdapter().run(
            "fake",
            ("fixed",),
            cwd=Path("workspace"),
            timeout_s=0.02,
            stdout_limit=3,
            stderr_limit=3,
            cancellation=CancellationToken(),
        )
        assert result.stdout == "012" and result.stdout_bytes == 10 and result.stdout_truncated
        assert result.timed_out == result.cleanup_incomplete == open_pipe
        assert bool(closed) == open_pipe

    asyncio.run(run())
