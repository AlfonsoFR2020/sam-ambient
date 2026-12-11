"""Cancellation must not cancel the subprocess transport's close future."""

import asyncio

import pytest

from sam_ambient.adapters.tts.system import SystemTextToSpeech
from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.core.voice.speech import SpeechVoice, VoiceSelection


def test_cancellation_preserves_pipe_close_future(monkeypatch):
    async def run():
        loop = asyncio.get_running_loop()
        closing = asyncio.Event()
        closed = loop.create_future()
        observed = []

        class Stdin:
            def write(self, _data):
                pass

            async def drain(self):
                pass

            def close(self):
                closing.set()

            async def wait_closed(self):
                await closed

        class Process:
            stdin = Stdin()
            stdout = asyncio.StreamReader()
            stderr = asyncio.StreamReader()
            returncode = None

            def kill(self):
                observed.append(closed.cancelled())
                if not closed.done():
                    closed.set_result(None)
                self.stdout.feed_eof()
                self.stderr.feed_eof()
                self.returncode = -1

            async def wait(self):
                return self.returncode

        process = Process()

        async def spawn(*_args, **_kwargs):
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
        adapter = SystemTextToSpeech(("fake",))
        token = CancellationToken("pipe-close")
        selection = VoiceSelection("en", SpeechVoice("fake", "en"), "test")
        task = asyncio.create_task(adapter._synthesize_wave("text", token, selection=selection))
        await asyncio.wait_for(closing.wait(), 1)
        await asyncio.sleep(0)
        token.cancel()
        with pytest.raises(OperationCancelled):
            await asyncio.wait_for(task, 1)
        assert observed == [False]
        assert closed.done() and not closed.cancelled()
        assert not adapter._processes

    asyncio.run(run())
