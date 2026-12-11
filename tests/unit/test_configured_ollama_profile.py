import asyncio
from hashlib import sha256

import pytest

from sam_ambient import cli
from sam_ambient.adapters.ollama import OllamaProvider
from sam_ambient.core.providers import Message, MessageRole, ProviderUnavailable
from sam_ambient.core.providers.connection_profiles import (
    ConnectionProfile,
    OllamaGeneration,
    profile_ollama_origin,
)
from sam_ambient.core.storage import SQLiteSessionStore
from sam_ambient.core.turns import CancellationToken
from tests.unit.test_ollama_provider import FakeTransport


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:11434",
        "http://127.1:80",
        "http://127.0.0.1:80@elsewhere.test",
        "http://127.0.0.1:65536",
        "http://[::1]:80/api",
        "http://127.0.0.1:80/?x",
        "http://2130706433:80",
        "http://127.0.0.1:80\n",
    ],
)
def test_profile_origin_rejects_ambiguous_destinations(origin):
    with pytest.raises(ValueError, match="numeric loopback"):
        profile_ollama_origin(origin)


def test_pinned_local_inventory_options_and_storage(tmp_path, monkeypatch):
    endpoint = profile_ollama_origin("http://[::1]:11434/")
    key = sha256(endpoint.encode()).hexdigest()
    generation = OllamaGeneration(0, 128)
    store = SQLiteSessionStore(tmp_path / "state.db")
    store.save_connection_profile("Legacy", "lm-studio", "exact", "f" * 64)
    store.save_connection_profile(
        "Tuned", "ollama", "local:latest", key, endpoint=endpoint, generation=generation
    )
    legacy, saved = SQLiteSessionStore(store.path).connection_profiles()
    assert legacy.endpoint is None and not legacy.generation.request_options()
    assert saved.generation == generation and saved.endpoint == endpoint
    with pytest.raises(ValueError):
        OllamaGeneration(float("nan"), True)

    class Inventory(FakeTransport):
        def __init__(self):
            super().__init__()
            self.row = {"name": "local:latest", "digest": "a" * 64}

        async def request_json(self, method, url, **kwargs):
            assert method == "GET" and url == f"{endpoint}/api/tags"
            return {"models": [self.row]}

    async def run():
        transport = Inventory()
        monkeypatch.setattr(
            cli, "OllamaProvider", lambda **kw: OllamaProvider(transport=transport, **kw)
        )
        result = await cli._check_connection_profile(saved, None)
        assert result.provider is not None and saved.matches(result.provider, saved.model)
        transport.stream = ['{"message":{"content":"Done"},"done":true}']
        token = CancellationToken()
        await result.provider.validate_model(saved.model, token)
        events = [
            event
            async for event in result.provider.stream_chat(
                [Message(MessageRole.USER, "Question")], [], model=saved.model, cancellation=token
            )
        ]
        assert events[-1].kind == "completed"
        assert transport.calls[-1][2]["options"] == {"temperature": 0, "num_predict": 128}
        transport.row = {**transport.row, "digest": "b" * 64}
        with pytest.raises(ProviderUnavailable, match="identity changed"):
            await result.provider.validate_model(saved.model, token)
        transport.row = {**transport.row, "remote_host": "remote.example"}
        assert (await cli._check_connection_profile(saved, None)).provider is None
        store.configure_local_profile(
            ConnectionProfile(
                saved.id,
                saved.name,
                saved.provider,
                saved.model,
                key,
                endpoint,
                OllamaGeneration(1, 256),
            )
        )
        assert result.provider.generation == generation

    asyncio.run(run())
