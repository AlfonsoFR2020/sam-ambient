import asyncio
import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from sam_ambient import cli
from sam_ambient.adapters.ollama import embeddings
from sam_ambient.configuration import load_settings
from sam_ambient.core.memory import MemoryStore
from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, EventType
from sam_ambient.core.storage import backup
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.unit.test_cli import FakeProvider
from tests.unit.test_s32_hybrid_memory import claim


def test_backup_requires_owner_and_uses_only_the_pinned_host_destination(tmp_path):
    async def run():
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        destination = tmp_path / "private-destination"
        destination.mkdir()
        database = tmp_path / "memory.db"
        runtime = SamRuntime(
            FakeProvider(),
            RuntimeConfig(workspace, memory_db=database, memory_backup_dir=destination),
        )
        owner = OwnerConnection(runtime.bridge.owner, "backup-owner")
        assert runtime.memory is not None
        record = claim(runtime.memory, "Synthetic private backup entry")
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
            action = runtime.owner_actions.active.get(request_id)
            if action is not None:
                await asyncio.wait_for(action.task, 3)
            return reply, terminals.get(request_id)

        runtime.owner_actions.terminal = terminal
        capability = "memory.backup"
        verify_capability = "memory.verify_backup"
        try:
            assert capability not in {schema.name for schema in runtime.tools.provider_schemas()}
            assert verify_capability not in {
                schema.name for schema in runtime.tools.provider_schemas()
            }
            _, listing = await dispatch("memory.list", "list", {})
            assert listing.result.data["backup_status"] == "ready"
            auth, _ = await dispatch(capability, "invalid-owner", {"scope": "memory"}, None)
            assert auth.type == EventType.CONTROL_REJECTED
            blocked, _ = await dispatch(
                capability, "user-path", {"scope": "memory", "destination": str(workspace)}
            )
            assert blocked.type == EventType.CONTROL_REJECTED
            assert not list(destination.iterdir())

            _, execution = await dispatch(capability, "export", {"scope": "memory"})
            assert execution.status == "completed"
            safe = dict(execution.result.data)
            filename = safe["filename"]
            assert safe["scope"] == "memory" and safe["plaintext"] is True
            assert set(safe) == {"scope", "plaintext", "filename", "byte_count", "sha256"}
            assert filename.startswith("sam-memory-") and filename.endswith(".sqlite3")
            assert str(destination) not in json.dumps(safe)
            assert record.content not in json.dumps(safe)
            output = destination / filename
            receipt = backup.verify_private_backup(
                output, kind=backup.BackupKind.MEMORY, expected_sha256=safe["sha256"]
            )
            assert receipt.byte_count == safe["byte_count"]
            arguments = {"filename": filename}
            guest, _ = await dispatch(verify_capability, "verify-guest", arguments, None)
            assert guest.type == EventType.CONTROL_REJECTED
            path, _ = await dispatch(verify_capability, "verify-path", {"filename": str(output)})
            assert path.type == EventType.CONTROL_REJECTED
            _, unknown = await dispatch(
                verify_capability,
                "verify-unknown",
                {"filename": "sam-memory-" + "0" * 32 + ".sqlite3"},
            )
            assert unknown.status == "failed"
            _, listing = await dispatch("memory.list", "list-receipt", {})
            assert listing.result.data["latest_backup"] == safe
            before = output.read_bytes()
            _, confirmed = await dispatch(verify_capability, "verify-current", arguments)
            assert confirmed.status == "completed"
            assert dict(confirmed.result.data) == {
                **safe,
                "schema_version": receipt.schema_version,
            }
            assert output.read_bytes() == before
            output.write_bytes(before + b"changed")
            _, changed = await dispatch(verify_capability, "verify-changed", arguments)
            assert changed.status == "failed"
            output.write_bytes(before)
            restored = MemoryStore(output)
            assert restored.get(restored.owner_id, record.id).content == record.content

            moved = tmp_path / "former-destination"
            destination.rename(moved)
            destination.mkdir()
            _, replaced = await dispatch(verify_capability, "verify-replaced", arguments)
            assert replaced.status == "failed"
            _, execution = await dispatch(capability, "replaced", {"scope": "memory"})
            assert execution.status == "failed"
            assert not list(destination.iterdir())
            assert len(list(moved.iterdir())) == 1
        finally:
            await runtime.close()

    asyncio.run(run())


def test_backup_checks_authority_before_atomic_publication(tmp_path, monkeypatch):
    async def run():
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        destination = tmp_path / "private-destination"
        destination.mkdir()
        runtime = SamRuntime(
            FakeProvider(),
            RuntimeConfig(
                workspace, memory_db=tmp_path / "memory.db", memory_backup_dir=destination
            ),
        )
        owner = OwnerConnection(runtime.bridge.owner, "backup-owner")
        staged, release = asyncio.Event(), Event()
        loop = asyncio.get_running_loop()
        original_verify = backup._verify

        def verify(path, kind, deadline):
            receipt = original_verify(path, kind, deadline)
            loop.call_soon_threadsafe(staged.set)
            assert release.wait(3)
            return receipt

        monkeypatch.setattr(backup, "_verify", verify)
        try:
            action = runtime.owner_actions.start(
                owner, "copy", 1, "memory.backup", {"scope": "memory"}
            )
            await asyncio.wait_for(staged.wait(), 3)
            owner.retire()
            release.set()
            await asyncio.wait_for(action.task, 3)
            assert not list(destination.iterdir())
        finally:
            release.set()
            await runtime.close()

    asyncio.run(run())


def test_backup_rejects_workspace_and_missing_destinations(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    inside = workspace / "shared"
    inside.mkdir()
    for path in (inside, tmp_path / "missing"):
        with pytest.raises(backup.PrivateBackupError, match="destination"):
            backup.MemoryBackupDestination.select(path, workspace_root=workspace)


def test_configured_embedding_is_passive_until_owner_refresh(tmp_path, monkeypatch):
    settings_path = tmp_path / "trusted.toml"
    digest = "b" * 64
    settings_path.write_text(
        '[memory.embedding]\nenabled = true\nendpoint = "http://127.0.0.1:11434"\n'
        f'model = "synthetic:latest"\ndigest = "{digest}"\ndimensions = 8\n',
        encoding="utf-8",
    )
    settings = load_settings(project_root=tmp_path, explicit_path=settings_path, environment={})
    provider = FakeProvider()
    monkeypatch.setattr(cli, "discover_provider", AsyncMock(return_value=(provider, "x", None)))
    real_adapter = cli.OllamaEmbeddingAdapter
    adapter_closures = []

    def forbidden_transport(**_):
        pytest.fail("Startup must not construct an embedding transport")

    monkeypatch.setattr(embeddings, "HttpxJsonTransport", forbidden_transport)

    def adapter(*args):
        instance = real_adapter(*args)
        close = AsyncMock(wraps=instance.aclose)
        instance.aclose = close
        adapter_closures.append(close)
        return instance

    async def serve(args, *_, memory_retrieval, **__):
        if args.no_memory:
            assert memory_retrieval is None
        else:
            identity = memory_retrieval.local_identity()
            assert identity.model == "synthetic:latest" and identity.version == digest
            store = MemoryStore(tmp_path / "semantic-memory.db")
            claim(store, "Disposable semantic configuration fixture")
            assert memory_retrieval.snapshot_status(store, ("personal",)) == "unbuilt"
        return cli.LifecycleIntent.QUIT, {"model_on_exit": "keep", "provider_on_exit": "keep"}

    monkeypatch.setattr(cli, "OllamaEmbeddingAdapter", adapter)
    monkeypatch.setattr(cli, "_serve_runtime", serve)
    for disabled in (True, False):
        args = SimpleNamespace(
            root=str(tmp_path),
            state_db=str(tmp_path / "state.db"),
            no_memory=disabled,
            _sam_settings=settings,
        )
        assert asyncio.run(cli.run_runtime(args)) == 0
    assert len(adapter_closures) == 1
    adapter_closures[0].assert_awaited_once()
