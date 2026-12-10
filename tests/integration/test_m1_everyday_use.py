"""One runtime/dispatcher/persistence journey. No listener, child or physical service."""

import asyncio
import json
import os
import re
from pathlib import Path

import pytest

from sam_ambient.core.cleanup import CleanupState
from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, ControlCommandType, EventType
from sam_ambient.core.providers import ModelEvent, ModelEventKind
from sam_ambient.core.tools import ToolInvocation, ToolStatus
from sam_ambient.core.turns import CancellationToken
from sam_ambient.runtime import ProviderRefresh, RuntimeConfig, SamRuntime
from tests.integration.test_incremental_delivery import Output, Tts
from tests.unit.test_cli import FakeProvider


def save_trace(path, trace):
    Path(path).write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")


class JourneyProvider(FakeProvider):
    id = "lm-studio"

    def __init__(self):
        self.started, self.release = asyncio.Event(), asyncio.Event()
        self.closed = 0
        self.routes = []

    async def stream_chat(self, messages, tools, *, model, cancellation):
        self.routes.append(model)
        text = messages[-1].content
        if text == "Slow request":
            self.started.set()
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                await self.release.wait()  # Deliberately late fake; runtime must fence it.
            yield ModelEvent(ModelEventKind.TEXT_DELTA, "STALE ANSWER")
        else:
            yield ModelEvent(ModelEventKind.TEXT_DELTA, "Committed answer.")
        yield ModelEvent(ModelEventKind.COMPLETED)

    async def aclose(self):
        self.closed += 1


@pytest.mark.parametrize("with_speech", [False, True], ids=["muted", "fake-output"])
def test_connected_everyday_journey_and_cleanup(tmp_path, with_speech):
    async def run():
        provider = JourneyProvider()
        scan_entered, scan_release, close_entered, close_release = (
            asyncio.Event() for _ in range(4)
        )
        scan_release.set()
        available = True

        class ClosingTts(Tts):
            async def aclose(self):
                close_entered.set()
                await close_release.wait()

        async def refresh(_provider, _model):
            scan_entered.set()
            await scan_release.wait()
            return ProviderRefresh(
                provider if available else None,
                "m1-chat" if available else None,
                "fixture route confirmed" if available else "No conversational model is ready",
                catalog,
            )

        tts = ClosingTts()
        catalog = (
            {
                "id": "lm-studio",
                "running": True,
                "models": [],
                "installed_models": ["m1-chat"],
                "detail": "Synthetic local inventory",
            },
        )
        output = Output()
        runtime = SamRuntime(
            provider,
            RuntimeConfig(
                tmp_path,
                port=0,
                model="m1-chat",
                state_db=tmp_path / "state.db",
                memory_db=tmp_path / "memory.db",
                model_unavailable_reason="Initial discovery pending",
            ),
            provider_refresher=refresh,
            tts=tts,
            audio_output=output,
        )
        runtime.controls.tts_output_enabled = with_speech
        runtime._provider_catalog = catalog
        stages = []
        events = []
        runtime.events.add_observer(events.append)
        # Emulate the bridge's proof admission without opening a socket.
        challenge = runtime.bridge.owner.challenge("m1-core")
        assert runtime.bridge.owner.verify(challenge, runtime.bridge.owner.proof(challenge))
        owner = OwnerConnection(runtime.bridge.owner, "m1-core")
        events.append(runtime._ready_event())

        def stage(name):
            stages.append({"name": name, "events": [e.to_dict() for e in events]})
            events.clear()

        async def command(kind, identity, payload, *, connection=owner):
            event = await runtime.controls.dispatch(
                ControlCommand(
                    type=kind,
                    command_id=identity,
                    monotonic_ms=1,
                    session_id=runtime.session_id,
                    payload=payload,
                ),
                owner_connection=connection,
            )
            events.append(event)
            return event

        async def capability(identity, sequence, kind, args, *, connection=owner):
            result = await command(
                ControlCommandType.CAPABILITY_EXECUTE,
                identity,
                {"sequence": sequence, "capability": kind, "arguments": args},
                connection=connection,
            )
            if result.type == EventType.CONTROL_ACKNOWLEDGED:
                action = runtime.owner_actions.active.get(identity)
                if action is not None:
                    await asyncio.wait_for(action.task, 2)
                return next(
                    e
                    for e in reversed(events)
                    if e.type == EventType.CAPABILITY_STATE and e.payload["request_id"] == identity
                )
            return result

        try:
            stage("startup")
            # A fake discovery adapter reports existing loading protocol, not UI mutation.
            await runtime._publish_provider_status(
                "loading_model", request_id="select", provider="lm-studio", model="m1-chat"
            )
            stage("loading")
            await command(
                ControlCommandType.MODEL_SELECT,
                "select",
                {"provider": "lm-studio", "model": "m1-chat", "remember": False},
            )
            await runtime._provider_refresh_task
            assert runtime._model == "m1-chat" and runtime._model_unavailable_reason is None
            stage("selected")
            await command(
                ControlCommandType.USER_MESSAGE_SUBMIT, "first", {"text": "First request"}
            )
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            if with_speech:
                assert output.accepted
                assert any(e.type == EventType.TTS_STARTED for e in events)
                assert any(e.type == EventType.TTS_COMPLETED for e in events)
                # This fixture explicitly enables only ordinary whole-answer delivery.
                assert len(tts.calls) == 1 and output.calls == 1
                assert runtime.conversations.history[-1].content == "Committed answer."
            stage("first-answer")
            scan_entered.clear()
            scan_release.clear()
            await command(ControlCommandType.PROVIDERS_RESCAN, "scan-race", {})
            await asyncio.wait_for(scan_entered.wait(), 1)
            await command(ControlCommandType.USER_MESSAGE_SUBMIT, "slow", {"text": "Slow request"})
            await asyncio.wait_for(provider.started.wait(), 2)
            scan_release.set()
            await runtime._provider_refresh_task
            blocked = next(e for e in reversed(events) if e.type == "provider.discovery")
            assert runtime._model == "m1-chat" and runtime._model_unavailable_reason is None
            # Regression: desktop must retain the route the runtime still admits.
            assert blocked.payload.get("preserve_current") is True
            assert [
                t.name for t in runtime.tools.provider_schemas() if t.name.startswith("memory.")
            ] == ["memory.propose"]
            forbidden = await runtime.tool_executor.execute(
                ToolInvocation(
                    "model-forgery",
                    "memory.create",
                    {"content": "Untrusted model claim", "kind": "fact", "scope": "personal"},
                    generation_id=runtime.active_generation_id,
                ),
                CancellationToken(),
            )
            assert forbidden.status == ToolStatus.DENIED
            assert not runtime.memory.list(runtime.memory.owner_id)
            stage("scan-during-turn")
            await command(
                ControlCommandType.USER_MESSAGE_SUBMIT, "replacement", {"text": "New request"}
            )
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            provider.release.set()
            # Await every retained old response without arbitrary timing sleeps.
            responses = tuple(runtime._tasks)
            if responses:
                await asyncio.wait_for(asyncio.gather(*responses, return_exceptions=True), 2)
            history = await runtime._conversation_context(runtime.session_id, "future-turn")
            assert [m.content for m in history].count("Committed answer.") == 2
            assert not any("STALE" in m.content for m in history)
            assert all(model == "m1-chat" for model in provider.routes)
            stage("replacement-answer")
            (tmp_path / "notes.txt").write_text("Synthetic owner file", encoding="utf-8")
            inspected = await capability(
                "console", 1, "files.read", {"root": "workspace", "path": "notes.txt"}
            )
            assert inspected.payload["state"] == "completed"
            stage("console")
            denied = await capability(
                "denied",
                1,
                "memory.create",
                {"kind": "fact", "scope": "personal", "content": "Forbidden"},
                connection=None,
            )
            assert denied.type == EventType.CONTROL_REJECTED
            assert not runtime.memory.list(runtime.memory.owner_id)
            created = await capability(
                "memory-create",
                2,
                "memory.create",
                {"kind": "preference", "scope": "personal", "content": "Use concise replies"},
            )
            record = created.payload["result"]["record"]
            assert record["review"] == "reviewed" and record["revision"] == 1
            stale = await capability(
                "memory-stale",
                3,
                "memory.correct",
                {"id": record["id"], "revision": 99, "content": "Wrong revision"},
            )
            assert stale.payload["state"] == "failed"
            listed = await capability("memory-list", 4, "memory.list", {})
            assert listed.payload["result"]["records"][0]["content"] == "Use concise replies"
            assert len(
                await runtime._conversation_context(runtime.session_id, "future-turn")
            ) == len(history)
            stage("memory")
            available = False
            await command(ControlCommandType.PROVIDERS_RESCAN, "failure", {})
            await runtime._provider_refresh_task
            assert runtime._model is None and runtime._model_unavailable_reason
            stage("unavailable")
            available = True
            await command(ControlCommandType.PROVIDERS_RESCAN, "recover", {})
            await runtime._provider_refresh_task
            assert runtime._model == "m1-chat" and runtime._model_unavailable_reason is None
            await command(
                ControlCommandType.USER_MESSAGE_SUBMIT, "after-recovery", {"text": "Continue"}
            )
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert (
                len(await runtime._conversation_context(runtime.session_id, "future-turn"))
                == len(history) + 2
            )
            stage("recovered-answer")
            events.append(runtime._ready_event())
            stage("reattach")
            pending = await runtime.close(wait_budget_s=0.005)
            await asyncio.wait_for(close_entered.wait(), 1)
            assert pending.state == CleanupState.PENDING_QUARANTINED
            assert pending.requires_live_loop and not owner.active
            assert provider.closed >= 1  # TTS pending did not skip independent cleanup.
            close_release.set()
            complete = await runtime.close()
            assert complete.operation_id == pending.operation_id
            assert complete.state == CleanupState.COMPLETED
            assert len(tts.calls) == (3 if with_speech else 0)
            assert output.calls == (3 if with_speech else 0)
            trace_output = os.environ.get("SAM_M1_TRACE")
            if trace_output and with_speech:
                mapping = {runtime.session_id: "session", str(tmp_path): "<workspace>"}

                def normalize(value):
                    if isinstance(value, str):
                        if value in mapping:
                            return mapping[value]
                        return re.sub(
                            r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32}",
                            lambda m: mapping.setdefault(m[0], f"identity-{len(mapping)}"),
                            value,
                        )
                    if isinstance(value, list):
                        return [normalize(v) for v in value]
                    if isinstance(value, dict):
                        return {
                            k: "2000-01-01T00:00:00+00:00"
                            if k in {"created_at", "updated_at"}
                            else 0
                            if k == "updated_at_ms"
                            else normalize(v)
                            for k, v in value.items()
                        }
                    return value

                trace = normalize(stages)
                ordinal = 0
                for section in trace:
                    for event in section["events"]:
                        ordinal += 1
                        event["monotonic_ms"] = ordinal
                await asyncio.to_thread(save_trace, trace_output, trace)
        finally:
            scan_release.set()
            provider.release.set()
            close_release.set()
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "model,reason,preserve",
    [
        (None, "not confirmed", False),
        ("m1-chat", "confirmation lost", False),
        ("m1-chat", None, True),
    ],
)
def test_rescan_response_interlock_reports_only_a_confirmed_route(
    tmp_path, model, reason, preserve
):
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        provider = JourneyProvider()

        async def refresh(_provider, _model):
            entered.set()
            await release.wait()
            return ProviderRefresh(provider, "new-chat", "fake inventory")

        runtime = SamRuntime(
            provider,
            RuntimeConfig(tmp_path, model=model, model_unavailable_reason=reason),
            provider_refresher=refresh,
        )
        events = []
        runtime.events.add_observer(events.append)
        try:
            await runtime._refresh_providers(None, None, False, "interlock")
            await entered.wait()
            runtime._active_done.clear()  # Unit boundary: response admission wins the race.
            release.set()
            await runtime._provider_refresh_task
            terminal = [e for e in events if e.type == "provider.discovery"][-1]
            assert terminal.payload["preserve_current"] is preserve
            assert runtime.provider is provider and runtime._model == model
        finally:
            release.set()
            runtime._active_done.set()
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["completed", "pending_quarantined", "failed"])
def test_cleanup_outcome_reaches_supervisor_exit_without_a_child(
    tmp_path, monkeypatch, capsys, mode
):
    from types import SimpleNamespace

    from sam_ambient.supervisor import cli
    from sam_ambient.supervisor.manager import Supervisor
    from sam_ambient.supervisor.models import ComponentSpec
    from sam_ambient.supervisor.persistence import SupervisorStore
    from sam_ambient.supervisor.stop import ProcessStopOutcome
    from tests.integration.test_incremental_delivery import runtime_for

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        class ClosingTts(Tts):
            async def aclose(self):
                entered.set()
                if mode == "failed":
                    raise RuntimeError("synthetic cleanup failure")
                await release.wait()

        if mode != "pending_quarantined":
            release.set()
        runtime, _, _, _ = runtime_for(tmp_path, enabled=False, tts=ClosingTts())
        try:
            outcome = await runtime.close(wait_budget_s=0.005)
            await entered.wait()
            if mode != "pending_quarantined":
                await asyncio.wait_for(asyncio.shield(runtime._shutdown_task), 1)
                outcome = runtime.cleanup_status
            assert outcome.state.value == mode

            class Child:
                pid = 77  # Fake evidence only; no OS process is created or inspected.
                stop_status = ProcessStopOutcome(
                    "fake-process-stop",
                    "m1-core",
                    pid,
                    1,
                    CleanupState.COMPLETED if mode == "completed" else CleanupState.FAILED,
                    False,
                    True,
                    True,
                    True,
                    child_cleanup_state=outcome.state.value,
                )

                async def stop(self, _timeout, *, intent="quit"):
                    return self.stop_status

            spec = ComponentSpec("sam-core", ("unused-synthetic-command",), tmp_path)
            supervisor = Supervisor((spec,), None, SupervisorStore(tmp_path / "supervisor.db"))
            supervisor._processes["sam-core"] = Child()
            result = await supervisor.shutdown()
            assert result.state == (
                CleanupState.COMPLETED if mode == "completed" else CleanupState.FAILED
            )
            assert not result.requires_live_loop  # Fake parent's own child resources are retired.

            async def application(_args):
                if mode != "completed":
                    raise cli.SupervisorCleanupUnresolved(supervisor)
                return 0

            monkeypatch.setattr(cli, "run", application)
            monkeypatch.setattr(
                cli.os, "_exit", lambda _code: pytest.fail("no live-process exit allowed")
            )
            assert await cli._run_with_stop_boundary(SimpleNamespace()) == (
                0 if mode == "completed" else 3
            )
            if mode != "completed":
                report = json.loads(capsys.readouterr().err.removeprefix("SAM_SUPERVISOR_CLEANUP "))
                assert report["instance_id"] == supervisor.application_instance_id
                assert report["state"] == "failed" and report["failures"] == 1
        finally:
            release.set()
            assert (await runtime.close()).state == (
                CleanupState.FAILED if mode == "failed" else CleanupState.COMPLETED
            )

    asyncio.run(run())
