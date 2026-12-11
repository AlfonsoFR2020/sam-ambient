"""Actual dispatcher/store contract, fake provider, no bridge/process/device launch."""

import asyncio
import json
import os
from pathlib import Path

from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, EventType
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.unit.test_cli import FakeProvider
from tests.unit.test_conversation_sessions import select


def test_safe_conversation_survives_tool_revocation_and_pending_model_selection(tmp_path):
    async def run():
        seen = []

        class Provider(FakeProvider):
            async def stream_chat(self, *args, model, **kwargs):
                seen.append(model)
                async for event in super().stream_chat(*args, model=model, **kwargs):
                    yield event

        runtime = SamRuntime(
            Provider(),
            RuntimeConfig(tmp_path, model="confirmed-old", state_db=tmp_path / "synthetic.db"),
        )
        owner = OwnerConnection(runtime.bridge.owner, "synthetic-owner")
        stages = []

        def snapshot(name):
            event = runtime._ready_event().to_dict()
            # Exact actual facts; omit unrelated diagnostics/tools/audio settings.
            allowed = {
                "state",
                "model",
                "provider",
                "capability_authority_active",
                "capability_authority_epoch",
                "conversation",
                "provider_discovery_state",
            }
            event["payload"] = {k: v for k, v in event["payload"].items() if k in allowed}
            stages.append({"name": name, "events": [event]})

        try:
            await runtime._revoke_capabilities("synthetic tool revocation")
            await runtime._publish_provider_status(
                "loading_model", provider="fake", model="selected-new", request_id="selection"
            )
            snapshot("revoked-loading")
            original = runtime.session_id
            result = await runtime.controls.dispatch(
                ControlCommand(
                    type="control.user_message.submit",
                    command_id="typed",
                    session_id=original,
                    monotonic_ms=1,
                    payload={"text": "Synthetic permitted request"},
                ),
                owner_connection=owner,
            )
            assert result.type == EventType.CONTROL_ACKNOWLEDGED
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert seen == ["confirmed-old"] and owner.active
            assert not runtime.capability_authority.snapshot.active
            assert [m.role for m in runtime.state.read_conversation(original).history] == [
                "user",
                "assistant",
            ]
            snapshot("saved-answer")
            await runtime._publish_provider_status("ready", provider="fake", model="confirmed-old")
            denied = await select(runtime, None, "new", identity="denied")
            assert denied.type == EventType.CONTROL_REJECTED
            changed = await select(runtime, owner, "new", identity="new")
            assert changed.type == EventType.CONTROL_ACKNOWLEDGED and runtime.session_id != original
            assert not runtime.capability_authority.snapshot.active and runtime.memory is None
            snapshot("explicit-new")
        finally:
            await runtime.close()
        return stages

    stages = asyncio.run(run())
    if target := os.environ.get("SAM_S4_ADMISSION_TRACE"):
        Path(target).write_text(json.dumps(stages, indent=2) + "\n", encoding="utf8")
