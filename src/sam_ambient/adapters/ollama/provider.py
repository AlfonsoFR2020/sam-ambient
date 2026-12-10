"""Native Ollama HTTP adapter with discovery, provenance, and streaming."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from sam_ambient.adapters.http import (
    HttpStatusError,
    HttpTimeoutError,
    HttpTransportError,
    HttpxJsonTransport,
    JsonHttpTransport,
)
from sam_ambient.core.providers import (
    DataBoundary,
    LLMProvider,
    Message,
    ModelEvent,
    ModelEventKind,
    ModelInfo,
    ProviderHealth,
    ProviderResponseError,
    ProviderTimeout,
    ProviderUnavailable,
    ToolSchema,
)
from sam_ambient.core.providers.connection_profiles import OllamaGeneration
from sam_ambient.core.providers.endpoints import is_loopback_host
from sam_ambient.core.providers.streams import closing_stream
from sam_ambient.core.turns import CancellationToken

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"


def find_ollama_executable() -> str | None:
    """Return the installed Ollama executable without assuming a platform path."""

    return shutil.which("ollama")


def normalize_ollama_base_url(value: str) -> str:
    normalized = value.strip()
    if "://" not in normalized:
        normalized = f"http://{normalized}"
    parsed = urlsplit(normalized)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Ollama base URL must use http(s) without credentials, query or fragment")
    _ = parsed.port
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[:-3]
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", "")).rstrip("/")


class OllamaProvider(LLMProvider):
    id = "ollama"

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
        transport: JsonHttpTransport | None = None,
        timeout_s: float = 120.0,
        discovery_timeout_s: float = 5.0,
        data_boundary: DataBoundary | None = None,
        generation: OllamaGeneration | None = None,
    ) -> None:
        if timeout_s <= 0 or discovery_timeout_s <= 0:
            raise ValueError("provider timeouts must be positive")
        self.base_url = normalize_ollama_base_url(base_url)
        endpoint_boundary = self._infer_data_boundary(self.base_url)
        if data_boundary is DataBoundary.LOCAL and endpoint_boundary is not DataBoundary.LOCAL:
            raise ValueError("local Ollama requires a loopback endpoint")
        self.data_boundary = data_boundary or endpoint_boundary
        self._transport = transport or HttpxJsonTransport(
            trust_env=False,
            verify=self.base_url.startswith("https://"),
        )
        self._timeout_s = timeout_s
        self._discovery_timeout_s = discovery_timeout_s
        self._generation = generation or OllamaGeneration()
        self._profile_model: tuple[str, str] | None = None

    @property
    def generation(self) -> OllamaGeneration:
        return self._generation

    @staticmethod
    def _local_digest(row: dict[str, Any], model: str) -> str | None:
        digest = row.get("digest")
        tag = model.rsplit(":", 1)[-1].casefold()
        if (
            tag == "cloud"
            or tag.endswith("-cloud")
            or row.get("remote_host")
            or row.get("remote_model")
            or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
        ):
            return None
        return digest

    async def pin_profile_model(self, model: str, cancellation: CancellationToken) -> None:
        tags = await self._tag_rows(cancellation)
        exact = [row for row in tags if (row.get("name") or row.get("model")) == model]
        digest = self._local_digest(exact[0], model) if len(exact) == 1 else None
        if self.data_boundary is not DataBoundary.LOCAL or digest is None or self._profile_model:
            raise ProviderUnavailable(
                "Ollama did not confirm one local model digest for this alias"
            )
        self._profile_model = model, digest

    async def health(self, cancellation: CancellationToken) -> ProviderHealth:
        try:
            body = await self._request_json(
                "GET",
                "/api/version",
                body=None,
                timeout_s=self._discovery_timeout_s,
                cancellation=cancellation,
            )
        except (ProviderUnavailable, ProviderResponseError) as error:
            return ProviderHealth(available=False, detail=str(error))
        version = body.get("version")
        return ProviderHealth(
            available=True,
            detail="Ollama service reachable",
            version=version if isinstance(version, str) else None,
        )

    async def _tag_rows(self, cancellation: CancellationToken) -> list[dict[str, Any]]:
        body = await self._request_json(
            "GET",
            "/api/tags",
            body=None,
            timeout_s=self._discovery_timeout_s,
            cancellation=cancellation,
        )
        raw_models = body.get("models", [])
        if not isinstance(raw_models, list):
            raise ProviderResponseError("Ollama /api/tags returned a non-list models field")

        return [row for row in raw_models if isinstance(row, dict)]

    async def validate_model(self, model: str, cancellation: CancellationToken) -> None:
        tags = await self._tag_rows(cancellation)
        cancellation.raise_if_cancelled()
        if self.data_boundary is DataBoundary.LOCAL and (
            model.casefold().endswith(":cloud")
            or model.casefold().endswith("-cloud")
            or any(
                (row.get("name") or row.get("model")) == model
                and (row.get("remote_host") or row.get("remote_model"))
                for row in tags
            )
        ):
            raise ProviderUnavailable("A remote Ollama alias cannot be used as a local route")
        if self._profile_model:
            exact = [row for row in tags if (row.get("name") or row.get("model")) == model]
            digest = self._local_digest(exact[0], model) if len(exact) == 1 else None
            if self._profile_model != (model, digest):
                raise ProviderUnavailable(
                    "Ollama model identity changed; activate the saved profile again"
                )
            return
        if not any((row.get("name") or row.get("model")) == model for row in tags):
            raise ProviderUnavailable(
                "Ollama does not advertise the requested alias. Check it, then Rescan."
            )

    async def list_models(self, cancellation: CancellationToken) -> list[ModelInfo]:
        models: list[ModelInfo] = []
        for row in await self._tag_rows(cancellation):
            cancellation.raise_if_cancelled()
            model_id = row.get("name") or row.get("model")
            if not isinstance(model_id, str) or not model_id:
                continue
            details: dict[str, Any] = {}
            try:
                details = await self._request_json(
                    "POST",
                    "/api/show",
                    body={"model": model_id},
                    timeout_s=self._discovery_timeout_s,
                    cancellation=cancellation,
                )
            except (ProviderUnavailable, ProviderResponseError):
                pass
            models.append(self._model_info(model_id, row, details))
        return models

    async def stream_chat(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        *,
        model: str,
        cancellation: CancellationToken,
    ) -> AsyncIterator[ModelEvent]:
        if not model.strip():
            raise ValueError("model must be non-blank")
        if not messages:
            raise ValueError("at least one message is required")
        body: dict[str, Any] = {
            "model": model,
            "messages": [message.to_wire() for message in messages],
            "stream": True,
        }
        if tools:
            body["tools"] = [tool.to_openai_wire() for tool in tools]
        if options := self.generation.request_options():
            body["options"] = options

        metadata = None
        saw_usable_output = False
        try:
            lines = self._transport.stream_lines(
                "POST",
                f"{self.base_url}/api/chat",
                body=body,
                headers={},
                timeout_s=self._timeout_s,
                cancellation=cancellation,
            )
            async with asyncio.timeout(self._timeout_s), closing_stream(lines):
                async for line in lines:
                    cancellation.raise_if_cancelled()
                    chunk = self._decode_chunk(line)
                    if chunk.get("error") is not None:
                        raise ProviderResponseError("Ollama reported a stream error")
                    if chunk.get("done") is True:
                        reason = chunk.get("done_reason")
                        if reason is not None and (
                            not isinstance(reason, str)
                            or not reason.strip()
                            or reason in {"error", "cancelled", "canceled", "load", "unload"}
                        ):
                            raise ProviderResponseError("Ollama did not finish the chat response")
                    message = chunk.get("message")
                    if isinstance(message, dict):
                        content = message.get("content")
                        if isinstance(content, str) and content:
                            saw_usable_output |= bool(content.strip())
                            yield ModelEvent(ModelEventKind.TEXT_DELTA, text=content)
                        tool_calls = message.get("tool_calls")
                        if isinstance(tool_calls, list):
                            for tool_call in tool_calls:
                                if isinstance(tool_call, dict):
                                    saw_usable_output = True
                                    yield ModelEvent(ModelEventKind.TOOL_CALL, payload=tool_call)
                    if chunk.get("done") is True:
                        metadata = {
                            key: chunk[key]
                            for key in (
                                "done_reason",
                                "prompt_eval_count",
                                "eval_count",
                                "total_duration",
                                "load_duration",
                            )
                            if key in chunk
                        }
                        break
        except TimeoutError as error:
            stage = "its generation deadline" if saw_usable_output else "first usable content"
            raise ProviderTimeout(f"Ollama stream timed out waiting for {stage}") from error
        except HttpStatusError as error:
            self._raise_http_status(error)
        except HttpTimeoutError as error:
            raise ProviderTimeout(f"Ollama stream timed out: {error}") from error
        except HttpTransportError as error:
            raise ProviderUnavailable(f"Ollama stream unavailable: {error}") from error
        cancellation.raise_if_cancelled()
        if metadata is None:
            raise ProviderResponseError("Ollama stream ended before a completion marker")
        if not saw_usable_output:
            raise ProviderResponseError(
                "Ollama stream completed without usable text or tool calls; "
                "retry the request or select a compatible chat model"
            )
        yield ModelEvent(ModelEventKind.COMPLETED, payload=metadata)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, Any] | None,
        timeout_s: float,
        cancellation: CancellationToken,
    ) -> dict[str, Any]:
        try:
            return await self._transport.request_json(
                method,
                f"{self.base_url}{path}",
                body=body,
                headers={},
                timeout_s=timeout_s,
                cancellation=cancellation,
            )
        except HttpStatusError as error:
            self._raise_http_status(error)
        except HttpTimeoutError as error:
            raise ProviderTimeout(f"Ollama request timed out: {error}") from error
        except HttpTransportError as error:
            raise ProviderUnavailable(f"Ollama unavailable: {error}") from error
        raise AssertionError("unreachable")

    async def aclose(self) -> None:
        close = getattr(self._transport, "aclose", None)
        if close is not None:
            await close()

    @staticmethod
    def _raise_http_status(error: HttpStatusError) -> None:
        if error.status >= 500 or error.status in {408, 429}:
            raise ProviderUnavailable(f"Ollama unavailable: {error}") from error
        raise ProviderResponseError(f"Ollama rejected request: {error}") from error

    @staticmethod
    def _decode_chunk(line: str) -> dict[str, Any]:
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise ProviderResponseError("Ollama stream contained invalid JSON") from error
        if not isinstance(value, dict):
            raise ProviderResponseError("Ollama stream chunk must be an object")
        return value

    def _model_info(
        self,
        model_id: str,
        tag: Mapping[str, Any],
        show: Mapping[str, Any],
    ) -> ModelInfo:
        model_info = show.get("model_info")
        context_window = self._context_window(model_info if isinstance(model_info, dict) else {})
        capabilities = show.get("capabilities", ())
        if not isinstance(capabilities, list):
            capabilities = []
        license_value = show.get("license")
        if isinstance(license_value, list):
            license_value = "\n".join(str(item) for item in license_value)
        details = tag.get("details") if isinstance(tag.get("details"), dict) else {}
        provenance = {
            key: value
            for key, value in {
                "digest": tag.get("digest"),
                "modified_at": tag.get("modified_at"),
                "size": tag.get("size"),
                "family": details.get("family"),
                "parameter_size": details.get("parameter_size"),
                "quantization_level": details.get("quantization_level"),
                "source": f"{self.base_url}/api/show",
            }.items()
            if value is not None
        }
        return ModelInfo(
            id=model_id,
            provider_id=self.id,
            display_name=model_id,
            context_window=context_window,
            capabilities=tuple(item for item in capabilities if isinstance(item, str)),
            license=license_value if isinstance(license_value, str) else None,
            provenance=provenance,
        )

    @staticmethod
    def _context_window(model_info: Mapping[str, Any]) -> int | None:
        for key, value in model_info.items():
            if key.endswith(".context_length") and isinstance(value, int) and value > 0:
                return value
        return None

    @staticmethod
    def _infer_data_boundary(base_url: str) -> DataBoundary:
        host = urlsplit(base_url).hostname or ""
        return DataBoundary.LOCAL if is_loopback_host(host) else DataBoundary.CLOUD
