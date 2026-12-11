import asyncio
from hashlib import sha256
from threading import Event

from sam_ambient import cli
from sam_ambient.adapters.local_discovery import Discovery, LocalService
from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, EventType
from sam_ambient.core.providers.connection_profiles import ConnectionProfile, ProfileGeneration
from sam_ambient.runtime import ProviderRefresh, RuntimeConfig, SamRuntime
from tests.integration.test_voice_stream_lifecycle import HandoffProvider


class ProfileProvider(HandoffProvider):
    id = "ollama"
    base_url = "http://127.0.0.1:11434"


def test_local_configuration_is_owner_saved_and_a_stale_check_cannot_replace_the_route(tmp_path):
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        current = ProfileProvider()
        candidate = ProfileProvider()
        candidate.id = "lm-studio"
        candidate.base_url = "http://127.0.0.1:1234/v1"
        candidate.generation = ProfileGeneration(0.25, 128)

        async def checker(profile):
            assert profile.matches(candidate, "exact")
            entered.set()
            await release.wait()
            return ProviderRefresh(candidate, "exact", "fixture verified alias and instance", ())

        runtime = SamRuntime(
            current,
            RuntimeConfig(tmp_path, model="original", state_db=tmp_path / "state.db"),
            profile_checker=checker,
        )
        owner = OwnerConnection(runtime.bridge.owner, "owner")

        async def send(call_id, operation, connection=owner, **fields):
            return await runtime.controls.dispatch(
                ControlCommand(
                    "control.connection_profiles",
                    call_id,
                    1,
                    {"operation": operation, **fields},
                    session_id=runtime.session_id,
                ),
                owner_connection=connection,
            )

        fields = dict(
            provider="lm-studio",
            endpoint=candidate.base_url,
            model="exact",
            temperature=0.25,
            response_tokens=128,
        )
        try:
            rejected = await send("reject", "create_local", connection=None, name="Local", **fields)
            assert rejected.type == EventType.CONTROL_REJECTED
            saved = await send("create", "create_local", name="Local", **fields)
            assert saved.type == EventType.CONTROL_ACKNOWLEDGED
            assert not entered.is_set() and runtime.provider is current
            profile_id = saved.payload["connection_profiles"]["profiles"][0]["id"]
            assert "127.0.0.1:1234" not in runtime._ready_event().to_json()
            queued = await send("activate", "activate", id=profile_id)
            assert queued.type == EventType.CONTROL_ACKNOWLEDGED
            await asyncio.wait_for(entered.wait(), 1)
            updated = await send(
                "edit", "edit_local", id=profile_id, **(fields | {"temperature": 0.5})
            )
            assert updated.type == EventType.CONTROL_ACKNOWLEDGED
            release.set()
            assert (await runtime._provider_refresh_task).outcome.value == "unavailable"
            assert runtime.provider is current
            assert candidate.generation.temperature == 0.25
        finally:
            release.set()
            await runtime.close()

    asyncio.run(scenario())


def test_delete_in_progress_blocks_activation_from_reading_old_profile(tmp_path, monkeypatch):
    async def scenario():
        deleting = asyncio.Event()
        release = Event()
        checked = asyncio.Event()
        loop = asyncio.get_running_loop()
        provider = ProfileProvider()

        async def check_profile(_profile):
            checked.set()
            return ProviderRefresh(provider, "model-a", "fixture", ())

        runtime = SamRuntime(
            provider,
            RuntimeConfig(tmp_path, model="model-a", state_db=tmp_path / "state.db"),
            profile_checker=check_profile,
        )
        store = runtime.state
        assert store is not None
        store.save_connection_profile(
            "Fixture", "ollama", "model-a", sha256(provider.base_url.encode()).hexdigest()
        )
        profile = store.connection_profiles()[0]
        delete = store.delete_connection_profile

        def blocked_delete(profile_id):
            loop.call_soon_threadsafe(deleting.set)
            assert release.wait(2)
            delete(profile_id)

        monkeypatch.setattr(store, "delete_connection_profile", blocked_delete)
        owner = OwnerConnection(runtime.bridge.owner, "owner")

        async def dispatch(operation):
            return await runtime.controls.dispatch(
                ControlCommand(
                    "control.connection_profiles",
                    operation,
                    1,
                    {"operation": operation, "id": profile.id},
                    session_id=runtime.session_id,
                ),
                owner_connection=owner,
            )

        try:
            removal = asyncio.create_task(dispatch("delete"))
            await asyncio.wait_for(deleting.wait(), 1)
            activation = asyncio.create_task(dispatch("activate"))
            done, _ = await asyncio.wait({activation}, timeout=0.1)
            release.set()
            assert (await removal).type == EventType.CONTROL_ACKNOWLEDGED
            assert (await activation).type == EventType.CONTROL_REJECTED
            assert not done and not checked.is_set()
        finally:
            release.set()
            await runtime.close()

    asyncio.run(scenario())


def test_private_profile_persists_and_requires_exact_confirmed_endpoint(tmp_path):
    async def scenario():
        model = "model-a"
        config = RuntimeConfig(tmp_path, port=0, model=model, state_db=tmp_path / "state.db")
        discovered = ProfileProvider()
        entered, release = asyncio.Event(), asyncio.Event()
        delay_check = False
        probe_count = 0

        async def check_profile(profile):
            nonlocal probe_count
            probe_count += 1
            assert (profile.provider, profile.model) == ("ollama", model)
            if delay_check:
                entered.set()
                await release.wait()
            return ProviderRefresh(discovered, model, "Fixture route", ())

        async def dispatch(runtime, owner, request_id, operation, **payload):
            return await runtime.controls.dispatch(
                ControlCommand(
                    "control.connection_profiles",
                    request_id,
                    1,
                    {"operation": operation, **payload},
                    session_id=runtime.session_id,
                ),
                owner_connection=owner,
            )

        runtime = SamRuntime(ProfileProvider(), config, profile_checker=check_profile)
        try:
            denied = await dispatch(runtime, None, "untrusted", "save", name="Private model")
            assert denied.type == EventType.CONTROL_REJECTED
            owner = OwnerConnection(runtime.bridge.owner, "owner")
            current = await dispatch(runtime, owner, "effective-route", "read")
            assert current.payload["connection_profiles"]["effective_local"] == {
                "provider": "ollama",
                "model": model,
                "origin": "http://127.0.0.1:11434",
            }
            saved = await dispatch(runtime, owner, "save", "save", name="Private model")
            assert saved.type == EventType.CONTROL_ACKNOWLEDGED
            saved_view = saved.payload["connection_profiles"]
            assert len(saved_view["profiles"]) == 1
            profile_id = saved_view["profiles"][0]["id"]
            assert "Private model" not in runtime._ready_event().to_json()
            assert "127.0.0.1" not in saved.to_json()
        finally:
            await runtime.close()

        active = ProfileProvider(gate_first=True)
        runtime = SamRuntime(active, config, profile_checker=check_profile)
        owner = OwnerConnection(runtime.bridge.owner, "new-owner")
        try:
            read = await dispatch(runtime, owner, "read", "read")
            view = read.payload["connection_profiles"]
            assert view["profiles"] == [
                {"id": profile_id, "name": "Private model", "provider": "ollama", "model": model}
            ]
            assert view["active_id"] is None
            assert probe_count == 0

            runtime.submit_user_message("Please wait")
            await asyncio.wait_for(active.first_started.wait(), 2)
            blocked = await dispatch(runtime, owner, "busy", "activate", id=profile_id)
            assert blocked.type == EventType.CONTROL_REJECTED
            active.release_first.set()
            await asyncio.wait_for(runtime._active_done.wait(), 2)

            discovered.base_url = "http://127.0.0.1:11435"
            started = await dispatch(runtime, owner, "mismatch", "activate", id=profile_id)
            assert started.type == EventType.CONTROL_ACKNOWLEDGED
            assert (await runtime._provider_refresh_task).outcome.value == "unavailable"
            assert runtime.provider is active
            assert runtime._committed_inference_target().profile_id is None

            discovered = ProfileProvider()
            delay_check = True
            started = await dispatch(runtime, owner, "overlap", "activate", id=profile_id)
            assert started.type == EventType.CONTROL_ACKNOWLEDGED
            await asyncio.wait_for(entered.wait(), 1)
            denied = await dispatch(runtime, owner, "pending-delete", "delete", id=profile_id)
            assert denied.type == EventType.CONTROL_REJECTED
            runtime.submit_user_message("Admitted during inventory")
            release.set()
            assert (await runtime._provider_refresh_task).outcome.value == "blocked"
            assert runtime.provider is active
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            entered.clear()
            release.clear()
            delay_check = False

            discovered = ProfileProvider()
            started = await dispatch(runtime, owner, "exact", "activate", id=profile_id)
            assert started.type == EventType.CONTROL_ACKNOWLEDGED
            assert (await runtime._provider_refresh_task).outcome.value == "success"
            assert runtime._committed_inference_target().profile_id == profile_id
            renamed = await dispatch(
                runtime, owner, "rename", "rename", id=profile_id, name="New name"
            )
            assert renamed.payload["connection_profiles"]["profiles"][0]["id"] == profile_id
            current = runtime.provider
            discovered = ProfileProvider()
            delay_check = True
            started = await dispatch(runtime, owner, "late", "activate", id=profile_id)
            assert started.type == EventType.CONTROL_ACKNOWLEDGED
            await asyncio.wait_for(entered.wait(), 1)
            owner.retire()
            release.set()
            assert (await runtime._provider_refresh_task).outcome.value == "failed"
            assert runtime.provider is current
            new_owner = OwnerConnection(runtime.bridge.owner, "after-retirement")
            deleted = await dispatch(runtime, new_owner, "delete", "delete", id=profile_id)
            assert deleted.payload["connection_profiles"]["profiles"] == []
            assert runtime._committed_inference_target().profile_id is None
            assert runtime.provider is current
        finally:
            release.set()
            await runtime.close()

    asyncio.run(scenario())


def test_cli_profile_check_probes_only_matching_saved_endpoint(monkeypatch):
    async def scenario():
        other = LocalService("lm-studio", "http://127.0.0.1:1234/v1")
        exact = LocalService("lm-studio", "http://127.0.0.1:1235/v1")
        catalog = Discovery([other, exact], None, None, "Fixture inventory")
        probed = []

        async def probe(service):
            probed.append(service.endpoint)
            service.running = True
            service.models = ["model-a"]

        monkeypatch.setattr(cli, "probe_service", probe)
        profile = ConnectionProfile(
            "fixture",
            "Trusted model",
            "lm-studio",
            "model-a",
            sha256(b"http://127.0.0.1:1235/v1").hexdigest(),
        )
        unavailable = await cli._check_connection_profile(
            profile, Discovery([other], None, None, "")
        )
        assert unavailable.provider is None
        assert probed == []
        confirmed = await cli._check_connection_profile(profile, catalog)
        assert confirmed.provider is not None
        try:
            assert confirmed.model == "model-a"
            assert probed == ["http://127.0.0.1:1235/v1"]
            assert exact.models == []
        finally:
            await confirmed.provider.aclose()

    asyncio.run(scenario())
