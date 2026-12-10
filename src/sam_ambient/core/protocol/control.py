"""Authoritative handling for versioned UI control commands."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum

from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol.local_control import (
    LocalControlIntent,
    LocalControlKind,
    LocalControlOutcome,
    LocalControlResult,
)
from sam_ambient.core.protocol.models import (
    PRIVATE_CONTROL_COMMANDS,
    PRIVATE_CONVERSATION_COMMANDS,
    ControlCommand,
    ControlCommandType,
    EventType,
    ProtocolEvent,
)


class CancellationTarget(StrEnum):
    MODEL_GENERATION = "model_generation"
    TTS_QUEUE = "tts_queue"
    PLAYBACK = "playback"


SetEnabled = Callable[[bool], Awaitable[None]]
CancelActive = Callable[[frozenset[CancellationTarget], str], Awaitable[None]]
SubmitUserMessage = Callable[[str, ControlCommand], Awaitable[None]]
ResolveToolApproval = Callable[[ControlCommand, bool], Awaitable[bool]]
RevokeCapabilities = Callable[[str], Awaitable[Mapping[str, object]]]
RefreshProviders = Callable[[str | None, str | None, bool, str], Awaitable[Mapping[str, object]]]
SetVisualSettings = Callable[[Mapping[str, object]], Awaitable[Mapping[str, object]]]
SetAudioSettings = Callable[[Mapping[str, object]], Awaitable[Mapping[str, object]]]
SetLifecycleSettings = Callable[[Mapping[str, object]], Awaitable[Mapping[str, object]]]
ExecuteLocalControl = Callable[[LocalControlIntent, str | None], Awaitable[LocalControlResult]]


@dataclass(frozen=True, slots=True)
class CoreControlBindings:
    set_microphone_enabled: SetEnabled
    set_tts_output_enabled: SetEnabled
    cancel_active: CancelActive
    submit_user_message: SubmitUserMessage | None = None
    submit_attached_message: (
        Callable[[str, ControlCommand, OwnerConnection], Awaitable[None]] | None
    ) = None
    resolve_tool_approval: ResolveToolApproval | None = None
    revoke_capabilities: RevokeCapabilities | None = None
    refresh_providers: RefreshProviders | None = None
    request_restart: Callable[[ControlCommand], Awaitable[None]] | None = None
    request_shutdown: Callable[[ControlCommand], Awaitable[None]] | None = None
    set_visual_settings: SetVisualSettings | None = None
    set_audio_settings: SetAudioSettings | None = None
    set_recognition_language: Callable[[str], Awaitable[Mapping[str, object]]] | None = None
    set_lifecycle_settings: SetLifecycleSettings | None = None
    execute_local_control: ExecuteLocalControl | None = None
    execute_capability: Callable[[ControlCommand, OwnerConnection], Awaitable[None]] | None = None
    cancel_capability: Callable[[ControlCommand, OwnerConnection], Awaitable[bool]] | None = None
    review_capability: Callable[[ControlCommand, OwnerConnection], Awaitable[bool]] | None = None
    set_voice_input_mode: Callable[[str, str | None], Awaitable[Mapping[str, object]]] | None = None
    set_interruption_policy: (
        Callable[[ControlCommand, OwnerConnection], Awaitable[Mapping[str, object]]] | None
    ) = None
    push_to_talk: (
        Callable[[ControlCommand, OwnerConnection], Awaitable[Mapping[str, object]]] | None
    ) = None
    conversation_control: (
        Callable[[ControlCommand, OwnerConnection], Awaitable[Mapping[str, object]]] | None
    ) = None
    connection_profiles: (
        Callable[[ControlCommand, OwnerConnection], Awaitable[Mapping[str, object]]] | None
    ) = None


class ControlDispatcher:
    """Validate, deduplicate, and apply UI requests inside the core boundary."""

    def __init__(
        self,
        bindings: CoreControlBindings,
        *,
        max_history: int = 256,
        clock_ms: Callable[[], int] | None = None,
        observer: Callable[[ControlCommand, str], None] | None = None,
    ) -> None:
        if max_history < 1:
            raise ValueError("max_history must be positive")
        self._bindings = bindings
        self._max_history = max_history
        self._clock_ms = clock_ms or (lambda: time.monotonic_ns() // 1_000_000)
        self._observer = observer
        self._history: OrderedDict[str, ProtocolEvent] = OrderedDict()
        self._lock = asyncio.Lock()
        self.microphone_enabled = True
        self.tts_output_enabled = True

    async def dispatch(
        self, command: ControlCommand, *, owner_connection: OwnerConnection | None = None
    ) -> ProtocolEvent:
        self._observe(command, "queued")
        try:
            event = await self._dispatch(command, owner_connection=owner_connection)
        except BaseException:
            self._observe(command, "cancelled")
            raise
        self._observe(
            command, "acknowledged" if event.type == EventType.CONTROL_ACKNOWLEDGED else "rejected"
        )
        return event

    def _observe(self, command: ControlCommand, phase: str) -> None:
        if self._observer is not None:
            try:
                self._observer(command, phase)
            except Exception:
                pass  # Optional instrumentation cannot change command authority/terminality.

    async def _dispatch(
        self, command: ControlCommand, *, owner_connection: OwnerConnection | None = None
    ) -> ProtocolEvent:
        async with self._lock:
            if owner_connection is not None and not owner_connection.active:
                return self._event(
                    EventType.CONTROL_REJECTED,
                    command,
                    {"error": "Owner connection retired", "status": "rejected"},
                )
            key = (
                f"{owner_connection.connection_id}:{command.command_id}"
                if owner_connection
                else command.command_id
            )
            prior = self._history.get(key)
            if prior is not None:
                return prior
            self._observe(command, "dispatch")
            try:
                event = await self._apply(command, owner_connection)
            except Exception as error:
                event = self._event(
                    EventType.CONTROL_REJECTED,
                    command,
                    {"error": str(error)[:500], "status": "rejected"},
                )
            self._history[key] = event
            # Private text replies use a small window within the existing dedup ledger.
            # History browsing must not retain 256 full transcript pages in memory.
            if command.type in PRIVATE_CONTROL_COMMANDS:
                reads = [
                    k
                    for k, v in self._history.items()
                    if v.payload.get("command_type") in PRIVATE_CONTROL_COMMANDS
                ]
                for old_key in reads[:-8]:
                    del self._history[old_key]
            while len(self._history) > self._max_history:
                self._history.popitem(last=False)
            return event

    async def _apply(
        self, command: ControlCommand, owner_connection: OwnerConnection | None = None
    ) -> ProtocolEvent:
        command_type = ControlCommandType(command.type)
        payload: dict[str, object] = {"status": "applied"}
        if command_type is ControlCommandType.INTERRUPTION_POLICY_SET:
            if owner_connection is None or not owner_connection.active:
                raise ValueError("authenticated owner connection required")
            if set(command.payload) != {"policy"} or command.payload["policy"] not in (
                "standard",
                "explicit_only",
            ):
                raise ValueError("unsupported interruption policy")
            if self._bindings.set_interruption_policy is None:
                raise ValueError("interruption policy unavailable")
            payload.update(await self._bindings.set_interruption_policy(command, owner_connection))
        elif command_type in {
            ControlCommandType.CAPABILITY_EXECUTE,
            ControlCommandType.CAPABILITY_CANCEL,
            ControlCommandType.CAPABILITY_REVIEW,
        }:
            if owner_connection is None or not owner_connection.active:
                raise ValueError("authenticated owner connection required")
            if command_type is ControlCommandType.CAPABILITY_EXECUTE:
                if set(command.payload) != {"capability", "arguments", "sequence"}:
                    raise ValueError("capability request requires exact typed fields")
                if self._bindings.execute_capability is None:
                    raise ValueError("capability surface unavailable")
                await self._bindings.execute_capability(command, owner_connection)
                payload["request_id"] = command.command_id
            elif command_type is ControlCommandType.CAPABILITY_CANCEL:
                if set(command.payload) != {"request_id"}:
                    raise ValueError("capability cancellation requires request_id")
                if self._bindings.cancel_capability is None:
                    raise ValueError("capability surface unavailable")
                payload["cancel_requested"] = await self._bindings.cancel_capability(
                    command, owner_connection
                )
            else:
                if set(command.payload) != {"request_id", "review_id", "approved"}:
                    raise ValueError("capability review requires exact typed fields")
                review = self._bindings.review_capability
                if review is None or not await review(command, owner_connection):
                    raise ValueError("capability review is not pending for this connection")
                payload["approved"] = command.payload["approved"]
        elif command_type in {
            *PRIVATE_CONVERSATION_COMMANDS,
            ControlCommandType.CONVERSATION_SELECT,
            ControlCommandType.CONVERSATION_LAUNCH_POLICY_SET,
        }:
            if owner_connection is None or not owner_connection.active:
                raise ValueError("authenticated owner connection required")
            if self._bindings.conversation_control is None:
                raise ValueError("conversation controls unavailable")
            payload.update(await self._bindings.conversation_control(command, owner_connection))
        elif command_type is ControlCommandType.CONNECTION_PROFILES:
            if owner_connection is None or not owner_connection.active:
                raise ValueError("authenticated owner connection required")
            if self._bindings.connection_profiles is None:
                raise ValueError("connection profiles unavailable")
            payload.update(await self._bindings.connection_profiles(command, owner_connection))
        elif command_type in {
            ControlCommandType.VOICE_INPUT_MODE_SET,
            ControlCommandType.PUSH_TO_TALK,
        }:
            if owner_connection is None or not owner_connection.active:
                raise ValueError("authenticated owner connection required")
            if command_type is ControlCommandType.VOICE_INPUT_MODE_SET:
                if set(command.payload) != {"mode"} or command.payload["mode"] not in (
                    "ordinary",
                    "push_to_talk",
                ):
                    raise ValueError("voice input mode requires ordinary or push_to_talk")
                if self._bindings.set_voice_input_mode is None:
                    raise ValueError("voice input mode unavailable")
                payload.update(
                    await self._bindings.set_voice_input_mode(
                        command.payload["mode"], command.session_id
                    )
                )
            else:
                if self._bindings.push_to_talk is None:
                    raise ValueError("push-to-talk unavailable")
                payload.update(await self._bindings.push_to_talk(command, owner_connection))
        elif command_type is ControlCommandType.MICROPHONE_SET:
            enabled = self._required_bool(command, "enabled")
            await self._bindings.set_microphone_enabled(enabled)
            self.microphone_enabled = enabled
            payload["microphone_enabled"] = enabled
        elif command_type is ControlCommandType.TTS_OUTPUT_SET:
            enabled = self._required_bool(command, "enabled")
            await self._bindings.set_tts_output_enabled(enabled)
            self.tts_output_enabled = enabled
            payload["tts_output_enabled"] = enabled
        elif command_type is ControlCommandType.STOP_SPEAKING:
            if self._bindings.execute_local_control is not None:
                result = await self._bindings.execute_local_control(
                    LocalControlIntent(LocalControlKind.STOP_SPEAKING), command.command_id
                )
                return self._local_result(command, result)
            targets = frozenset({CancellationTarget.TTS_QUEUE, CancellationTarget.PLAYBACK})
            await self._bindings.cancel_active(targets, "ui_stop_speaking")
            payload["requested_targets"] = sorted(target.value for target in targets)
        elif command_type is ControlCommandType.EMERGENCY_STOP:
            targets = frozenset(CancellationTarget)
            await self._bindings.cancel_active(targets, "ui_emergency_stop")
            payload["requested_targets"] = sorted(target.value for target in targets)
        elif command_type is ControlCommandType.USER_MESSAGE_SUBMIT:
            text = command.payload.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError("user message requires non-blank payload.text")
            if len(text) > 4_000:
                raise ValueError("user message exceeds 4000 characters")
            attachment_fields = {
                "workspace_result_id",
                "workspace_result_ids",
            } & command.payload.keys()
            if attachment_fields:
                if (
                    len(attachment_fields) != 1
                    or set(command.payload) != {"text", *attachment_fields}
                    or owner_connection is None
                    or not owner_connection.active
                    or self._bindings.submit_attached_message is None
                ):
                    raise ValueError(
                        "Workspace attachment requires the current authenticated owner"
                    )
                await self._bindings.submit_attached_message(
                    text.strip(), command, owner_connection
                )
            else:
                if self._bindings.submit_user_message is None:
                    raise RuntimeError("user message submission is unavailable")
                await self._bindings.submit_user_message(text.strip(), command)
        elif command_type in {ControlCommandType.TOOL_APPROVE, ControlCommandType.TOOL_DENY}:
            if not command.tool_call_id:
                raise ValueError("tool approval requires tool_call_id")
            if self._bindings.resolve_tool_approval is None:
                raise RuntimeError("tool approval is unavailable")
            approved = command_type is ControlCommandType.TOOL_APPROVE
            if not await self._bindings.resolve_tool_approval(command, approved):
                raise ValueError("tool approval is not pending")
            payload["approved"] = approved
        elif command_type is ControlCommandType.CAPABILITIES_REVOKE_ALL:
            if command.payload:
                raise ValueError("global capability revocation does not accept model data")
            if self._bindings.revoke_capabilities is None:
                raise RuntimeError("global capability revocation is unavailable")
            payload.update(await self._bindings.revoke_capabilities("ui_global_capability_revoke"))
        elif command_type is ControlCommandType.MODEL_UNLOAD:
            if set(command.payload) != {"provider", "model"}:
                raise ValueError("Unload requires the exact active provider and model")
            provider, model = command.payload["provider"], command.payload["model"]
            if not all(isinstance(value, str) and value.strip() for value in (provider, model)):
                raise ValueError("Unload requires non-blank route IDs")
            if self._bindings.execute_local_control is None:
                raise ValueError("Model unload is unavailable")
            result = await self._bindings.execute_local_control(
                LocalControlIntent(LocalControlKind.UNLOAD_INFERENCE, provider, model),
                command.command_id,
            )
            return self._local_result(command, result)
        elif command_type in {ControlCommandType.PROVIDERS_RESCAN, ControlCommandType.MODEL_SELECT}:
            if self._bindings.refresh_providers is None and (
                command_type is ControlCommandType.PROVIDERS_RESCAN
                or self._bindings.execute_local_control is None
            ):
                raise RuntimeError("Provider discovery is unavailable")
            provider = command.payload.get("provider")
            model = command.payload.get("model")
            remember = command.payload.get("remember", False)
            if provider is not None and (not isinstance(provider, str) or not provider.strip()):
                raise ValueError("provider must be a non-blank string")
            if model is not None and (not isinstance(model, str) or not model.strip()):
                raise ValueError("model must be a non-blank string")
            if not isinstance(remember, bool):
                raise ValueError("remember must be boolean")
            if command_type is ControlCommandType.PROVIDERS_RESCAN and command.payload:
                raise ValueError("Rescan does not accept arguments")
            if command_type is ControlCommandType.MODEL_SELECT and (
                provider is None or model is None
            ):
                raise ValueError("Model selection requires provider and model")
            if (
                command_type is ControlCommandType.MODEL_SELECT
                and self._bindings.execute_local_control is not None
            ):
                result = await self._bindings.execute_local_control(
                    LocalControlIntent(
                        LocalControlKind.SWITCH_INFERENCE, provider, model, remember
                    ),
                    command.command_id,
                )
                return self._local_result(command, result)
            assert self._bindings.refresh_providers is not None
            payload.update(
                await self._bindings.refresh_providers(
                    provider, model, remember, command.command_id
                )
            )
        elif command_type is ControlCommandType.APPLICATION_RESTART:
            if command.payload:
                raise ValueError("Restart Sam does not accept arguments")
            if self._bindings.request_restart is None:
                raise RuntimeError("Application restart is unavailable")
            await self._bindings.request_restart(command)
            payload["application_restarting"] = True
        elif command_type is ControlCommandType.VISUAL_SETTINGS_SET:
            if self._bindings.set_visual_settings is None:
                raise RuntimeError("Visual settings are unavailable")
            payload.update(await self._bindings.set_visual_settings(command.payload))
        elif command_type is ControlCommandType.AUDIO_SETTINGS_SET:
            if self._bindings.set_audio_settings is None:
                raise RuntimeError("Audio settings are unavailable")
            payload.update(await self._bindings.set_audio_settings(command.payload))
        elif command_type is ControlCommandType.RECOGNITION_LANGUAGE_SET:
            if set(command.payload) != {"language"} or command.payload["language"] not in (
                "auto",
                "en",
                "es",
            ):
                raise ValueError("Recognition mode must be Automatic, English or Spanish")
            if self._bindings.set_recognition_language is None:
                raise RuntimeError("Recognition mode is unavailable")
            payload.update(
                await self._bindings.set_recognition_language(command.payload["language"])
            )
        elif command_type is ControlCommandType.LIFECYCLE_SETTINGS_SET:
            if self._bindings.set_lifecycle_settings is None:
                raise RuntimeError("Lifecycle settings are unavailable")
            payload.update(await self._bindings.set_lifecycle_settings(command.payload))
        elif command_type is ControlCommandType.APPLICATION_QUIT:
            if command.payload:
                raise ValueError("Quit Sam does not accept arguments")
            if self._bindings.request_shutdown is None:
                raise RuntimeError("Application shutdown is unavailable")
            await self._bindings.request_shutdown(command)
            payload["application_stopping"] = True
        return self._event(EventType.CONTROL_ACKNOWLEDGED, command, payload)

    def _local_result(self, command: ControlCommand, result: LocalControlResult) -> ProtocolEvent:
        return self._event(
            EventType.CONTROL_ACKNOWLEDGED
            if result.outcome in {LocalControlOutcome.SUCCESS, LocalControlOutcome.STARTED}
            else EventType.CONTROL_REJECTED,
            command,
            {
                "status": result.outcome.value,
                "outcome": result.outcome.value,
                "reason": result.reason,
                "provider": result.provider_id,
                "model": result.model_id,
                **(
                    {"provider_refresh_started": True}
                    if result.outcome is LocalControlOutcome.STARTED
                    else {}
                ),
                **(
                    {"error": result.reason}
                    if result.outcome
                    not in {LocalControlOutcome.SUCCESS, LocalControlOutcome.STARTED}
                    else {}
                ),
            },
        )

    def _event(
        self,
        event_type: EventType,
        command: ControlCommand,
        payload: dict[str, object],
    ) -> ProtocolEvent:
        return ProtocolEvent(
            type=event_type,
            monotonic_ms=self._clock_ms(),
            session_id=command.session_id,
            turn_id=command.turn_id,
            generation_id=command.generation_id,
            cancellation_id=command.cancellation_id,
            tool_call_id=command.tool_call_id,
            payload={
                "command_id": command.command_id,
                "command_type": command.type,
                **payload,
            },
        )

    @staticmethod
    def _required_bool(command: ControlCommand, name: str) -> bool:
        value = command.payload.get(name)
        if not isinstance(value, bool):
            raise ValueError(f"{command.type} requires boolean payload.{name}")
        return value
