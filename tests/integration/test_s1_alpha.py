"""Durable completion and typed recovery using fake TTS/output and real temporary SQLite."""

import asyncio
import json
import os
import re
from pathlib import Path

import pytest

from sam_ambient.core.protocol import EventType
from sam_ambient.core.storage.sqlite import RuntimeStateError
from tests.integration.test_incremental_delivery import runtime_for


@pytest.mark.parametrize("incremental", [False, True], ids=["whole-answer", "opt-in"])
def test_failed_assistant_persistence_cannot_report_completion_and_typed_recovery_works(
    tmp_path, monkeypatch, incremental
):
    async def run():
        runtime, tts, output, events = runtime_for(
            tmp_path, enabled=incremental, answer="Synthetic saved answer."
        )
        append = runtime.state.append
        fail = True

        def write(**kwargs):
            if fail and kwargs["role"] == "assistant":
                raise RuntimeStateError("Synthetic persistence refusal")
            return append(**kwargs)

        monkeypatch.setattr(runtime.state, "append", write)
        try:
            ready = runtime._ready_event().to_dict()
            old = runtime.submit_user_message("Synthetic first request", origin_command_id="first")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert not any(
                event.type == EventType.MODEL_COMPLETED and event.generation_id == old
                for event in events
            )
            assert any(
                event.type == EventType.COMPONENT_ERROR and event.generation_id == old
                for event in events
            )
            assert not tts.calls and not output.accepted
            assert [item.role for item in runtime.state.recent(session_id=runtime.session_id)] == [
                "user"
            ]
            failed = [event.to_dict() for event in events]
            events.clear()
            fail = False
            runtime.submit_user_message("Synthetic recovery", origin_command_id="recovery")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert runtime.conversations.history[-1].content == "Synthetic saved answer."
            assert any(
                event.type == EventType.MODEL_COMPLETED and event.generation_id != old
                for event in events
            )
            destination = os.environ.get("SAM_S1_TRACE")
            if destination and not incremental:
                aliases = {runtime.session_id: "s1-session"}

                def normalize(value):
                    if isinstance(value, str):

                        def identity(match):
                            aliases.setdefault(match[0], f"identity-{len(aliases)}")
                            return aliases[match[0]]

                        return aliases.get(
                            value,
                            re.sub(
                                r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32}",
                                identity,
                                value,
                            ),
                        )
                    if isinstance(value, list):
                        return [normalize(item) for item in value]
                    if isinstance(value, dict):
                        return {
                            key: 0 if key in {"monotonic_ms", "updated_at_ms"} else normalize(item)
                            for key, item in value.items()
                        }
                    return value

                stages = normalize(
                    [
                        {"name": "ready", "events": [ready]},
                        {"name": "failed", "events": failed},
                        {"name": "recovered", "events": [event.to_dict() for event in events]},
                    ]
                )
                sequence = 0
                for stage in stages:
                    for event in stage["events"]:
                        sequence += 1
                        event["monotonic_ms"] = sequence
                await asyncio.to_thread(
                    Path(destination).write_text,
                    json.dumps(stages, indent=2) + "\n",
                    encoding="utf8",
                )
        finally:
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("incremental", [False, True], ids=["whole-answer", "opt-in"])
def test_completion_observers_already_see_saved_assistant_text(tmp_path, incremental):
    async def run():
        runtime, _, _, _ = runtime_for(
            tmp_path, enabled=incremental, answer="Synthetic durable answer."
        )
        observed = []

        def observe(event):
            if event.type == EventType.MODEL_COMPLETED:
                observed.append(runtime.state.read_conversation(event.session_id).history[-1])

        runtime.events.add_observer(observe)
        try:
            runtime.submit_user_message("Synthetic request")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert len(observed) == 1 and observed[0].role == "assistant"
            assert observed[0].content == "Synthetic durable answer."
        finally:
            await runtime.close()

    asyncio.run(run())


def test_supersession_while_waiting_to_persist_cannot_publish_a_retired_completion(
    tmp_path, monkeypatch
):
    async def run():
        runtime, _, _, events = runtime_for(tmp_path, enabled=False, answer="Synthetic answer.")
        entered, release = asyncio.Event(), asyncio.Event()
        remember = runtime._remember_conversation_message
        pause = True

        async def gated(session, turn, role, text):
            nonlocal pause
            if role == "assistant" and pause:
                pause = False
                entered.set()
                await release.wait()
            return await remember(session, turn, role, text)

        monkeypatch.setattr(runtime, "_remember_conversation_message", gated)
        try:
            old = runtime.submit_user_message("Synthetic old request")
            await asyncio.wait_for(entered.wait(), 1)
            assert not any(
                event.type == EventType.MODEL_COMPLETED and event.generation_id == old
                for event in events
            )
            current = runtime.submit_user_message("Synthetic next request")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert any(
                event.type == EventType.MODEL_COMPLETED and event.generation_id == current
                for event in events
            )
            assert not any(
                event.type == EventType.MODEL_COMPLETED and event.generation_id == old
                for event in events
            )
            assert [
                item.role for item in runtime.state.recent(session_id=runtime.session_id)
            ].count("assistant") == 1
        finally:
            release.set()
            await runtime.close()

    asyncio.run(run())


def test_successful_history_append_survives_a_snapshot_refresh_failure(tmp_path, monkeypatch):
    async def run():
        runtime, _, output, events = runtime_for(
            tmp_path, enabled=False, answer="Synthetic saved answer."
        )

        def unavailable(_session_id):
            raise RuntimeStateError("Synthetic refresh failure after append")

        monkeypatch.setattr(runtime.state, "read_conversation", unavailable)
        try:
            generation = runtime.submit_user_message("Synthetic request", origin_command_id="typed")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert [item.role for item in runtime.state.recent(session_id=runtime.session_id)] == [
                "user",
                "assistant",
            ]
            assert [item.role for item in runtime.conversations.history] == ["user", "assistant"]
            assert any(
                event.type == EventType.MODEL_COMPLETED and event.generation_id == generation
                for event in events
            )
            assert output.accepted
        finally:
            await runtime.close()

    asyncio.run(run())
