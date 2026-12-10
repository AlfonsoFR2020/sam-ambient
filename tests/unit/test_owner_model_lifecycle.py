"""Exact idle model lifecycle, confirmed absence, correlation and route recovery."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from sam_ambient.adapters.local_discovery import (
    Discovery,
    LocalService,
)
from sam_ambient.core.protocol import (
    ControlCommand,
    ControlCommandType,
    LocalControlIntent,
    LocalControlKind,
    LocalControlOutcome,
)
from sam_ambient.runtime import ProviderRefresh, RuntimeConfig, SamRuntime
from tests.unit.test_local_controls import RecordingProvider


@pytest.mark.parametrize("inventory", ["native_v1", "compatible", "unknown"])
def test_restart_alias_receipt_cannot_authorize_unloading_a_replacement(
    tmp_path, monkeypatch, inventory
):
    from sam_ambient import cli
    from sam_ambient.adapters import local_discovery
    from sam_ambient.core.storage.sqlite import SQLiteSessionStore

    state_db = tmp_path / "state.db"
    instance = "legacy-instance"
    SQLiteSessionStore(state_db).remember_instance_resource_ownership(
        instance, {"lm_studio_models": ["gemma"], "lm_studio_service_started": True}
    )
    replacement = LocalService(
        "lm-studio",
        local_discovery.LM_STUDIO_URL,
        "lms",
        True,
        ["gemma"],
        inventory_source=inventory,
    )
    snapshot = Discovery([replacement], replacement, "gemma", "externally replaced the old load")
    provider = RecordingProvider("lm-studio")
    command = AsyncMock(side_effect=AssertionError("uncertain ownership reached CLI"))
    monkeypatch.setattr(
        cli, "discover_provider", AsyncMock(return_value=(provider, "gemma", snapshot))
    )
    monkeypatch.setattr(local_discovery, "_local_command", command)
    monkeypatch.setattr(local_discovery, "probe_service", AsyncMock())

    async def serve(*args, **kwargs):
        assert kwargs.get("provider_unloader") is None
        assert not replacement.started_by_sam
        return local_discovery.LifecycleIntent.QUIT, {
            "model_on_exit": "unload_if_sam_loaded",
            "provider_on_exit": "stop_if_sam_started",
        }

    monkeypatch.setattr(cli, "_serve_runtime", serve)
    args = SimpleNamespace(
        root=str(tmp_path), state_db=str(state_db), application_instance_id=instance
    )
    assert asyncio.run(cli.run_runtime(args)) == 0
    assert replacement.models == ["gemma"] and replacement.running
    command.assert_not_awaited()


def test_unload_then_reload_preserves_exact_intent_and_typed_progress(tmp_path):
    async def scenario():
        provider = RecordingProvider("lm-studio")
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def unload(p, m):
            calls.append((p.id, m))
            entered.set()
            await release.wait()
            return ProviderRefresh(
                None,
                None,
                "confirmed",
                ({"id": p.id, "running": True, "models": [], "installed_models": [m]},),
            )

        async def refresh(p, m):
            return ProviderRefresh(
                provider,
                m,
                "loaded",
                ({"id": p, "running": True, "models": [m], "installed_models": [m]},),
            )

        runtime = SamRuntime(
            provider,
            RuntimeConfig(tmp_path, model="gemma"),
            provider_unloader=unload,
            provider_unload_allowed=lambda _p, _m: True,
            provider_refresher=refresh,
        )
        try:
            command = ControlCommand(
                type=ControlCommandType.MODEL_UNLOAD,
                command_id="unload",
                monotonic_ms=1,
                payload={"provider": "lm-studio", "model": "gemma"},
            )
            first = await runtime.controls.dispatch(command)
            assert first.payload["outcome"] == "started"
            assert await runtime.controls.dispatch(command) == first
            await entered.wait()
            try:
                runtime.submit_user_message("during unload")
            except RuntimeError:
                pass
            else:
                raise AssertionError("generation must not start during unload")
            blocked = await runtime.execute_local_control(
                LocalControlIntent(LocalControlKind.UNLOAD_INFERENCE, "lm-studio", "gemma")
            )
            assert blocked.outcome is LocalControlOutcome.BLOCKED
            release.set()
            await runtime._provider_refresh_task
            assert runtime._model is None and not runtime._provider_scan_active
            assert (runtime._desired_provider, runtime._desired_model) == ("lm-studio", "gemma")
            assert calls == [("lm-studio", "gemma")]
            loaded = await runtime.execute_local_control(
                LocalControlIntent(LocalControlKind.SWITCH_INFERENCE, "lm-studio", "gemma")
            )
            assert loaded.outcome is LocalControlOutcome.SUCCESS and runtime._model == "gemma"
            runtime.submit_user_message("after reload")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert provider.models_used == ["gemma"]
        finally:
            release.set()
            await runtime.close()

    asyncio.run(scenario())


def test_unload_blocks_active_generation_and_failure_preserves_valid_route(tmp_path):
    async def scenario():
        gate = asyncio.Event()
        provider = RecordingProvider("lm-studio", gate)

        async def fail(p, m):
            raise RuntimeError("fixture")

        runtime = SamRuntime(
            provider,
            RuntimeConfig(tmp_path, model="gemma"),
            provider_unloader=fail,
            provider_unload_allowed=lambda _p, _m: True,
        )
        intent = LocalControlIntent(LocalControlKind.UNLOAD_INFERENCE, "lm-studio", "gemma")
        try:
            runtime.submit_user_message("hold")
            await provider.started.wait()
            assert (
                await runtime.execute_local_control(intent)
            ).outcome is LocalControlOutcome.BLOCKED
            gate.set()
            await runtime._active_done.wait()
            assert (
                await runtime.execute_local_control(intent)
            ).outcome is LocalControlOutcome.FAILED
            assert runtime._model == "gemma" and runtime._model_unavailable_reason is None
            assert not runtime._provider_scan_active
        finally:
            gate.set()
            await runtime.close()

    asyncio.run(scenario())


def test_unowned_unload_leaves_typed_route_available(tmp_path):
    async def scenario():
        provider = RecordingProvider("lm-studio")

        async def unexpected_unload(_provider, _alias):
            pytest.fail("unowned model reached the unloader")

        runtime = SamRuntime(
            provider,
            RuntimeConfig(tmp_path, model="gemma"),
            provider_unloader=unexpected_unload,
        )
        try:
            result = await runtime.execute_local_control(
                LocalControlIntent(LocalControlKind.UNLOAD_INFERENCE, "lm-studio", "gemma")
            )
            assert result.outcome is LocalControlOutcome.UNAVAILABLE
            runtime.submit_user_message("still available")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert provider.models_used == ["gemma"]
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_rescan_supersedes_cancelled_unload_without_adopting_its_late_result(tmp_path):
    async def scenario():
        first, second = RecordingProvider("lm-studio"), RecordingProvider("lm-studio")
        entered = asyncio.Event()

        async def late(p, m):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return ProviderRefresh(None, None, "late old absence")

        async def refresh(p, m):
            return ProviderRefresh(second, "new-model", "confirmed")

        runtime = SamRuntime(
            first,
            RuntimeConfig(tmp_path, model="old-model"),
            provider_unloader=late,
            provider_unload_allowed=lambda _p, _m: True,
            provider_refresher=refresh,
        )
        try:
            await runtime.execute_local_control(
                LocalControlIntent(LocalControlKind.UNLOAD_INFERENCE, "lm-studio", "old-model"),
                "old",
            )
            await entered.wait()
            await runtime._refresh_providers(None, None, False, "new")
            await runtime._provider_refresh_task
            assert runtime.provider is second and runtime._model == "new-model"
            assert runtime._model_unavailable_reason is None
            assert not runtime._provider_scan_active
        finally:
            await runtime.close()

    asyncio.run(scenario())
