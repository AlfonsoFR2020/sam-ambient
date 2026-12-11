import asyncio
import json
from hashlib import sha256

import httpx
import pytest

from sam_ambient import cli
from sam_ambient.adapters.http import HttpxJsonTransport
from sam_ambient.adapters.openai_compatible import OpenAICompatibleProvider
from sam_ambient.core.providers import DataBoundary, Message, MessageRole, ProviderError
from sam_ambient.core.providers.connection_profiles import (
    ConnectionProfile,
    ProfileGeneration,
    profile_endpoint,
)
from sam_ambient.core.storage import SQLiteSessionStore
from sam_ambient.core.turns import CancellationToken


@pytest.mark.parametrize("provider", ["lm-studio", "openai-compatible"])
def test_new_configured_compatibility_routes_use_numeric_loopback(provider):
    assert profile_endpoint(provider, "http://[::1]:1234/v1/") == "http://[::1]:1234/v1"
    assert profile_endpoint(provider, "http://127.0.0.1:1234") == "http://127.0.0.1:1234/v1"
    for invalid in (
        "http://localhost:1234/v1",
        "http://127.0.0.1:1234/v1/../v1",
        "http://127.0.0.1:1234/v1?credential=anything",
        "http://user:secret@127.0.0.1:1234/v1",
        "https://127.0.0.1:1234/v1",
        "http://[::ffff:127.0.0.1]:1234/v1",
        "http://127.0.0.1:1234/v1#fragment",
    ):
        with pytest.raises(ValueError, match="numeric loopback"):
            profile_endpoint(provider, invalid)


@pytest.mark.parametrize("provider", ["lm-studio", "openai-compatible"])
def test_configured_compatibility_activation_requires_exact_evidence_and_pins_request_options(
    tmp_path, monkeypatch, provider
):
    endpoint = profile_endpoint(provider, "http://127.0.0.1:1234")
    alias = "local-exact-model"
    generation = ProfileGeneration(0, 128) if provider == "lm-studio" else ProfileGeneration()
    store = SQLiteSessionStore(tmp_path / "state.db")
    key = sha256(endpoint.encode()).hexdigest()
    store.save_connection_profile("Legacy", "ollama", "local:latest", "a" * 64)
    store.save_connection_profile(
        "New", provider, alias, key, endpoint=endpoint, generation=generation
    )
    before, configured = SQLiteSessionStore(store.path).connection_profiles()
    assert before.endpoint is None and configured.generation == generation

    async def run():
        calls = []
        served_alias = "different-model"
        loaded = False
        manifest_key = "model/key-v1"

        def handle(request: httpx.Request) -> httpx.Response:
            assert request.url.host == "127.0.0.1"
            assert "authorization" not in request.headers
            calls.append(request)
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": served_alias}]})
            if request.url.path == "/api/v1/models":
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {
                                "type": "llm",
                                "key": manifest_key,
                                "loaded_instances": [
                                    {"id": alias, "config": {"context_length": 4096}}
                                ]
                                if loaded
                                else [],
                                "max_context_length": 16384,
                                "capabilities": {"trained_for_tool_use": True},
                            }
                        ]
                    },
                )
            assert request.url.path == "/v1/chat/completions"
            return httpx.Response(
                200, text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n'
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            monkeypatch.setattr(
                cli,
                "OpenAICompatibleProvider",
                lambda **kw: OpenAICompatibleProvider(
                    transport=HttpxJsonTransport(client=client), **kw
                ),
            )
            assert (await cli._check_connection_profile(configured, None)).provider is None
            served_alias = alias
            if provider == "lm-studio":
                assert (await cli._check_connection_profile(configured, None)).provider is None
            loaded = True
            result = await cli._check_connection_profile(configured, None)
            assert result.provider is not None and configured.matches(result.provider, alias)
            assert all(request.method == "GET" for request in calls)
            evidence = result.provider.profile_evidence
            assert evidence and evidence.model == alias
            assert evidence.loaded_context == (4096 if provider == "lm-studio" else None)
            assert evidence.max_context == (16384 if provider == "lm-studio" else None)
            token = CancellationToken()
            await result.provider.validate_model(alias, token)
            events = [
                event
                async for event in result.provider.stream_chat(
                    [Message(MessageRole.USER, "fixture request")],
                    (),
                    model=alias,
                    cancellation=token,
                )
            ]
            assert events[-1].kind == "completed"
            wire = json.loads(calls[-1].content)
            assert wire["model"] == alias
            assert "stream_options" not in wire
            if provider == "lm-studio":
                assert wire["temperature"] == 0 and wire["max_tokens"] == 128
                manifest_key = "model/replaced"
            else:
                assert "temperature" not in wire and "max_tokens" not in wire
                served_alias = "different-model"
            with pytest.raises(ProviderError):
                await result.provider.validate_model(alias, token)

    asyncio.run(run())


def test_unsupported_settings_are_rejected_before_building_a_provider(tmp_path):
    endpoint = "http://127.0.0.1:1234/v1"
    with pytest.raises(ValueError, match="unsupported"):
        ConnectionProfile(
            "profile",
            "Fixture",
            "openai-compatible",
            "exact",
            sha256(endpoint.encode()).hexdigest(),
            endpoint,
            ProfileGeneration(0, 128),
        )
    store = SQLiteSessionStore(tmp_path / "state.db")
    with pytest.raises(ValueError, match="unsupported"):
        store.save_connection_profile(
            "Fixture",
            "openai-compatible",
            "exact",
            sha256(endpoint.encode()).hexdigest(),
            endpoint=endpoint,
            generation=ProfileGeneration(response_tokens=128),
        )
    assert store.connection_profiles() == ()


def test_injected_client_cannot_follow_or_accept_an_inventory_redirect():
    async def run():
        seen = []

        def handle(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(
                302,
                json={"data": [{"id": "exact"}]},
                headers={"Location": "https://elsewhere.example/inventory"},
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle), follow_redirects=True
        ) as client:
            provider = OpenAICompatibleProvider(
                provider_id="openai-compatible",
                base_url="http://127.0.0.1:1234/v1",
                data_boundary=DataBoundary.LOCAL,
                transport=HttpxJsonTransport(client=client),
            )
            with pytest.raises(ProviderError, match="HTTP 302"):
                await provider.pin_profile_model("exact", CancellationToken())
        assert seen == ["http://127.0.0.1:1234/v1/models"]

    asyncio.run(run())
