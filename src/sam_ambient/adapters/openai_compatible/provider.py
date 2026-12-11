"""Generic OpenAI-compatible model discovery and streaming adapter."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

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
from sam_ambient.core.providers.connection_profiles import (
    ProfileGeneration,
    ProfileModelEvidence,
    profile_endpoint,
)
from sam_ambient.core.providers.endpoints import is_local_provider_url
from sam_ambient.core.providers.streams import closing_stream
from sam_ambient.core.turns import CancellationToken


class OpenAICompatibleProvider(LLMProvider):
    def __init__(
        self,
        *,
        provider_id: str,
        base_url: str,
        api_key: str | None = None,
        data_boundary: DataBoundary = DataBoundary.CLOUD,
        transport: JsonHttpTransport | None = None,
        timeout_s: float = 120.0,
        first_content_timeout_s: float | None = None,
        discovery_timeout_s: float = 10.0,
        generation: ProfileGeneration | None = None,
    ) -> None:
        if not provider_id.strip():
            raise ValueError("provider_id must be non-blank")
        parsed_url = urlsplit(base_url)
        if (
            parsed_url.scheme not in {"http", "https"}
            or not parsed_url.netloc
            or parsed_url.username
            or parsed_url.password
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise ValueError("provider URL must be http(s) without credentials, query or fragment")
        _ = parsed_url.port  # Reject malformed or out-of-range ports before making requests.
        if data_boundary is DataBoundary.CLOUD and parsed_url.scheme != "https":
            raise ValueError("cloud provider URLs must use HTTPS")
        if data_boundary is DataBoundary.LOCAL and not is_local_provider_url(base_url):
            raise ValueError("local provider URLs must use a loopback endpoint")
        if (
            timeout_s <= 0
            or discovery_timeout_s <= 0
            or (first_content_timeout_s is not None and first_content_timeout_s <= 0)
        ):
            raise ValueError("provider timeouts must be positive")
        self.id = provider_id
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.data_boundary = data_boundary
        self._generation = generation or ProfileGeneration()
        if self._generation.request_options(self.id) and not (
            data_boundary is DataBoundary.LOCAL
            and self.id == "lm-studio"
            and not api_key
            and self.base_url == profile_endpoint(self.id, self.base_url)
        ):
            raise ValueError("Generation overrides require a configured local LM Studio route")
        self._profile_evidence: ProfileModelEvidence | None = None
        self._transport = transport or HttpxJsonTransport(
            trust_env=data_boundary is DataBoundary.CLOUD
        )
        self._timeout_s = timeout_s
        self._first_content_timeout_s = first_content_timeout_s or timeout_s
        self._discovery_timeout_s = discovery_timeout_s

    @property
    def generation(self) -> ProfileGeneration:
        return self._generation

    @property
    def profile_evidence(self) -> ProfileModelEvidence | None:
        return self._profile_evidence

    async def pin_profile_model(self, model: str, cancellation: CancellationToken) -> None:
        if (
            self.data_boundary is not DataBoundary.LOCAL
            or self.api_key
            or self.id not in {"lm-studio", "openai-compatible"}
            or self.base_url != profile_endpoint(self.id, self.base_url)
            or self._profile_evidence is not None
        ):
            raise ValueError("Use an unpinned, configured loopback adapter")
        self._profile_evidence = await self._observe_profile_model(model, cancellation)

    async def _observe_profile_model(
        self, model: str, cancellation: CancellationToken
    ) -> ProfileModelEvidence:
        observed = await self.list_models(cancellation)
        cancellation.raise_if_cancelled()
        if sum(entry.id == model for entry in observed) != 1:
            raise ProviderUnavailable("The local endpoint did not advertise one exact model alias")
        if self.id != "lm-studio":
            return ProfileModelEvidence(model=model)
        body = await self._inventory_response(
            self.base_url.removesuffix("/v1") + "/api/v1/models", cancellation
        )
        rows = body.get("models")
        matches = []
        if isinstance(rows, list):
            for row in rows:
                if (
                    not isinstance(row, dict)
                    or row.get("type") != "llm"
                    or not isinstance(row.get("key"), str)
                    or not row["key"].strip()
                    or not isinstance(row.get("loaded_instances"), list)
                ):
                    continue
                matches.extend(
                    (row, instance)
                    for instance in row["loaded_instances"]
                    if isinstance(instance, dict) and instance.get("id") == model
                )
        cancellation.raise_if_cancelled()
        if len(matches) != 1:
            raise ProviderUnavailable(
                "LM Studio did not confirm one loaded chat instance for this alias"
            )
        row, instance = matches[0]
        config = instance.get("config")
        capabilities = row.get("capabilities")
        trained_for_tools = (
            capabilities.get("trained_for_tool_use") if isinstance(capabilities, dict) else None
        )

        def positive_int(value: object) -> int | None:
            return (
                value
                if isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 2**31 - 1
                else None
            )

        return ProfileModelEvidence(
            model=model,
            model_key=row["key"],
            loaded_context=positive_int(config.get("context_length"))
            if isinstance(config, dict)
            else None,
            max_context=positive_int(row.get("max_context_length")),
            trained_for_tools=trained_for_tools if type(trained_for_tools) is bool else None,
        )

    async def health(self, cancellation: CancellationToken) -> ProviderHealth:
        try:
            await self._models_response(cancellation)
        except (ProviderUnavailable, ProviderResponseError) as error:
            return ProviderHealth(False, str(error))
        return ProviderHealth(True, "OpenAI-compatible service reachable")

    async def list_models(self, cancellation: CancellationToken) -> list[ModelInfo]:
        body = await self._models_response(cancellation)
        rows = body.get("data", [])
        if not isinstance(rows, list):
            raise ProviderResponseError("models response contained a non-list data field")
        result: list[ModelInfo] = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                continue
            model_id = row["id"]
            result.append(
                ModelInfo(
                    id=model_id,
                    provider_id=self.id,
                    display_name=model_id,
                    provenance={key: row[key] for key in ("owned_by", "created") if key in row},
                )
            )
        return result

    async def validate_model(self, model: str, cancellation: CancellationToken) -> None:
        if self._profile_evidence is not None:
            if (
                model != self._profile_evidence.model
                or await self._observe_profile_model(model, cancellation) != self._profile_evidence
            ):
                raise ProviderUnavailable(
                    "The active profile's observed model changed; activate it again"
                )
            return
        if self.data_boundary is not DataBoundary.LOCAL or self.id != "openai-compatible":
            await super().validate_model(model, cancellation)
            return
        observed = await self.list_models(cancellation)
        cancellation.raise_if_cancelled()
        if not any(entry.id == model for entry in observed):
            raise ProviderUnavailable(
                "The local endpoint does not advertise the requested alias. Check it, then Rescan."
            )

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
        # Usage streaming is optional and is not advertised by every configured compatible route.
        if self._profile_evidence is None:
            body["stream_options"] = {"include_usage": True}
        if tools:
            body["tools"] = [tool.to_openai_wire() for tool in tools]
        body.update(self.generation.request_options(self.id))

        saw_completion = False
        saw_tool_delta = False
        saw_usable_output = False
        pending_text = ""
        usage: Mapping[str, Any] = {}
        try:
            lines = self._transport.stream_lines(
                "POST",
                f"{self.base_url}/chat/completions",
                body=body,
                headers=self._headers(),
                timeout_s=self._timeout_s,
                cancellation=cancellation,
            )
            async with asyncio.timeout(self._timeout_s), closing_stream(lines):
                try:
                    async with asyncio.timeout(self._first_content_timeout_s) as content_deadline:
                        async for line in lines:
                            cancellation.raise_if_cancelled()
                            if line.startswith("event:") and line[6:].strip() == "error":
                                raise ProviderResponseError(f"{self.id} reported a stream error")
                            if line.startswith(":") or not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if data == "[DONE]":
                                saw_completion = True
                                break
                            chunk = self._decode_chunk(data)
                            if chunk.get("error") is not None:
                                raise ProviderResponseError(f"{self.id} reported a stream error")
                            raw_usage = chunk.get("usage")
                            if isinstance(raw_usage, dict):
                                usage = raw_usage
                            choices = chunk.get("choices", [])
                            if not isinstance(choices, list):
                                raise ProviderResponseError("stream choices field must be a list")
                            for choice in choices:
                                if not isinstance(choice, dict):
                                    continue
                                delta = choice.get("delta")
                                if isinstance(delta, dict):
                                    content = delta.get("content")
                                    if isinstance(content, str) and content:
                                        if saw_usable_output:
                                            yield ModelEvent(
                                                ModelEventKind.TEXT_DELTA, text=content
                                            )
                                        else:
                                            pending_text += content
                                            if pending_text.strip():
                                                saw_usable_output = True
                                                content_deadline.reschedule(None)
                                                yield ModelEvent(
                                                    ModelEventKind.TEXT_DELTA,
                                                    text=pending_text,
                                                )
                                                pending_text = ""
                                    tool_calls = delta.get("tool_calls")
                                    if isinstance(tool_calls, list):
                                        for tool_call in tool_calls:
                                            if isinstance(tool_call, dict):
                                                saw_tool_delta = True
                                                if not saw_usable_output:
                                                    saw_usable_output = True
                                                    content_deadline.reschedule(None)
                                                yield ModelEvent(
                                                    ModelEventKind.TOOL_CALL,
                                                    payload=tool_call,
                                                )
                                reason = choice.get("finish_reason")
                                if reason in ("length", "max_tokens"):
                                    raise ProviderResponseError(
                                        f"{self.id} reached its response token limit"
                                    )
                                if reason in (
                                    "content_filter",
                                    "error",
                                    "cancelled",
                                    "canceled",
                                ):
                                    raise ProviderResponseError(
                                        f"{self.id} did not finish the response"
                                    )
                                if reason is not None:
                                    if reason != "stop" and not (
                                        reason == "tool_calls" and saw_tool_delta
                                    ):
                                        raise ProviderResponseError(
                                            f"{self.id} returned an unsupported finish reason"
                                        )
                                    saw_completion = True
                except TimeoutError as error:
                    raise ProviderTimeout(
                        f"{self.id} stream timed out waiting for first usable content"
                    ) from error
        except TimeoutError as error:
            raise ProviderTimeout(f"{self.id} stream exceeded its generation deadline") from error
        except HttpStatusError as error:
            self._raise_http_status(error)
        except HttpTimeoutError as error:
            raise ProviderTimeout(f"{self.id} stream timed out: {error}") from error
        except HttpTransportError as error:
            raise ProviderUnavailable(f"{self.id} stream unavailable: {error}") from error

        cancellation.raise_if_cancelled()
        if not saw_completion:
            raise ProviderResponseError(f"{self.id} stream ended before completion")
        if not saw_usable_output:
            raise ProviderResponseError(
                f"{self.id} stream completed without usable text or tool calls; "
                "retry the request or select a compatible chat model"
            )
        yield ModelEvent(ModelEventKind.COMPLETED, payload=dict(usage))

    async def _models_response(self, cancellation: CancellationToken) -> dict[str, Any]:
        return await self._inventory_response(f"{self.base_url}/models", cancellation)

    async def _inventory_response(
        self, endpoint: str, cancellation: CancellationToken
    ) -> dict[str, Any]:
        try:
            return await self._transport.request_json(
                "GET",
                endpoint,
                body=None,
                headers=self._headers(),
                timeout_s=self._discovery_timeout_s,
                cancellation=cancellation,
            )
        except HttpStatusError as error:
            self._raise_http_status(error)
        except HttpTimeoutError as error:
            raise ProviderTimeout(f"{self.id} request timed out: {error}") from error
        except HttpTransportError as error:
            raise ProviderUnavailable(f"{self.id} unavailable: {error}") from error
        raise AssertionError("unreachable")

    async def aclose(self) -> None:
        close = getattr(self._transport, "aclose", None)
        if close is not None:
            await close()

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            return {}
        return {"Authorization": f"Bearer {self.api_key}"}

    def _raise_http_status(self, error: HttpStatusError) -> None:
        if error.status == 503 and self.data_boundary is DataBoundary.LOCAL:
            raise ProviderUnavailable(
                f"{self.id} answered HTTP 503. Check provider readiness, then retry or Rescan."
            ) from None
        if error.status >= 500 or error.status in {408, 429}:
            raise ProviderUnavailable(f"{self.id} unavailable: {error}") from error
        raise ProviderResponseError(f"{self.id} rejected request: {error}") from error

    @staticmethod
    def _decode_chunk(data: str) -> dict[str, Any]:
        try:
            value = json.loads(data)
        except json.JSONDecodeError as error:
            raise ProviderResponseError("stream contained invalid JSON") from error
        if not isinstance(value, dict):
            raise ProviderResponseError("stream chunk must be an object")
        return value
