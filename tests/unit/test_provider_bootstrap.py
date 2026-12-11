import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from sam_ambient.adapters import local_discovery as discovery
from sam_ambient.core.protocol import ControlCommand, ControlCommandType
from sam_ambient.core.providers import DataBoundary
from sam_ambient.core.storage.sqlite import SQLiteSessionStore
from sam_ambient.core.turns import CancellationToken
from sam_ambient.runtime import (
    ProviderRefresh,
    RuntimeConfig,
    SamRuntime,
    _screen_playback_transcript,
)
from tests.unit.test_conversation_context import ConversationProvider


def test_passive_lm_discovery_does_not_wake_a_stopped_application(monkeypatch):
    monkeypatch.setattr(discovery, "find_lms", lambda: "fixture-lms")
    status = AsyncMock(return_value={"status": "not-running"})
    inventory = AsyncMock()
    bootstrap = AsyncMock()
    monkeypatch.setattr(discovery, "lms_status", status)
    monkeypatch.setattr(discovery, "lms_models", inventory)
    monkeypatch.setattr(discovery, "bootstrap_service", bootstrap)
    monkeypatch.setattr(discovery, "probe_service", AsyncMock())
    result = asyncio.run(
        discovery.discover_local(provider="lm-studio", model="gemma", bootstrap=True)
    )
    lm = next(item for item in result.services if item.id == "lm-studio")
    assert lm.cli_state == "daemon_stopped"
    assert "stopped" in lm.detail and result.selected is None and result.pending_model == "gemma"
    status.assert_awaited_once_with("fixture-lms", "daemon")
    inventory.assert_not_awaited()
    bootstrap.assert_not_awaited()


def test_configured_lm_endpoint_uses_native_v1_instances_without_cli(monkeypatch):
    requested = []
    host = "http://127.0.0.1:18456"

    class Transport:
        def __init__(self, **kwargs):
            pass

        async def request_json(self, method, url, **kwargs):
            requested.append(url)
            if url.endswith("/api/tags"):
                return {"models": []}
            assert url.startswith(host)
            if url.endswith("/api/v1/models"):
                return {
                    "models": [
                        {
                            "type": "llm",
                            "key": "gemma",
                            "loaded_instances": [{"id": "gemma-local"}],
                        },
                        {"type": "llm", "key": "cold", "loaded_instances": []},
                    ]
                }
            assert url == host + "/v1/models"
            return {"data": [{"id": "gemma"}, {"id": "cold"}]}

        async def aclose(self):
            pass

    cli = AsyncMock()
    bootstrap = AsyncMock()
    monkeypatch.setattr(discovery, "lms_status", cli)
    monkeypatch.setattr(discovery, "bootstrap_service", bootstrap)
    monkeypatch.setattr(discovery, "HttpxJsonTransport", Transport)
    aliases = ("gemma-local", "cold")
    selected, unavailable = [
        asyncio.run(
            discovery.discover_local(
                provider="lm-studio", base_url=host + "/v1", model=model, bootstrap=True
            )
        )
        for model in aliases
    ]
    assert selected.model == aliases[0]
    assert selected.selected.inventory_source == "native_v1"
    assert selected.selected.installed_models == ["cold", "gemma"]
    assert selected.selected.models == [aliases[0]]
    assert unavailable.selected is None and unavailable.pending_model == "cold"
    assert "installed but not loaded" in unavailable.reason
    assert not any("/api/v0/" in path for path in requested)
    cli.assert_not_awaited()
    bootstrap.assert_not_awaited()


def test_stopped_lms_starts_and_loads_existing_preferred_model(monkeypatch):
    commands = []
    service = discovery.LocalService("lm-studio", discovery.LM_STUDIO_URL, "lms.exe")

    async def command(argv, **_options):
        commands.append(argv)

    async def probe(item):
        item.running = True
        item.available_models = ["alpha", "previous"]
        item.models = ["previous"] if len(commands) == 2 else []

    monkeypatch.setattr(discovery, "_local_command", command)
    monkeypatch.setattr(discovery, "probe_service", probe)

    async def scenario():
        owned = []
        await discovery.bootstrap_service(service, "previous", owned)
        assert commands[0] == (
            "lms.exe",
            "server",
            "start",
            "--port",
            "1234",
            "--bind",
            "127.0.0.1",
        )
        assert commands[1][:3] == ("lms.exe", "load", "previous")
        assert "--ttl" in commands[1]
        assert service.started_by_sam and service.models == ["previous"]
        assert owned == []  # Shared LM daemon/server is not a privately owned child.
        assert "manage server shutdown in LM Studio" in service.detail

    asyncio.run(scenario())


def test_running_provider_is_not_restarted_or_evicted(monkeypatch):
    command = AsyncMock()
    monkeypatch.setattr(discovery, "_local_command", command)
    service = discovery.LocalService("lm-studio", discovery.LM_STUDIO_URL, "lms", True, ["current"])
    asyncio.run(discovery.bootstrap_service(service, "different", []))
    command.assert_not_called()
    assert service.models == ["current"] and not service.started_by_sam


def test_preference_and_stale_preference_fallback(monkeypatch):
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setattr(discovery, "find_lms", lambda: None)
    monkeypatch.setattr(discovery.shutil, "which", lambda _: None)

    async def probe(service):
        service.running = True
        service.models = ["alpha", "previous"]

    monkeypatch.setattr(discovery, "probe_service", probe)

    async def scenario():
        result = await discovery.discover_local(bootstrap=True, preferred=("lm-studio", "previous"))
        assert (result.selected.id, result.model) == ("lm-studio", "previous")
        result = await discovery.discover_local(preferred=("lm-studio", "deleted"))
        assert result.model is None
        assert "Several local conversational models" in result.reason

        async def unavailable_lm(service):
            if service.id == "ollama":
                await probe(service)

        monkeypatch.setattr(discovery, "probe_service", unavailable_lm)
        result = await discovery.discover_local(bootstrap=True, preferred=("lm-studio", "previous"))
        assert result.selected is None
        assert "Several local conversational models" in result.reason
        result = await discovery.discover_local(provider="lm-studio", preferred=("ollama", "alpha"))
        assert result.selected is None  # Explicit configuration is never silently replaced.

    asyncio.run(scenario())


def test_bootstrap_timeout_is_bounded_and_ownership_cleanup_idempotent(monkeypatch):
    deadlines = []
    real_timeout = asyncio.timeout

    def deadline(seconds):
        deadlines.append(seconds)
        return real_timeout(0)  # Virtual immediate deadline; never wait twenty seconds.

    monkeypatch.setattr(discovery.asyncio, "timeout", deadline)
    monkeypatch.setattr(discovery, "_local_command", AsyncMock(side_effect=lambda *_: None))

    async def blocked_probe(service):
        await asyncio.Event().wait()

    monkeypatch.setattr(discovery, "probe_service", blocked_probe)

    async def scenario():
        service = discovery.LocalService("lm-studio", discovery.LM_STUDIO_URL, "lms")
        await discovery.bootstrap_service(service, None, [])
        assert deadlines == [205] and "TimeoutError" in service.detail
        process = SimpleNamespace(returncode=None, terminate=lambda: None, wait=AsyncMock())
        stopped = []
        process.terminate = lambda: stopped.append(True)
        service = discovery.LocalService("ollama", "http://127.0.0.1:11434", started_by_sam=True)
        result = discovery.Discovery([service], None, None, "failed", [process])
        await result.aclose(
            intent=discovery.LifecycleIntent.QUIT,
            policy=discovery.CleanupPolicy(provider_on_exit="stop_if_sam_started"),
        )
        await result.aclose()
        assert stopped == [True]
        process.wait.assert_awaited_once()

    asyncio.run(scenario())


def test_playback_echo_screen_requires_strong_multiword_overlap():
    spoken = "The answer is forty two and here is why."
    assert _screen_playback_transcript("the answer is forty two", spoken) == (
        None,
        "playback_echo",
    )
    assert _screen_playback_transcript("please stop now", spoken) == (
        "please stop now",
        None,
    )
    assert _screen_playback_transcript("stop", spoken) == ("stop", None)


def test_lm_studio_auto_loads_only_one_unambiguous_installed_model(monkeypatch):
    commands = []

    async def command(argv, **options):
        commands.append((argv, options))

    async def probe(service):
        service.running = True
        service.models = []

    monkeypatch.setattr(discovery, "_local_command", command)
    monkeypatch.setattr(discovery, "probe_service", probe)
    multiple = discovery.LocalService(
        "lm-studio", discovery.LM_STUDIO_URL, "lms", True, [], ["alpha", "beta"]
    )
    asyncio.run(discovery.bootstrap_service(multiple, None, []))
    assert commands == []
    assert "several conversational models" in multiple.detail

    async def loaded_probe(service):
        service.running = True
        service.models = ["only"] if commands else []

    monkeypatch.setattr(discovery, "probe_service", loaded_probe)
    single = discovery.LocalService("lm-studio", discovery.LM_STUDIO_URL, "lms", True, [], ["only"])
    asyncio.run(discovery.bootstrap_service(single, None, []))
    assert commands[0][0][1:3] == ("load", "only")
    assert commands[0][1]["timeout_s"] == 180


def test_lm_studio_model_load_failure_is_bounded_and_cancellation_propagates(monkeypatch):
    service = discovery.LocalService(
        "lm-studio",
        discovery.LM_STUDIO_URL,
        "lms",
        True,
        [],
        ["google/gemma"],
    )
    monkeypatch.setattr(discovery, "probe_service", AsyncMock())
    command = AsyncMock(side_effect=TimeoutError("fixture model-load deadline"))
    monkeypatch.setattr(discovery, "_local_command", command)

    asyncio.run(discovery.bootstrap_service(service, "google/gemma", []))
    assert "startup/load failed (TimeoutError)" in service.detail
    assert command.call_args.kwargs["timeout_s"] == 180

    command.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(discovery.bootstrap_service(service, "google/gemma", []))


def test_owned_ollama_child_is_reaped_but_running_services_are_not(monkeypatch):
    from unittest.mock import Mock

    process = SimpleNamespace(returncode=None, terminate=Mock(), wait=AsyncMock())
    launch = AsyncMock(return_value=process)
    monkeypatch.setattr(discovery.asyncio, "create_subprocess_exec", launch)

    async def probe(service):
        service.running = True
        service.models = ["chat"]

    monkeypatch.setattr(discovery, "probe_service", probe)

    async def scenario():
        owned = []
        service = discovery.LocalService("ollama", "http://127.0.0.1:11434", "ollama")
        await discovery.bootstrap_service(service, None, owned)
        assert launch.call_args.args == ("ollama", "serve")
        assert len(owned) == 1
        await discovery.Discovery([service], service, "chat", "started", owned).aclose(
            intent=discovery.LifecycleIntent.QUIT,
            policy=discovery.CleanupPolicy(provider_on_exit="stop_if_sam_started"),
        )
        process.terminate.assert_called_once()
        launch.reset_mock()
        await discovery.bootstrap_service(service, None, owned)
        launch.assert_not_called()

    asyncio.run(scenario())


def test_lm_studio_quit_reports_independent_model_and_server_identity_uncertainty(monkeypatch):
    command = AsyncMock()
    probe = AsyncMock()
    monkeypatch.setattr(discovery, "_local_command", command)
    monkeypatch.setattr(discovery, "probe_service", probe)

    async def scenario():
        service = discovery.LocalService(
            "lm-studio",
            discovery.LM_STUDIO_URL,
            "lms",
            True,
            ["same-alias"],
            started_by_sam=True,
            server_running=True,
            inventory_source="native_v1",
        )
        snapshot = discovery.Discovery([service], service, "same-alias", "fixture")
        results = await snapshot.aclose(
            intent=discovery.LifecycleIntent.QUIT,
            policy=discovery.CleanupPolicy("unload_if_sam_loaded", "stop_if_sam_started"),
        )
        assert [(result.resource, result.status) for result in results] == [
            ("model", discovery.CleanupStatus.SKIPPED),
            ("provider", discovery.CleanupStatus.SKIPPED),
        ]
        assert "model load ownership" in results[0].detail
        assert "server ownership" in results[1].detail
        assert service.models == ["same-alias"] and service.running and service.server_running
        command.assert_not_awaited()
        probe.assert_not_awaited()

    asyncio.run(scenario())


def test_reused_lm_studio_exit_preferences_report_skips_without_touching_service(monkeypatch):
    command = AsyncMock()
    monkeypatch.setattr(discovery, "_local_command", command)

    async def scenario():
        service = discovery.LocalService(
            "lm-studio", discovery.LM_STUDIO_URL, "lms", True, ["already-loaded"]
        )
        item = discovery.Discovery([service], service, "already-loaded", "reused")
        assert "selected_model_loaded_by_sam" not in item.to_dict()["providers"][0]
        assert (
            await discovery.cleanup_discoveries(
                [item], intent=discovery.LifecycleIntent.QUIT, policy=discovery.CleanupPolicy()
            )
            == ()
        )
        command.assert_not_awaited()

        service = discovery.LocalService(
            "lm-studio", discovery.LM_STUDIO_URL, "lms", True, ["already-loaded"]
        )
        item = discovery.Discovery([service], service, "already-loaded", "reused")
        results = await discovery.cleanup_discoveries(
            [item],
            intent=discovery.LifecycleIntent.QUIT,
            policy=discovery.CleanupPolicy("unload_if_sam_loaded", "stop_if_sam_started"),
        )
        assert [(result.resource, result.status) for result in results] == [
            ("model", discovery.CleanupStatus.SKIPPED),
            ("provider", discovery.CleanupStatus.SKIPPED),
        ]
        assert all(
            "Sam" in result.detail or "already running" in result.detail for result in results
        )
        assert (
            await discovery.cleanup_discoveries(
                [item],
                intent=discovery.LifecycleIntent.QUIT,
                policy=discovery.CleanupPolicy("unload_if_sam_loaded", "stop_if_sam_started"),
            )
            == ()
        )
        command.assert_not_awaited()

    asyncio.run(scenario())


def test_rescan_and_restart_do_not_widen_cleanup_authority(monkeypatch):
    command = AsyncMock()
    monkeypatch.setattr(discovery, "_local_command", command)
    policy = discovery.CleanupPolicy("unload_if_sam_loaded", "stop_if_sam_started")

    async def scenario():
        first = discovery.LocalService(
            "lm-studio", discovery.LM_STUDIO_URL, "lms", True, ["sam-loaded"], started_by_sam=True
        )
        rescanned = discovery.LocalService(
            "lm-studio", discovery.LM_STUDIO_URL, "lms", True, ["sam-loaded"]
        )
        original = discovery.Discovery([first], first, "sam-loaded", "bootstrap")
        current = discovery.Discovery([rescanned], rescanned, "sam-loaded", "rescan")
        assert await original.aclose(intent=discovery.LifecycleIntent.RESTART, policy=policy) == ()
        results = await discovery.cleanup_discoveries(
            [original, current], intent=discovery.LifecycleIntent.QUIT, policy=policy
        )
        assert [(result.resource, result.status) for result in results] == [
            ("model", discovery.CleanupStatus.SKIPPED),
            ("provider", discovery.CleanupStatus.SKIPPED),
        ]
        assert rescanned.running and rescanned.models == ["sam-loaded"]
        assert (
            await discovery.cleanup_discoveries(
                [original, current], intent=discovery.LifecycleIntent.QUIT, policy=policy
            )
            == ()
        )
        command.assert_not_awaited()

    asyncio.run(scenario())


def test_runtime_rescan_hot_adopts_ready_local_provider(tmp_path):
    async def scenario():
        initial = ConversationProvider()
        selected = ConversationProvider()
        selected.id = "lm-studio"

        async def refresh(provider, model):
            assert (provider, model) == ("lm-studio", "google/gemma")
            return ProviderRefresh(
                selected,
                "google/gemma",
                "explicit owner selection",
                ({"id": "lm-studio", "running": True, "models": ["google/gemma"]},),
            )

        runtime = SamRuntime(
            initial,
            RuntimeConfig(tmp_path, port=0),
            provider_refresher=refresh,
        )
        try:
            event = await runtime.controls.dispatch(
                ControlCommand(
                    type=ControlCommandType.MODEL_SELECT,
                    command_id="select",
                    monotonic_ms=1,
                    session_id=runtime.session_id,
                    payload={
                        "provider": "lm-studio",
                        "model": "google/gemma",
                        "remember": True,
                    },
                )
            )
            assert event.payload["outcome"] == "started"
            assert event.payload["provider_refresh_started"] is True
            assert runtime._provider_refresh_task is not None
            await runtime._provider_refresh_task
            assert runtime.provider is selected
            assert runtime._model == "google/gemma"
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_successful_rescan_clears_startup_model_failure(tmp_path):
    async def scenario():
        selected = ConversationProvider()
        selected.id = "lm-studio"

        async def refresh(_provider, _model):
            return ProviderRefresh(selected, "gemma", "selected", ({"id": "lm-studio"},))

        runtime = SamRuntime(
            ConversationProvider(),
            RuntimeConfig(tmp_path, model_unavailable_reason="No model at startup"),
            provider_refresher=refresh,
        )
        try:
            await runtime._refresh_providers(None, None, False, "scan-1")
            await runtime._provider_refresh_task
            assert await runtime._select_model(CancellationToken()) == "gemma"
            assert runtime._model_unavailable_reason is None
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_empty_rescan_invalidates_previous_runtime_model(tmp_path):
    async def scenario():
        async def refresh(_provider, _model):
            return ProviderRefresh(None, None, "No local conversational models", ())

        runtime = SamRuntime(
            ConversationProvider(),
            RuntimeConfig(tmp_path, model="old-model"),
            provider_refresher=refresh,
        )
        try:
            await runtime._refresh_providers(None, None, False, "scan-2")
            await runtime._provider_refresh_task
            assert runtime._model is None
            assert runtime._provider_catalog == ()
            assert runtime._ready_event().payload["pending_model"] is None
            with pytest.raises(RuntimeError, match="No local conversational models"):
                await runtime._select_model(CancellationToken())
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_rapid_rescan_cancels_older_refresh_before_new_selection(tmp_path):
    async def scenario():
        entered = asyncio.Event()
        cancelled = asyncio.Event()
        selected = ConversationProvider()
        selected.id = "ollama"

        async def refresh(_provider, model):
            if model == "old":
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
            return ProviderRefresh(selected, "new", "latest scan", ({"id": "ollama"},))

        runtime = SamRuntime(
            ConversationProvider(), RuntimeConfig(tmp_path), provider_refresher=refresh
        )
        try:
            await runtime._refresh_providers("ollama", "old", False, "scan-A")
            await entered.wait()
            assert runtime._ready_event().payload["provider_scan_active"] is True
            assert runtime._ready_event().payload["pending_provider_request_id"] == "scan-A"
            await runtime._refresh_providers("ollama", "new", False, "scan-B")
            await runtime._provider_refresh_task
            assert cancelled.is_set()
            assert runtime._model == "new"
            assert runtime.provider is selected
            assert runtime._ready_event().payload["pending_provider_request_id"] is None
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("requested_model", [None, "google/gemma"])
def test_runtime_ready_event_keeps_pending_model_distinct(tmp_path, requested_model):
    async def scenario():
        runtime = SamRuntime(
            ConversationProvider(),
            RuntimeConfig(
                tmp_path,
                model=requested_model,
                model_unavailable_reason="Installed model is not loaded",
                startup_provider="lm-studio",
                startup_model="google/gemma",
            ),
        )
        try:
            event = runtime._ready_event()
            assert event.payload["model"] is None
            assert event.payload["provider"] is None
            assert event.payload["pending_provider"] == "lm-studio"
            assert event.payload["pending_model"] == "google/gemma"
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_runtime_rescan_never_swaps_provider_during_an_active_turn(tmp_path):
    async def scenario():
        initial = ConversationProvider()
        selected = ConversationProvider()
        selected.id = "lm-studio"
        selected.aclose = AsyncMock()
        release = asyncio.Event()

        async def refresh(_provider, _model):
            await release.wait()
            return ProviderRefresh(selected, "gemma", "ready")

        runtime = SamRuntime(initial, RuntimeConfig(tmp_path, port=0), provider_refresher=refresh)
        try:
            await runtime._refresh_providers(None, None, False)
            runtime._active_done.clear()
            release.set()
            assert runtime._provider_refresh_task is not None
            await runtime._provider_refresh_task
            assert runtime.provider is initial
            assert runtime._model_unavailable_reason is None
            selected.aclose.assert_awaited_once()
        finally:
            runtime._active_done.set()
            await runtime.close()

    asyncio.run(scenario())


def test_committed_turn_keeps_its_route_and_following_turn_uses_new_target(tmp_path):
    class RoutedProvider(ConversationProvider):
        def __init__(self, provider_id, answer, gate=None):
            super().__init__()
            self.id = provider_id
            self.answer = answer
            self.gate = gate
            self.started = asyncio.Event()
            self.models_used = []

        async def stream_chat(self, messages, tools, *, model, cancellation):
            self.models_used.append(model)
            self.started.set()
            if self.gate is not None:
                await self.gate.wait()
            from sam_ambient.core.providers import ModelEvent, ModelEventKind

            yield ModelEvent(ModelEventKind.TEXT_DELTA, self.answer)
            yield ModelEvent(ModelEventKind.COMPLETED)

    async def scenario():
        release_scan = asyncio.Event()
        release_turn = asyncio.Event()
        first = RoutedProvider("ollama", "answer A", release_turn)
        second = RoutedProvider("lm-studio", "answer B")

        async def refresh(_provider, _model):
            await release_scan.wait()
            return ProviderRefresh(second, "model-B", "owner selection")

        runtime = SamRuntime(
            first,
            RuntimeConfig(tmp_path, port=0, model="model-A"),
            provider_refresher=refresh,
        )
        try:
            # Discovery may start while idle, then finish after a turn commits.
            await runtime._refresh_providers("lm-studio", "model-B", False)
            runtime.submit_user_message("first")
            release_scan.set()
            await runtime._provider_refresh_task
            await asyncio.wait_for(first.started.wait(), 2)
            assert runtime.provider is first
            assert runtime._model == "model-A"
            assert runtime._model_unavailable_reason is None
            assert first.models_used == ["model-A"]
            release_turn.set()
            await asyncio.wait_for(runtime._active_done.wait(), 2)

            await runtime._refresh_providers("lm-studio", "model-B", False)
            await runtime._provider_refresh_task
            assert runtime.provider is second
            runtime.submit_user_message("second")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert second.models_used == ["model-B"]
        finally:
            release_turn.set()
            await runtime.close()

    asyncio.run(scenario())


def test_committed_route_snapshot_does_not_follow_mutable_runtime_selection(tmp_path):
    async def scenario():
        provider = ConversationProvider()
        runtime = SamRuntime(provider, RuntimeConfig(tmp_path, model="model-A"))
        try:
            committed = runtime._committed_inference_target()
            runtime._model = "model-B"
            assert await runtime._select_model(CancellationToken(), committed) == "model-A"
            assert await runtime._select_model(CancellationToken()) == "model-B"
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_explicit_compatible_route_preserves_alias_through_503_and_rejects_other_ids(monkeypatch):
    from sam_ambient.adapters.http import HttpStatusError

    advertised = None

    async def request(self, method, url, **kwargs):
        if url != "http://127.0.0.1:18884/v1/models":
            raise OSError("other endpoint")
        if advertised is None:
            raise HttpStatusError(503, "private provider body")
        return {"data": [{"id": advertised}]}

    monkeypatch.setattr(discovery, "find_lms", lambda: None)
    monkeypatch.setattr(discovery.HttpxJsonTransport, "request_json", request)

    def scan():
        return asyncio.run(
            discovery.discover_local(
                provider="openai-compatible",
                base_url="http://127.0.0.1:18884/v1",
                model="gemma",
                bootstrap=True,
            )
        )

    blocked = scan()
    assert blocked.selected is None and blocked.pending_model == "gemma"
    assert "HTTP 503" in blocked.reason and "private provider body" not in blocked.reason
    advertised = "other"
    mismatch = scan()
    assert mismatch.selected is None and mismatch.pending_model == "gemma"
    assert "requested alias" in mismatch.reason
    advertised = "gemma"
    available = scan()
    assert available.model == "gemma" and available.owned_processes == []


def test_embedding_models_and_unverified_ollama_capabilities_rejected(monkeypatch):
    async def request(self, method, url, **kwargs):
        if url.endswith("tags"):
            return {"models": [{"name": name} for name in ("chat", "vectors", "broken", "embed-x")]}
        model = kwargs["body"]["model"]
        if model == "broken":
            raise OSError("unavailable")
        return {"capabilities": ["completion" if model == "chat" else "embedding"]}

    monkeypatch.setattr(discovery.HttpxJsonTransport, "request_json", request)
    service = discovery.LocalService("ollama", "http://127.0.0.1:11434")
    asyncio.run(discovery.probe_service(service))
    assert service.running and service.models == ["chat"]
    assert (
        discovery._ids([{"id": "vectors", "type": "embeddings"}, {"id": "--download"}], "id") == []
    )


def test_optional_preference_survives_reload_and_corruption_is_ignored(tmp_path):
    path = tmp_path / "state.db"
    store = SQLiteSessionStore(path)
    assert store.last_local_model() is None
    store.remember_local_model("lm-studio", "previous")
    assert SQLiteSessionStore(path).last_local_model() == ("lm-studio", "previous")
    store.remember_local_model("cloud", "other")
    assert store.last_local_model() == ("lm-studio", "previous")
    with store._connect() as connection:
        connection.execute("UPDATE runtime_metadata SET value=?", (json.dumps([{}, "bad"]),))
    assert store.last_local_model() is None


@pytest.mark.parametrize("boundary", [DataBoundary.LOCAL, DataBoundary.CLOUD])
def test_only_successful_local_response_remembers_model(tmp_path, boundary):
    async def scenario():
        provider = ConversationProvider()
        provider.id = "lm-studio"
        provider.data_boundary = boundary
        runtime = SamRuntime(provider, RuntimeConfig(tmp_path, state_db=tmp_path / "state.db"))
        try:
            runtime.submit_user_message("Hello")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            expected = ("lm-studio", "discovered-model") if boundary is DataBoundary.LOCAL else None
            assert runtime.state.last_local_model() == expected
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_unavailable_chat_cannot_bypass_discovery_filter(tmp_path):
    async def scenario():
        runtime = SamRuntime(
            ConversationProvider(),
            RuntimeConfig(tmp_path, model_unavailable_reason="Only embeddings found"),
        )
        try:
            with pytest.raises(RuntimeError, match="Only embeddings"):
                await runtime._select_model(CancellationToken())
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_cli_reads_last_good_and_reaps_owned_children_after_failure(tmp_path, monkeypatch):
    from sam_ambient import cli

    store = SQLiteSessionStore(tmp_path / ".sam/state.db")
    store.remember_local_model("lm-studio", "previous")
    result = discovery.Discovery([], None, None, "no service")
    result.aclose = AsyncMock()
    discover = AsyncMock(return_value=result)
    monkeypatch.setattr(cli, "discover_local", discover)
    provider = ConversationProvider()
    provider.aclose = AsyncMock()

    async def scenario():
        args = cli.build_parser().parse_args(["runtime", "--root", str(tmp_path)])
        # An empty result isn't used by real discovery; test just its preference seam.
        result.services = [discovery.LocalService("ollama", "http://127.0.0.1:11434")]
        monkeypatch.setattr(cli, "provider_for", lambda _: provider)
        monkeypatch.setattr(cli, "_serve_runtime", AsyncMock(side_effect=RuntimeError("fixture")))
        with pytest.raises(RuntimeError, match="fixture"):
            await cli.run_runtime(args)
        assert discover.call_args.kwargs["preferred"] == ("lm-studio", "previous")
        assert discover.call_args.kwargs["bootstrap"] is False
        result.aclose.assert_awaited_once()
        provider.aclose.assert_awaited_once()
        args = cli.build_parser().parse_args(["doctor", "--root", str(tmp_path)])
        await cli.discover_provider(args)
        assert discover.call_args.kwargs["bootstrap"] is False
        assert discover.call_args.kwargs["preferred"] == ("lm-studio", "previous")

    asyncio.run(scenario())


def test_failed_response_does_not_overwrite_last_good(tmp_path):
    class FailedProvider(ConversationProvider):
        id = "lm-studio"

        async def stream_chat(self, *args, **kwargs):
            raise RuntimeError("fixture inference failure")
            yield  # Keep the provider's async iterator contract.

    async def scenario():
        runtime = SamRuntime(
            FailedProvider(), RuntimeConfig(tmp_path, state_db=tmp_path / "state.db")
        )
        runtime.state.remember_local_model("ollama", "good")
        try:
            runtime.submit_user_message("Hello")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert runtime.state.last_local_model() == ("ollama", "good")
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_user_guides_are_linked_and_local_document_links_resolve():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    readme = (root / "README.md").read_text(encoding="utf-8")
    for name in ("GETTING_STARTED", "USER_GUIDE"):
        assert f"docs/{name}.md" in readme
        path = root / "docs" / f"{name}.md"
        for target in re.findall(r"\]\(([^)]+\.md)\)", path.read_text(encoding="utf-8")):
            assert (path.parent / target).is_file(), target
