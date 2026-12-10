"""Owner control, durable migration and restart for the material-only setting."""

import asyncio
import sqlite3
from unittest.mock import patch

from sam_ambient.core.protocol import ControlCommand, ControlCommandType
from sam_ambient.core.storage import SQLiteSessionStore
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.unit.test_local_controls import RecordingProvider


def test_owner_surface_flow_persists_and_old_state_preserves_its_rate(tmp_path):
    async def scenario():
        db = tmp_path / "state.db"
        settings = dict(RuntimeConfig(tmp_path).visual_settings)
        settings.pop("surface_flow")
        settings["motion_intensity"] = 0.2
        SQLiteSessionStore(db).remember_visual_preferences(settings)
        runtime = SamRuntime(RecordingProvider("fixture"), RuntimeConfig(tmp_path, state_db=db))
        try:
            assert runtime._visual_settings["surface_flow"] == 0.2
            settings["surface_flow"] = 0.9
            result = await runtime.controls.dispatch(
                ControlCommand(
                    type=ControlCommandType.VISUAL_SETTINGS_SET,
                    command_id="flow",
                    monotonic_ms=1,
                    payload=settings,
                )
            )
            assert result.payload["visual_settings"]["surface_flow"] == 0.9
            assert runtime._visual_settings["motion_intensity"] == 0.2
        finally:
            await runtime.close()
        reopened = SamRuntime(RecordingProvider("fixture"), RuntimeConfig(tmp_path, state_db=db))
        try:
            assert reopened._visual_settings["surface_flow"] == 0.9
        finally:
            await reopened.close()

    asyncio.run(scenario())


def test_failed_settings_write_preserves_effective_values(tmp_path):
    async def scenario():
        db = tmp_path / "state.db"
        runtime = SamRuntime(RecordingProvider("fixture"), RuntimeConfig(tmp_path, state_db=db))
        try:
            previous = runtime._ready_event().payload
            for kind, field, write, update in (
                (
                    ControlCommandType.VISUAL_SETTINGS_SET,
                    "visual_settings",
                    "remember_visual_preferences",
                    {"surface_flow": 0.1},
                ),
                (
                    ControlCommandType.AUDIO_SETTINGS_SET,
                    "audio_settings",
                    "remember_audio_preferences",
                    {"input_gain": 0.5},
                ),
            ):
                with patch.object(SQLiteSessionStore, write, side_effect=sqlite3.OperationalError):
                    result = await runtime.controls.dispatch(
                        ControlCommand(
                            type=kind,
                            command_id=field,
                            monotonic_ms=1,
                            payload={**previous[field], **update},
                        )
                    )
                assert result.type == "control.rejected"
                assert runtime._ready_event().payload[field] == previous[field]
        finally:
            await runtime.close()

    asyncio.run(scenario())
