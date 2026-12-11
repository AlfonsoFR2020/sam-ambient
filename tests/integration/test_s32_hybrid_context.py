import asyncio
import json
from dataclasses import asdict
from hashlib import sha256

from sam_ambient.core.memory import MemoryStore
from sam_ambient.core.memory.hybrid import (
    EmbeddingRouteFailure,
    HybridMemoryStrategy,
    build_semantic_index,
)
from sam_ambient.core.memory.retrieval import LexicalMemoryRetriever
from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, EventType
from sam_ambient.core.providers import ModelEvent, ModelEventKind
from sam_ambient.core.turns import CancellationToken
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.unit.test_cli import FakeProvider
from tests.unit.test_s32_hybrid_memory import SyntheticAdapter, claim


def test_s40_explicit_owner_refresh_publishes_only_complete_scoped_snapshot(tmp_path):
    async def run():
        scoped = "Project history is in the north archive"
        adapter = SyntheticAdapter({scoped: [1, 0, 0]})
        strategy = HybridMemoryStrategy(adapter, None)
        config = RuntimeConfig(tmp_path, model="discovered-model", memory_db=tmp_path / "memory.db")
        runtime = SamRuntime(FakeProvider(), config, memory_retrieval=strategy)
        store = runtime.memory
        assert store is not None
        record = claim(store, scoped)
        claim(store, "Unreviewed suggestion", source="model")
        claim(store, "A different workspace", scope="workspace:another")
        owner = OwnerConnection(runtime.bridge.owner, "semantic-refresh-owner")
        terminals = {}
        sequence = 0

        async def terminal(action, execution):
            terminals[action.invocation.tool_call_id] = execution

        async def dispatch(capability, request_id, arguments, connection=owner):
            nonlocal sequence
            sequence += 1
            reply = await runtime.controls.dispatch(
                ControlCommand(
                    type="control.capability.execute",
                    command_id=request_id,
                    monotonic_ms=sequence,
                    payload={
                        "capability": capability,
                        "arguments": arguments,
                        "sequence": sequence,
                    },
                ),
                owner_connection=connection,
            )
            return reply

        async def finish(request_id):
            action = runtime.owner_actions.active.get(request_id)
            if action is not None:
                await asyncio.wait_for(action.task, 3)
            return terminals[request_id]

        runtime.owner_actions.terminal = terminal
        identity = asdict(adapter.identity)
        capability = "memory.refresh_semantic"
        entered, release = asyncio.Event(), asyncio.Event()

        async def block(_):
            entered.set()
            await release.wait()

        try:
            assert capability not in {schema.name for schema in runtime.tools.provider_schemas()}
            await dispatch("memory.list", "list", {})
            assert (await finish("list")).result.data["semantic_refresh"] == identity
            denied = await dispatch(capability, "without-owner", identity, None)
            assert denied.type == EventType.CONTROL_REJECTED
            await dispatch(capability, "wrong-model", {**identity, "model": "old-model"})
            assert (await finish("wrong-model")).status == "failed"
            assert not adapter.calls
            assert strategy.index is None

            await dispatch(capability, "explicit", identity)
            finished = await finish("explicit")
            assert finished.status == "completed" and finished.result.data == {"recall": "current"}
            assert adapter.calls == [(scoped,)]
            previous = strategy.index
            assert previous.revisions == ((record.id, record.revision),)

            async def fail_identity(_):
                error = EmbeddingRouteFailure("identity")
                error.args = ("private adapter diagnostic",)
                raise error

            adapter.before_query = fail_identity
            await dispatch(capability, "adapter-changed", identity)
            failed = await finish("adapter-changed")
            assert failed.status == "failed"
            assert "alias and digest" in failed.error
            assert "private adapter diagnostic" not in failed.error
            assert strategy.index is previous

            adapter.before_query = block
            await dispatch(capability, "cancelled", identity)
            await asyncio.wait_for(entered.wait(), 2)
            await dispatch(capability, "concurrent", identity)
            assert (await finish("concurrent")).status == "failed"
            assert runtime.owner_actions.cancel(owner, "cancelled")
            assert (await finish("cancelled")).status == "cancelled"
            assert strategy.index is previous

            entered.clear()
            await dispatch(capability, "changed", identity)
            await asyncio.wait_for(entered.wait(), 2)
            store.correct(
                store.owner_id,
                record.id,
                expected_revision=record.revision,
                content="Project history moved to the east archive",
                action_ref="fixture",
            )
            release.set()
            assert (await finish("changed")).status == "failed"
            assert strategy.index is previous
        finally:
            release.set()
            await runtime.close()

    asyncio.run(run())


def test_opt_in_hybrid_snapshot_supplies_and_attributes_only_the_current_record(tmp_path):
    class Assistant(FakeProvider):
        def __init__(self):
            self.requests = []

        async def stream_chat(self, messages, tools, *, model, cancellation):
            self.requests.append(tuple(messages))
            yield ModelEvent(ModelEventKind.TEXT_DELTA, "Answer")
            yield ModelEvent(ModelEventKind.COMPLETED)

    async def run():
        config = RuntimeConfig(
            tmp_path,
            model="discovered-model",
            memory_db=tmp_path / "memory.db",
            state_db=tmp_path / "state.db",
        )
        store = MemoryStore(config.memory_db)
        record = claim(store, "En invierno mi chaqueta es impermeable")
        query = "What should I bring along?"
        workspace = sha256(str(config.workspace_root).casefold().encode()).hexdigest()[:32]
        scopes = ("personal", "workspace:" + workspace)
        assert not LexicalMemoryRetriever(store).retrieve(query, scopes=scopes)
        adapter = SyntheticAdapter({record.content: [1, 0, 0], query: [1, 0, 0]})
        index = await build_semantic_index(
            store, adapter, scopes=scopes, cancellation=CancellationToken()
        )
        provider = Assistant()
        runtime = SamRuntime(
            provider, config, memory_retrieval=HybridMemoryStrategy(adapter, index)
        )
        try:
            runtime.submit_user_message(query)
            await asyncio.wait_for(asyncio.gather(*tuple(runtime._tasks)), 3)
            (supplied,) = [
                message for message in provider.requests[0] if message.name == "sam_memory"
            ]
            assert [row["id"] for row in json.loads(supplied.content)["entries"]] == [record.id]
            turn = runtime.state.recent()[-1].turn_id
            assert runtime._describe_memory_attribution(runtime.session_id, turn) == {
                "supplied": 1,
                "current_ids": [record.id],
            }
            store.delete(store.owner_id, record.id, expected_revision=record.revision)
            runtime.submit_user_message(query)
            await asyncio.wait_for(asyncio.gather(*tuple(runtime._tasks)), 3)
            assert not any(message.name == "sam_memory" for message in provider.requests[1])
            assert (
                runtime._describe_memory_attribution(runtime.session_id, turn)["current_ids"] == []
            )
        finally:
            await runtime.close()

    asyncio.run(run())
