"""Explicit S3-only guard/receipt for the 21 inspected disposable exclusions."""

import asyncio
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

RECORDS = []


@pytest.fixture(autouse=True)
def r3_owned_resources(monkeypatch, request):
    owned = []
    original_popen = subprocess.Popen
    original_exec = asyncio.create_subprocess_exec
    original_connect, original_bind = socket.socket.connect, socket.socket.bind
    original_connect_ex = socket.socket.connect_ex

    def admitted(program):
        value = os.fspath(program)
        if Path(value).resolve() == Path(sys.executable).resolve():
            return
        if Path(value).name.lower() == "cmd.exe":
            # Exactly one audited copied-wrapper failure test; it has no environment.
            if "test_windows_wrapper_keeps_failed_environment_message" in request.node.nodeid:
                return
        raise AssertionError("R3 process selection admits only inspected Python children/wrapper")

    class OwnedPopen(original_popen):
        def __init__(self, args, *rest, **kwargs):
            admitted(args[0])
            super().__init__(args, *rest, **kwargs)
            owned.append(self)

    async def create_process(program, *args, **kwargs):
        admitted(program)
        process = await original_exec(program, *args, **kwargs)
        owned.append(process)
        return process

    def local(address):
        if not isinstance(address, tuple) or address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError("R3 socket selection permits only disposable loopback endpoints")

    def connect(sock, address):
        local(address)
        return original_connect(sock, address)

    def bind(sock, address):
        local(address)
        return original_bind(sock, address)

    def connect_ex(sock, address):
        local(address)
        return original_connect_ex(sock, address)

    async def no_shell(*_args, **_kwargs):
        raise AssertionError("No subprocess shell is admitted")

    monkeypatch.setattr(subprocess, "Popen", OwnedPopen)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_process)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", no_shell)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket.socket, "bind", bind)
    yield
    processes = [
        {
            "pid": process.pid,
            "returncode": process.poll()
            if isinstance(process, original_popen)
            else process.returncode,
        }
        for process in owned
    ]
    RECORDS.append({"case": request.node.nodeid, "owned_children": processes})
    assert all(p["returncode"] is not None for p in processes), "Test-owned child survived"


def pytest_sessionfinish(session, exitstatus):
    root = Path(__file__).resolve().parents[2]
    target = root / "docs/evidence/s3/process/owned-resources.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "exitstatus": int(exitstatus),
                "cases": RECORDS,
                "scope": (
                    "Only inspected synthetic Python/cmd children and loopback sockets. "
                    "No native speech."
                ),
            },
            indent=2,
        )
        + "\n"
    )
