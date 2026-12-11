import asyncio
import shutil

from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import EventType
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.unit.test_cli import FakeProvider
from tests.unit.test_console_preview import dispatch, wait_for_state


def test_latest_backup_can_be_verified_after_restart_with_original_file_only(tmp_path):
    async def run():
        workspace = tmp_path / "workspace"
        destination = tmp_path / "backups"
        workspace.mkdir()
        destination.mkdir()
        config = RuntimeConfig(
            workspace,
            memory_db=tmp_path / "knowledge.db",
            state_db=tmp_path / "runtime.db",
            memory_backup_dir=destination,
        )

        async def submit(runtime, owner, events, n, kind, arguments, state="completed"):
            request_id = f"receipt-{n}"
            reply = await dispatch(
                runtime,
                "control.capability.execute",
                request_id,
                {"capability": kind, "sequence": n, "arguments": arguments},
                owner,
            )
            assert reply.type == EventType.CONTROL_ACKNOWLEDGED
            return await wait_for_state(events, request_id, state)

        runtime = SamRuntime(FakeProvider(), config)
        try:
            owner = OwnerConnection(runtime.bridge.owner, "first")
            events = await runtime.events.subscribe()
            created = await submit(runtime, owner, events, 1, "memory.backup", {"scope": "memory"})
            receipt = created["result"]
        finally:
            await runtime.close()

        runtime = SamRuntime(FakeProvider(), config)
        try:
            owner = OwnerConnection(runtime.bridge.owner, "second")
            events = await runtime.events.subscribe()
            listing = await submit(runtime, owner, events, 1, "memory.list", {})
            assert listing["result"]["latest_backup"] == receipt
            args = {"filename": receipt["filename"]}
            verified = await submit(runtime, owner, events, 2, "memory.verify_backup", args)
            assert verified["result"]["sha256"] == receipt["sha256"]
            file = destination / receipt["filename"]
            original_bytes = file.read_bytes()
            file.write_bytes(original_bytes + b"bad copy")
            await submit(runtime, owner, events, 3, "memory.verify_backup", args, "failed")
            file.write_bytes(original_bytes)
            moved = file.with_suffix(".original")
            file.rename(moved)
            await submit(runtime, owner, events, 4, "memory.verify_backup", args, "failed")
            shutil.copyfile(moved, file)
            assert file.read_bytes() == original_bytes
            await submit(runtime, owner, events, 5, "memory.verify_backup", args, "failed")
        finally:
            await runtime.close()

        retired = tmp_path / "old-backups"
        destination.rename(retired)
        destination.mkdir()
        shutil.copyfile(retired / receipt["filename"], destination / receipt["filename"])
        runtime = SamRuntime(FakeProvider(), config)
        try:
            owner = OwnerConnection(runtime.bridge.owner, "third")
            events = await runtime.events.subscribe()
            listing = await submit(runtime, owner, events, 1, "memory.list", {})
            assert "latest_backup" not in listing["result"]
            await submit(runtime, owner, events, 2, "memory.verify_backup", args, "failed")
        finally:
            await runtime.close()

    asyncio.run(run())
