"""Acceptance-only guard, loaded explicitly with pytest -p; never production startup."""

import asyncio
import socket
import subprocess

import pytest


@pytest.fixture(autouse=True)
def m1_offline_only(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("M1 acceptance forbids live network/listener or subprocess execution")

    async def forbidden_async(*_args, **_kwargs):
        forbidden()

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden_async)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", forbidden_async)
    monkeypatch.setattr(asyncio.BaseEventLoop, "create_connection", forbidden_async)
    monkeypatch.setattr(asyncio.BaseEventLoop, "create_server", forbidden_async)
