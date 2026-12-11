import asyncio

import pytest

from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, EventType
from sam_ambient.core.providers import ProviderResponseError
from sam_ambient.core.tools import ToolInvocation, ToolStatus
from sam_ambient.core.turns import CancellationToken
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.unit.test_cli import FakeProvider

CAPABILITY = "console.git_status_preview"


async def dispatch(runtime, kind, command_id, payload, connection=None, **correlation):
    return await runtime.controls.dispatch(
        ControlCommand(
            type=kind,
            command_id=command_id,
            monotonic_ms=1,
            payload=payload,
            **correlation,
        ),
        owner_connection=connection,
    )


def request(sequence, **arguments):
    return {"capability": CAPABILITY, "sequence": sequence, "arguments": arguments}


async def wait_for_state(events, request_id, state):
    async with asyncio.timeout(2):
        while True:
            event = await events.get()
            if (
                event.type == EventType.CAPABILITY_STATE
                and event.payload["request_id"] == request_id
                and event.payload["state"] == state
            ):
                return event.payload


def test_context_diagnostic_reports_only_admitted_counts_to_owner(tmp_path):
    async def run():
        from json import dumps

        runtime = SamRuntime(
            FakeProvider(), RuntimeConfig(tmp_path, model="fixture", state_db=tmp_path / "state.db")
        )
        owner = OwnerConnection(runtime.bridge.owner, "context-owner")
        events = await runtime.events.subscribe()
        capability = "system.context"

        async def inspect(sequence):
            command = f"context-{sequence}"
            result = await dispatch(
                runtime,
                "control.capability.execute",
                command,
                {"capability": capability, "sequence": sequence, "arguments": {}},
                owner,
            )
            assert result.type == EventType.CONTROL_ACKNOWLEDGED
            return (await wait_for_state(events, command, "completed"))["result"]

        try:
            assert capability not in {schema.name for schema in runtime.tools.provider_schemas()}
            rejected = await dispatch(
                runtime,
                "control.capability.execute",
                "guest-context",
                {"capability": capability, "sequence": 1, "arguments": {}},
            )
            assert rejected.type == EventType.CONTROL_REJECTED
            initial = await inspect(1)
            assert initial["last_request"] is None
            assert initial["request_status"] == "none"
            assert runtime.state is not None
            for index, (text, excluded) in enumerate(
                (("¿Dónde?", False), ("excluded excerpt", True))
            ):
                runtime.state.append(
                    session_id=runtime.session_id,
                    turn_id=f"prior-{index}",
                    role="user",
                    content=text,
                    committed_at_ms=index,
                    workspace_context=excluded,
                )
            runtime.submit_user_message("Ahora continúa")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            result = await inspect(2)
            assert result["request_status"] == "completed"
            assert result["request_historical"] is True
            assert result["last_request"] == {
                "history_messages": 1,
                "history_characters": 7,
                "memory_characters": 0,
                "workspace_characters": 0,
                "request_characters": 14,
            }
            assert all(
                value not in dumps(result) for value in ("Dónde", "excerpt", "continúa", "fixture")
            )
            owner.retire()
            rejected = await dispatch(
                runtime,
                "control.capability.execute",
                "retired-context",
                {"capability": capability, "sequence": 3, "arguments": {}},
                owner,
            )
            assert rejected.type == EventType.CONTROL_REJECTED
        finally:
            await runtime.close()

    asyncio.run(run())


def test_default_runtime_and_owner_wire_cannot_enable_console_preview(tmp_path):
    async def run():
        runtime = SamRuntime(FakeProvider(), RuntimeConfig(workspace_root=tmp_path))
        try:
            owner = OwnerConnection(runtime.bridge.owner, "console-owner")
            result = await dispatch(
                runtime, "control.capability.execute", "default-disabled", request(1), owner
            )
            assert result.type == EventType.CONTROL_REJECTED
            assert runtime._ready_event().payload["console_git_status_preview"] is False
        finally:
            await runtime.close()

    asyncio.run(run())


def test_console_owner_search_metadata_and_retrieval_share_dispatch_authority(tmp_path):
    async def run():
        (tmp_path / "note.txt").write_bytes(b"one\nneedle\nthree\n")
        runtime = SamRuntime(FakeProvider(), RuntimeConfig(workspace_root=tmp_path))
        events = await runtime.events.subscribe()
        try:
            owner = OwnerConnection(runtime.bridge.owner, "console-owner")
            assert "files.stat" not in {schema.name for schema in runtime.tools.provider_schemas()}

            async def action(sequence, capability, arguments):
                request_id = f"workspace-{sequence}"
                payload = {
                    "capability": capability,
                    "sequence": sequence,
                    "arguments": {"root": "workspace", **arguments},
                }
                rejected = await dispatch(
                    runtime, "control.capability.execute", f"unauthorized-{request_id}", payload
                )
                assert rejected.type == EventType.CONTROL_REJECTED
                admitted = await dispatch(
                    runtime, "control.capability.execute", request_id, payload, owner
                )
                assert admitted.type == EventType.CONTROL_ACKNOWLEDGED
                result = await wait_for_state(events, request_id, "completed")
                assert result["content_trust"] == "untrusted_data"
                return result["result"]

            result = await action(1, "files.search", {"query": "needle", "glob": "*.txt"})
            (match,) = result["matches"]
            assert (match["path"], match["line"], match["column"], match["excerpt"]) == (
                "note.txt",
                2,
                1,
                "needle",
            )
            target = {"path": match["path"], "observation": match["observation"]}
            result = await action(2, "files.stat", target)
            assert result["kind"] == "file" and "content" not in result
            result = await action(
                3,
                "files.read",
                {**target, "start_line": match["line"], "max_lines": 1},
            )
            assert result["content"] == "needle\n"
        finally:
            await events.close()
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "decision", ["approve", "reject", "cancel", "revoke", "disconnect", "replaced_workspace"]
)
def test_console_preview_requires_current_exact_owner_review(tmp_path, decision):
    async def run():
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        runtime = SamRuntime(
            FakeProvider(), RuntimeConfig(workspace_root=workspace, console_git_status_preview=True)
        )
        events = await runtime.events.subscribe()
        try:
            owner = OwnerConnection(runtime.bridge.owner, "console-owner")
            other = OwnerConnection(runtime.bridge.owner, "console-owner")
            assert runtime._ready_event().payload["console_git_status_preview"] is True
            assert CAPABILITY not in {tool.name for tool in runtime.tools.provider_schemas()}
            runtime._active_generation_id = "model-generation"
            model = await runtime.tool_executor.execute(
                ToolInvocation("model-owner-only", CAPABILITY, generation_id="model-generation"),
                CancellationToken(),
            )
            assert model.status == ToolStatus.DENIED
            runtime._active_generation_id = None
            unauthenticated = await dispatch(
                runtime, "control.capability.execute", "no-owner", request(1)
            )
            assert unauthenticated.type == EventType.CONTROL_REJECTED
            for index, argument in enumerate(
                [
                    {"cwd": r"..\outside"},
                    {"path": r"C:\outside"},
                    {"root": "different-root"},
                    {"executable": "powershell"},
                    {"args": ["status", "&&", "whoami"]},
                ]
            ):
                injected = await dispatch(
                    runtime,
                    "control.capability.execute",
                    f"bad-{index}",
                    request(1, **argument),
                    owner,
                )
                assert injected.type == EventType.CONTROL_REJECTED
            accepted = await dispatch(
                runtime, "control.capability.execute", "preview", request(1), owner
            )
            assert accepted.type == EventType.CONTROL_ACKNOWLEDGED
            pending = await wait_for_state(events, "preview", "awaiting_review")
            assert pending["approval"]["mode"] == "simulation"
            assert pending["approval"]["cwd"] == str(workspace.resolve())
            assert pending["approval"]["argv"][-3:] == [
                "status",
                "--porcelain=v1",
                "--untracked-files=no",
            ]
            assert runtime.approvals.pending == ("preview",)
            action = runtime.owner_actions.active["preview"]
            approval = {
                "request_id": "preview",
                "review_id": pending["approval"]["id"],
                "approved": True,
            }
            forged_tool_approval = await dispatch(
                runtime,
                "control.tool.approve",
                "wrong-approval-route",
                {},
                owner,
                session_id=action.invocation.session_id,
                generation_id=action.invocation.generation_id,
                tool_call_id="preview",
            )
            assert forged_tool_approval.type == EventType.CONTROL_REJECTED
            for command_id, payload, connection in [
                ("wrong-owner", approval, other),
                ("no-review-owner", approval, None),
                ("wrong-id", {**approval, "review_id": "0" * 32}, owner),
                ("loose-bool", {**approval, "approved": 1}, owner),
            ]:
                denied = await dispatch(
                    runtime, "control.capability.review", command_id, payload, connection
                )
                assert denied.type == EventType.CONTROL_REJECTED
            assert not action.task.done()

            if decision == "cancel":
                await dispatch(
                    runtime, "control.capability.cancel", "cancel", {"request_id": "preview"}, owner
                )
                await wait_for_state(events, "preview", "cancelled")
            elif decision == "revoke":
                await dispatch(runtime, "control.capabilities.revoke_all", "revoke", {}, owner)
                await wait_for_state(events, "preview", "denied")
            elif decision == "disconnect":
                await runtime.owner_actions.detach(owner)
                assert action.task.done()
                assert "preview" not in runtime.owner_actions.active
            elif decision == "replaced_workspace":
                workspace.rename(tmp_path / "retired")
                workspace.mkdir()
                reviewed = await dispatch(
                    runtime, "control.capability.review", "workspace-changed", approval, owner
                )
                assert reviewed.type == EventType.CONTROL_REJECTED
                await wait_for_state(events, "preview", "denied")
            else:
                reviewed = await dispatch(
                    runtime,
                    "control.capability.review",
                    "review",
                    {**approval, "approved": decision == "approve"},
                    owner,
                )
                assert reviewed.type == EventType.CONTROL_ACKNOWLEDGED
                if decision == "approve":
                    terminal = await wait_for_state(events, "preview", "completed")
                    assert terminal["content_trust"] == "untrusted_data"
                    assert terminal["result"]["mode"] == "simulation"
                    assert terminal["result"]["process_started"] is False
                    assert terminal["result"]["workspace_inspected"] is False
                else:
                    terminal = await wait_for_state(events, "preview", "denied")
                    assert "result" not in terminal
            retry = await dispatch(
                runtime, "control.capability.review", "review-replay", approval, owner
            )
            assert retry.type == EventType.CONTROL_REJECTED
            assert not runtime.approvals.pending
        finally:
            await events.close()
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("outcome", ["model_failed", "cancelled"])
def test_context_diagnostic_tracks_admission_preparation_and_terminal(tmp_path, outcome):
    async def run():
        started = asyncio.Event()
        release = asyncio.Event()

        class Provider(FakeProvider):
            async def stream_chat(self, messages, tools, *, model, cancellation):
                started.set()
                await release.wait()
                if outcome == "model_failed":
                    raise ProviderResponseError("Synthetic private provider failure")
                async for event in super().stream_chat(
                    messages, tools, model=model, cancellation=cancellation
                ):
                    yield event

        runtime = SamRuntime(Provider(), RuntimeConfig(tmp_path, model="fixture"))
        try:
            runtime.submit_user_message("Show context admission")
            admitted = runtime._context_summary()
            assert admitted["request_status"] == "admitted"
            assert admitted["last_request"] is None
            await asyncio.wait_for(started.wait(), 2)
            prepared = runtime._context_summary()
            assert prepared["request_status"] == "prepared"
            assert prepared["response_active"] is True
            assert prepared["last_request"]["request_characters"] == 22
            if outcome == "cancelled":
                assert runtime._active_token is not None
                runtime._active_token.cancel("fixture_cancelled")
            release.set()
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            terminal = runtime._context_summary()
            assert terminal["request_status"] == outcome
            assert terminal["request_historical"] is True
            assert terminal["response_active"] is False
            assert "Synthetic private provider failure" not in repr(terminal)
        finally:
            release.set()
            await runtime.close()

    asyncio.run(run())
