"""Explicit native Ollama embedding adapter for owner-selected local deployments."""

from __future__ import annotations

import re
from collections.abc import Callable

from sam_ambient.adapters.http import HttpTransportError, HttpxJsonTransport, JsonHttpTransport
from sam_ambient.adapters.ollama.provider import OllamaProvider
from sam_ambient.core.memory.hybrid import (
    EmbeddingIdentity,
    EmbeddingRouteFailure,
    SemanticUnavailable,
)
from sam_ambient.core.providers import DataBoundary
from sam_ambient.core.providers.connection_profiles import profile_ollama_origin
from sam_ambient.core.turns import CancellationToken


class OllamaEmbeddingAdapter:
    data_boundary = DataBoundary.LOCAL

    def __init__(
        self,
        endpoint: str,
        model: str,
        digest: str,
        dimensions: int,
        *,
        transport: JsonHttpTransport | None = None,
    ) -> None:
        self._origin = profile_ollama_origin(endpoint)
        if (
            not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not model.isprintable()
            or any(char.isspace() for char in model)
        ):
            raise SemanticUnavailable("An exact local embedding alias and digest are required")
        self._identity = EmbeddingIdentity(f"ollama@{self._origin}", model, digest, dimensions)
        self._owned_transport = transport is None
        self._transport = transport
        self._closed = False

    @property
    def identity(self) -> EmbeddingIdentity:
        return self._identity

    async def embed_many(
        self,
        texts: tuple[str, ...],
        *,
        cancellation: CancellationToken,
        authorize: Callable[[], None] | None = None,
    ) -> list[list[float]]:
        cancellation.raise_if_cancelled()
        if self._closed:
            raise SemanticUnavailable("Local embedding adapter is closed")
        if not 1 <= len(texts) <= 128 or any(
            not text.strip() or len(text) > 4000 for text in texts
        ):
            raise SemanticUnavailable("Embedding inputs exceed the request bounds")
        if sum(len(text.encode("utf-8")) for text in texts) > 512 * 1024:
            raise SemanticUnavailable("Embedding inputs exceed the request bounds")
        try:
            transport = self._transport
            if transport is None:
                # Constructing the transport can touch certificate/keylog settings.
                # An optional configured adapter must leave startup independent of that I/O.
                transport = HttpxJsonTransport(trust_env=False)
                self._transport = transport
            tags = await transport.request_json(
                "GET", f"{self._origin}/api/tags", timeout_s=2, cancellation=cancellation
            )
            models = tags.get("models")
            exact = (
                [
                    row
                    for row in models
                    if isinstance(row, dict)
                    and (row.get("name") or row.get("model")) == self.identity.model
                ]
                if isinstance(models, list)
                else []
            )
            if (
                len(exact) != 1
                or OllamaProvider._local_digest(exact[0], self.identity.model)
                != self.identity.version
            ):
                raise EmbeddingRouteFailure("identity")
            cancellation.raise_if_cancelled()
            if authorize is not None:
                authorize()
            response = await transport.request_json(
                "POST",
                f"{self._origin}/api/embed",
                body={"model": self.identity.model, "input": list(texts), "truncate": False},
                timeout_s=8,
                cancellation=cancellation,
            )
        except (HttpTransportError, OSError):
            raise EmbeddingRouteFailure("unavailable") from None
        cancellation.raise_if_cancelled()
        vectors = response.get("embeddings")
        if (
            response.get("model") != self.identity.model
            or response.get("remote_host")
            or response.get("remote_model")
        ):
            raise EmbeddingRouteFailure("identity")
        if (
            not isinstance(vectors, list)
            or len(vectors) != len(texts)
            or any(
                not isinstance(vector, list)
                or len(vector) != self.identity.dimensions
                or any(type(value) not in (int, float) for value in vector)
                for vector in vectors
            )
        ):
            raise EmbeddingRouteFailure("vectors")
        return vectors

    async def aclose(self) -> None:
        self._closed = True
        transport, self._transport = self._transport, None
        if self._owned_transport and transport is not None:
            await transport.aclose()
