"""Conversation contract at the real adapter boundary, without sockets or providers."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest

from sam_ambient.adapters.http import HttpxJsonTransport
from sam_ambient.adapters.ollama import OllamaProvider
from sam_ambient.adapters.openai_compatible import OpenAICompatibleProvider
from sam_ambient.core.protocol import EventType
from sam_ambient.core.providers import (
    DataBoundary,
    LLMProvider,
    Message,
    MessageRole,
    ModelEventKind,
    ProviderRegistry,
    ProviderResponseError,
    ProviderRouter,
    ProviderTimeout,
    ProviderUnavailable,
    RoutingPolicy,
)
from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.runtime import RuntimeConfig, SamRuntime

ALIAS = "fixture-exact:chat"
MESSAGES = (Message(MessageRole.USER, "¿Puedes ayudarme?"),)


class TrackedBody(httpx.AsyncByteStream):
    def __init__(self, frames: list[bytes], *, wait_after_content: bool = False) -> None:
        self.frames = frames
        self.wait_after_content = wait_after_content
        self.waiting = asyncio.Event()
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for frame in self.frames:
            yield frame
        if self.wait_after_content:
            self.waiting.set()
            await asyncio.Future()

    async def aclose(self) -> None:
        self.closed = True


@dataclass(frozen=True)
class AdapterCase:
    id: str

    @property
    def native(self) -> bool:
        return self.id == "ollama"

    @property
    def chat_path(self) -> str:
        return "/api/chat" if self.native else "/v1/chat/completions"

    def adapter(self, client: httpx.AsyncClient) -> LLMProvider:
        transport = HttpxJsonTransport(client=client)
        if self.native:
            return OllamaProvider(transport=transport)
        return OpenAICompatibleProvider(
            provider_id=self.id,
            base_url="http://127.0.0.1:1234/v1",
            data_boundary=DataBoundary.LOCAL,
            transport=transport,
        )

    def wire(self, data: dict) -> bytes:
        prefix = "" if self.native else "data: "
        return (prefix + json.dumps(data, ensure_ascii=False) + "\n\n").encode()

    def text(self, value: str) -> bytes:
        data = (
            {"message": {"content": value}, "done": False}
            if self.native
            else {"choices": [{"delta": {"content": value}}]}
        )
        return self.wire(data)

    def completed(self, *texts: str) -> TrackedBody:
        return TrackedBody([*(self.text(text) for text in texts), self.completion_frame()])

    def completion_frame(self) -> bytes:
        return self.wire({"done": True}) if self.native else b"data: [DONE]\n\n"

    def failed(self, prefix: str) -> TrackedBody:
        return TrackedBody(
            [
                self.text(prefix),
                self.wire({"error": {"message": "fixture private error"}}),
                self.completion_frame(),
            ]
        )


@pytest.fixture(params=["ollama", "lm-studio", "openai-compatible"])
def adapter(request) -> AdapterCase:
    return AdapterCase(request.param)


class Endpoint:
    def __init__(self, adapter: AdapterCase, *responses: TrackedBody | None) -> None:
        self.adapter = adapter
        self.responses = deque(responses)
        self.requests: list[tuple[str, str]] = []
        self.submitted_models: list[str] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append((request.method, path))
        if path == self.adapter.chat_path:
            self.submitted_models.append(json.loads(request.content)["model"])
            body = self.responses.popleft()
            if body is None:
                raise httpx.ReadTimeout("fixture timed out before content", request=request)
            return httpx.Response(200, stream=body)
        if path == "/api/version":
            return httpx.Response(200, json={"version": "fixture-version"})
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": ALIAS}]})
        if path == "/api/show" and json.loads(request.content) == {"model": ALIAS}:
            return httpx.Response(
                200,
                json={
                    "capabilities": ["completion"],
                    "model_info": {"fixture.context_length": 8192},
                },
            )
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": ALIAS}]})
        pytest.fail(f"Unexpected simulated provider request: {request.method} {path}")

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


def events(provider: LLMProvider, token: CancellationToken, model: str = ALIAS):
    registry = ProviderRegistry()
    registry.register(provider)
    return ProviderRouter(registry).stream_chat(
        MESSAGES,
        (),
        model=model,
        cancellation=token,
        policy=RoutingPolicy.EXPLICIT,
        explicit_provider=provider.id,
    )


def test_discovery_exact_alias_timeout_and_success(adapter: AdapterCase) -> None:
    async def run() -> None:
        good = adapter.completed("Hola, ", "Sam.")
        endpoint = Endpoint(adapter, None, good)
        async with endpoint.client() as client:
            provider = adapter.adapter(client)
            token = CancellationToken()
            assert (await provider.health(token)).available
            assert [row.id for row in await provider.list_models(token)] == [ALIAS]
            if adapter.id != "lm-studio":
                # LM Studio may also advertise documented native loaded aliases
                # through discovery. Do not replace that inventory with /v1 only.
                with pytest.raises(ProviderUnavailable, match="requested alias"):
                    _ = [item async for item in events(provider, token, ALIAS.upper())]
                assert not endpoint.submitted_models

            with pytest.raises(ProviderTimeout):
                _ = [item async for item in events(provider, token)]
            result = [item async for item in events(provider, token)]
            assert "".join(event.text for event in result) == "Hola, Sam."
            assert [event.kind for event in result].count(ModelEventKind.COMPLETED) == 1
            assert endpoint.submitted_models == [ALIAS, ALIAS]
            assert good.closed
            await provider.aclose()
            assert not client.is_closed

    asyncio.run(run())


def test_cancellation_retires_stream_and_externally_owned_client_survives(
    adapter: AdapterCase,
) -> None:
    async def run() -> None:
        body = TrackedBody([adapter.text("tentative")], wait_after_content=True)
        endpoint = Endpoint(adapter, body)
        async with endpoint.client() as client:
            provider = adapter.adapter(client)
            token = CancellationToken()
            seen: list[ModelEventKind] = []

            async def response() -> None:
                with pytest.raises(OperationCancelled):
                    async for event in events(provider, token):
                        seen.append(event.kind)

            reading = asyncio.create_task(response())
            await asyncio.wait_for(body.waiting.wait(), 2)
            token.cancel("fixture owner stopped")
            await asyncio.wait_for(reading, 2)
            assert seen == [ModelEventKind.TEXT_DELTA]
            assert body.closed
            await provider.aclose()
            assert not client.is_closed

    asyncio.run(run())


def test_partial_failure_is_not_a_committed_answer_and_same_profile_reopens_exactly(
    adapter: AdapterCase,
    tmp_path,
) -> None:
    async def run() -> None:
        failed = adapter.failed("provisional answer")
        good = adapter.completed("Hola", ", Sam.")
        endpoint = Endpoint(adapter, failed, good)
        config = RuntimeConfig(tmp_path, model=ALIAS, state_db=tmp_path / "history.sqlite3")
        commands = ("Failed English turn", "Petición de prueba")
        async with endpoint.client() as client:
            runtime = SamRuntime(adapter.adapter(client), config)
            observed = []
            runtime.events.add_observer(observed.append)
            try:
                generation_ids = []
                for command in commands:
                    generation_ids.append(runtime.submit_user_message(command))
                    await asyncio.wait_for(asyncio.gather(*tuple(runtime._tasks)), 3)

                session = runtime.session_id
                durable = runtime.state.read_conversation(session).history
                assert [(row.role, row.content) for row in durable] == [
                    ("user", commands[0]),
                    ("user", commands[1]),
                    ("assistant", "Hola, Sam."),
                ]
                completed = [event for event in observed if event.type == EventType.MODEL_COMPLETED]
                errors = [event for event in observed if event.type == EventType.COMPONENT_ERROR]
                assert len(errors) == len(completed) == 1
                failed_turn, successful_turn = errors[0], completed[0]
                assert [
                    event.generation_id for event in (failed_turn, successful_turn)
                ] == generation_ids
                assert [row.turn_id for row in durable] == [
                    failed_turn.turn_id,
                    successful_turn.turn_id,
                    successful_turn.turn_id,
                ]
                assert "fixture private error" not in repr(errors[0].payload)
                assert failed.closed and good.closed
            finally:
                await runtime.close()
            assert not client.is_closed

            reopened = SamRuntime(adapter.adapter(client), config)
            try:
                assert reopened.session_id == session
                assert reopened.state.read_conversation(session).history == durable
                assert endpoint.submitted_models == [ALIAS, ALIAS]
            finally:
                await reopened.close()
            assert not client.is_closed

    asyncio.run(run())


def test_truncated_wire_stream_does_not_emit_completion(adapter: AdapterCase) -> None:
    async def run() -> None:
        endpoint = Endpoint(adapter, TrackedBody([adapter.text("partial only")]))
        async with endpoint.client() as client:
            seen = []
            with pytest.raises(ProviderResponseError, match="completion"):
                async for event in events(adapter.adapter(client), CancellationToken()):
                    seen.append(event.kind)
            assert seen == [ModelEventKind.TEXT_DELTA]

    asyncio.run(run())


def test_ollama_single_complete_response_matches_streaming_contract() -> None:
    async def run() -> None:
        adapter = AdapterCase("ollama")
        body = TrackedBody([adapter.wire({"message": {"content": "Ready."}, "done": True})])
        endpoint = Endpoint(adapter, body)
        async with endpoint.client() as client:
            result = [item async for item in events(adapter.adapter(client), CancellationToken())]
            assert [event.kind for event in result] == [
                ModelEventKind.TEXT_DELTA,
                ModelEventKind.COMPLETED,
            ]
            assert result[0].text == "Ready."
            assert body.closed

    asyncio.run(run())
