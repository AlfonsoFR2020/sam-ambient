import asyncio

import pytest

from sam_ambient.adapters.ollama.embeddings import OllamaEmbeddingAdapter
from sam_ambient.core.memory.hybrid import SemanticUnavailable
from sam_ambient.core.turns import CancellationToken
from tests.unit.test_ollama_provider import FakeTransport


def test_ollama_embedding_adapter_pins_identity_before_submitting_text():
    class Transport(FakeTransport):
        digest = "a" * 64
        remote = ""

        async def request_json(self, method, url, *, body=None, **kwargs):
            self.calls.append((method, url, body))
            if url.endswith("/api/tags"):
                return {
                    "models": [
                        {"name": "embed:latest", "digest": self.digest, "remote_host": self.remote}
                    ]
                }
            return {"model": "embed:latest", "embeddings": [[0.1, 0.2]]}

    async def run():
        transport = Transport()
        adapter = OllamaEmbeddingAdapter(
            "http://127.0.0.1:11434", "embed:latest", "a" * 64, 2, transport=transport
        )
        with pytest.raises(ValueError):
            OllamaEmbeddingAdapter(
                "http://localhost:11434", "embed:latest", "a" * 64, 2, transport=transport
            )
        token = CancellationToken()
        assert await adapter.embed_many(("synthetic fixture",), cancellation=token) == [[0.1, 0.2]]
        assert transport.calls[-1] == (
            "POST",
            "http://127.0.0.1:11434/api/embed",
            {"model": "embed:latest", "input": ["synthetic fixture"], "truncate": False},
        )

        def retired():
            raise SemanticUnavailable("authority retired before private input")

        with pytest.raises(SemanticUnavailable, match="authority retired"):
            await adapter.embed_many(
                ("must not leave authority check",), cancellation=token, authorize=retired
            )
        assert transport.calls[-1][0] == "GET"
        for digest, remote in (("a" * 64, "proxy.example"), ("b" * 64, "")):
            transport.digest, transport.remote = digest, remote
            with pytest.raises(SemanticUnavailable, match="identity changed"):
                await adapter.embed_many(("must not leave preflight",), cancellation=token)
            assert transport.calls[-1][0] == "GET"
        await adapter.aclose()

    asyncio.run(run())
