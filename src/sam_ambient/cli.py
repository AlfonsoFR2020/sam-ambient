"""Text-mode development and diagnostics command line for Sam."""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import logging
import os
import platform
import shutil
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from sam_ambient import __version__
from sam_ambient.adapters.audio import (
    AudioDeviceError,
    SoundDeviceCapture,
    SoundDeviceOutput,
    query_audio_devices,
)
from sam_ambient.adapters.local_discovery import (
    CleanupPolicy,
    Discovery,
    LifecycleIntent,
    cleanup_discoveries,
    discover_local,
    local_url,
    probe_service,
    provider_for,
)
from sam_ambient.adapters.ollama import (
    DEFAULT_OLLAMA_BASE_URL,
    OllamaProvider,
)
from sam_ambient.adapters.ollama.embeddings import OllamaEmbeddingAdapter
from sam_ambient.adapters.openai_compatible import OpenAICompatibleProvider
from sam_ambient.adapters.stt import (
    DEFAULT_WHISPER_CPP_URL,
    SpeechRecognitionError,
    SpeechRecognitionUnavailable,
    WhisperCppServerSTT,
    local_asset_status,
)
from sam_ambient.adapters.tts import SystemTextToSpeech, TextToSpeechUnavailable
from sam_ambient.adapters.ui.demo import run_demo_bridge
from sam_ambient.adapters.vad import WebRtcVoiceActivityDetector
from sam_ambient.configuration import ConfigurationError, SamSettings, configure_namespace
from sam_ambient.core.cleanup import CleanupOutcome, CleanupState, ShutdownOutcome
from sam_ambient.core.memory import default_memory_path
from sam_ambient.core.memory.hybrid import HybridMemoryStrategy
from sam_ambient.core.owner import read_owner_bootstrap
from sam_ambient.core.providers import (
    DataBoundary,
    LLMProvider,
    Message,
    MessageRole,
    ModelEventKind,
    ProviderError,
)
from sam_ambient.core.providers.connection_profiles import ConnectionProfile
from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.diagnostic_log import diagnostic
from sam_ambient.diagnostics import ReadinessLevel, classify_readiness
from sam_ambient.lifecycle import parent_stop_event, serve_until_stop
from sam_ambient.logging_config import add_logging_arguments, configure_logging, log_value
from sam_ambient.runtime import ProviderRefresh, RuntimeConfig, RuntimeVoiceAdapters, SamRuntime
from sam_ambient.static_server import StaticUiServer, StaticUiUnavailable
from sam_ambient.supervisor import SupervisorStore, UpdateError, UpdateStore, read_active_pointer
from sam_ambient.supervisor.browser import BrowserHandoff, ui_http_ready

log = logging.getLogger(__name__)


def _add_provider_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--provider",
        choices=("auto", "ollama", "lm-studio", "openai-compatible"),
        default="auto",
    )
    parser.add_argument("--base-url", help="Provider API base URL")
    parser.add_argument(
        "--local-compatible-url", help="Additional explicit loopback compatible endpoint"
    )
    parser.add_argument("--model", help="Model id; defaults to the first discovered model")
    parser.add_argument(
        "--api-key-env",
        default="OPENAI_API_KEY",
        help="Environment variable containing the compatible-provider API key",
    )
    parser.add_argument(
        "--compatible-is-local",
        action="store_true",
        help="Mark an explicitly configured compatible endpoint as local",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sam",
        description="Sam development harness",
    )
    parser.add_argument("--version", action="version", version=f"Sam {__version__}")
    parser.add_argument("--config", help="Explicit Sam TOML configuration file")
    subparsers = parser.add_subparsers(dest="command")

    chat = subparsers.add_parser("chat", help="Stream a text conversation")
    _add_provider_arguments(chat)
    chat.add_argument("prompt", nargs="?", help="Single prompt; omit for interactive mode")

    models = subparsers.add_parser("models", help="List provider models")
    _add_provider_arguments(models)

    doctor = subparsers.add_parser("doctor", help="Check complete local MVP readiness")
    _add_provider_arguments(doctor)
    doctor.add_argument("--root", default=".", help="Sam workspace/authorized root")
    doctor.add_argument("--state-db", help="Operational SQLite path")
    doctor.add_argument("--stt-url", default=DEFAULT_WHISPER_CPP_URL)
    doctor.add_argument("--json", action="store_true", help="Print machine-readable diagnostics")
    doctor.add_argument("--ui-port", type=int, default=8766)

    bridge = subparsers.add_parser("bridge", help="Serve the local UI protocol bridge")
    bridge.add_argument("--demo", action="store_true", help="Publish deterministic core events")
    bridge.add_argument("--port", type=int, default=8765, help="Loopback WebSocket port")

    runtime = subparsers.add_parser("runtime", help="Serve the composed local Sam runtime")
    runtime.add_argument("--config", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    _add_provider_arguments(runtime)
    runtime.add_argument("--port", type=int, default=8765, help="Loopback WebSocket port")
    runtime.add_argument("--owner-ui-port", type=int, help=argparse.SUPPRESS)
    runtime.add_argument(
        "--root",
        default=".",
        help="Authorized workspace root exposed as the 'workspace' capability root",
    )
    runtime.add_argument(
        "--allow-workspace-write",
        action="store_true",
        help="Permit approval-gated files.write within the authorized workspace root",
    )
    runtime.add_argument(
        "--console-git-status-preview",
        action="store_true",
        help="Enable the owner-reviewed Console Git status simulation",
    )
    runtime.add_argument(
        "--workspace-proposals",
        action="store_true",
        help="Let local models suggest workspace operations for individual owner review",
    )
    runtime.add_argument(
        "--allow-cloud",
        action="store_true",
        help="Permit the explicitly configured cloud provider before private tool data exists",
    )
    runtime.add_argument("--runtime-instance-id", help=argparse.SUPPRESS)
    runtime.add_argument("--owner-bootstrap-stdin", action="store_true", help=argparse.SUPPRESS)
    runtime.add_argument("--application-instance-id", help=argparse.SUPPRESS)
    runtime.add_argument("--capability-epoch", type=int, default=0, help=argparse.SUPPRESS)
    runtime.add_argument("--capabilities-revoked", action="store_true", help=argparse.SUPPRESS)
    runtime.add_argument("--safe-mode", action="store_true", help=argparse.SUPPRESS)
    runtime.add_argument("--state-db", help=argparse.SUPPRESS)
    runtime.add_argument(
        "--memory-db", help="Explicit local memory database (default: user app data)"
    )
    runtime.add_argument(
        "--no-memory", action="store_true", help="Disable durable memory for this core session"
    )
    runtime.add_argument("--no-voice", action="store_true", help="Disable microphone/VAD/STT")
    runtime.add_argument("--no-tts", action="store_true", help="Disable spoken output")
    runtime.add_argument("--keep-model", action="store_true", help="Session-only model retention")
    runtime.add_argument(
        "--keep-provider", action="store_true", help="Session-only serving-endpoint retention"
    )
    runtime.add_argument("--stt-url", default=DEFAULT_WHISPER_CPP_URL)
    runtime.add_argument(
        "--stt-language", default="auto", help="Hard recognition language code, or auto"
    )
    runtime.add_argument(
        "--preferred-languages",
        type=lambda value: tuple(part.strip() for part in value.split(",") if part.strip()),
        default=("en", "es"),
        help="Comma-separated preferred STT languages",
    )
    runtime.add_argument("--tts-voice", default="default", help="Preferred system voice id")

    ui = subparsers.add_parser("ui", help="Serve the packaged ambient UI on loopback")
    ui.add_argument("--port", type=int, default=8766, help="Loopback HTTP port")
    ui.add_argument("--open-browser", action="store_true")
    ui.add_argument("--runtime-instance-id", help=argparse.SUPPRESS)
    for command in (chat, models, doctor, bridge, runtime, ui):
        add_logging_arguments(command)
    return parser


def create_provider(args: argparse.Namespace) -> LLMProvider:
    if args.provider == "ollama":
        base_url = args.base_url or os.environ.get("OLLAMA_HOST") or DEFAULT_OLLAMA_BASE_URL
        return OllamaProvider(base_url=base_url)
    if not args.base_url:
        raise ValueError("--base-url is required for an OpenAI-compatible provider")
    api_key = os.environ.get(args.api_key_env)
    boundary = DataBoundary.LOCAL if args.compatible_is_local else DataBoundary.CLOUD
    return OpenAICompatibleProvider(
        provider_id="openai-compatible",
        base_url=args.base_url,
        api_key=api_key,
        data_boundary=boundary,
    )


async def discover_provider(
    args: argparse.Namespace,
    *,
    bootstrap: bool = False,
    progress=None,
) -> tuple[LLMProvider, str | None, Discovery | None]:
    if args.provider == "openai-compatible" and not args.compatible_is_local:
        return create_provider(args), args.model, None
    discovery_started = time.monotonic()
    diagnostic("provider.discovery_begin", state="scanning")
    preferred = None
    if bootstrap or getattr(args, "command", None) in {"doctor", "runtime"}:
        from sam_ambient.core.storage import SQLiteSessionStore

        try:
            state_path = _doctor_paths(args)[1]
            if state_path.is_file():
                store = await asyncio.to_thread(SQLiteSessionStore, state_path)
                preferred = await asyncio.to_thread(store.last_local_model)
        except Exception:
            log.warning("Last-good local preference unavailable; continuing discovery")
        log.info("Local discovery: bootstrap=%s; no downloads; preference=%s", bootstrap, preferred)
    discovery = await discover_local(
        provider=args.provider,
        base_url=args.base_url,
        model=args.model,
        compatible_url=args.local_compatible_url,
        bootstrap=bootstrap,
        preferred=preferred,
        progress=progress,
    )
    for service in discovery.services:
        log.info(
            "Provider %s: installed=%s running=%s models=%d; %s",
            service.id,
            bool(service.executable),
            service.running,
            len(service.models),
            service.detail,
        )
        log.debug("Discovery endpoint: %s", service.endpoint)
    selected = discovery.selected
    diagnostic(
        "provider.discovery_end",
        state="available" if selected else "unavailable",
        elapsed_ms=round((time.monotonic() - discovery_started) * 1000),
        count=sum(len(service.models) for service in discovery.services),
    )
    log.info(
        "Selected provider=%s model=%s; %s",
        selected.id if selected else "none",
        log_value(discovery.model or "none"),
        discovery.reason,
    )
    fallback = next(
        (service for service in discovery.services if service.id == args.provider),
        discovery.services[0],
    )
    return provider_for(selected or fallback), discovery.model, discovery


async def select_model(
    provider: LLMProvider,
    requested_model: str | None,
    cancellation: CancellationToken,
) -> str:
    if requested_model:
        return requested_model
    models = await provider.list_models(cancellation)
    if not models:
        raise ProviderError(f"{provider.id} has no installed/available models")
    return models[0].id


async def stream_response(
    provider: LLMProvider,
    messages: Sequence[Message],
    *,
    model: str,
    cancellation: CancellationToken,
    write: Callable[[str], None] | None = None,
) -> str:
    output = write or sys.stdout.write
    parts: list[str] = []
    async for event in provider.stream_chat(
        messages,
        (),
        model=model,
        cancellation=cancellation,
    ):
        if event.kind is ModelEventKind.TEXT_DELTA:
            parts.append(event.text)
            output(event.text)
    return "".join(parts)


async def run_chat(args: argparse.Namespace) -> int:
    provider, requested, _ = await discover_provider(args)
    try:
        cancellation = CancellationToken()
        model = await select_model(provider, requested or args.model, cancellation)
        history: list[Message] = []
        prompt = args.prompt

        while True:
            if prompt is None:
                try:
                    prompt = await asyncio.to_thread(input, "You> ")
                except EOFError:
                    return 0
                if prompt.strip().lower() in {"/exit", "/quit"}:
                    return 0
                if not prompt.strip():
                    prompt = None
                    continue
            history.append(Message(MessageRole.USER, prompt))
            if args.prompt is None:
                print("Sam> ", end="", flush=True)
            assistant = await stream_response(
                provider,
                history,
                model=model,
                cancellation=cancellation,
            )
            print()
            history.append(Message(MessageRole.ASSISTANT, assistant))
            if args.prompt is not None:
                return 0
            prompt = None
    finally:
        await provider.aclose()


async def run_models(args: argparse.Namespace) -> int:
    provider, _, _ = await discover_provider(args)
    try:
        models = await provider.list_models(CancellationToken())
        for model in models:
            context = f" context={model.context_window}" if model.context_window else ""
            license_summary = model.license.splitlines()[0][:100] if model.license else ""
            license_name = f" license={license_summary}" if license_summary else ""
            print(f"{model.id}{context}{license_name}")
        return 0
    finally:
        await provider.aclose()


async def run_doctor(args: argparse.Namespace) -> int:
    provider, selected_model, discovery = await discover_provider(args)
    root, state_db = _doctor_paths(args)
    settings = args._sam_settings
    report: dict[str, object] = {
        "sam_version": __version__,
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "architecture": platform.machine(),
        },
        "runtime": {
            "compatible": sys.version_info >= (3, 12),
            "python": platform.python_version(),
            "uv": shutil.which("uv"),
            "detail": (
                f"Python {platform.python_version()} ({platform.system()} {platform.machine()})"
            ),
        },
        "configuration": {
            "schema_version": settings.schema_version,
            "sources": [str(path) for path in settings.sources],
            "detail": (
                "Loaded " + ", ".join(str(path) for path in settings.sources)
                if settings.sources
                else "Built-in defaults active"
            ),
        },
        "browser": {
            "available": platform.system() == "Windows"
            or bool(shutil.which("xdg-open") or shutil.which("open")),
            "mode": "system browser",
        },
        "workspace": {
            "path": str(root),
            "writable": os.access(root, os.W_OK),
        },
        "authorized_roots": [str(root)],
    }
    try:
        cancellation = CancellationToken()
        health = await provider.health(cancellation)
        models = (
            ([selected_model] if selected_model else [])
            if discovery
            else [item.id for item in await provider.list_models(cancellation)]
            if health.available
            else []
        )
        if discovery:
            report.update(discovery.to_dict())
        report["provider"] = {
            "id": provider.id,
            "available": health.available,
            "detail": "reachable" if health.available else "unavailable",
            "version": health.version,
            "models": models,
        }
        try:
            devices, default_devices = await asyncio.to_thread(query_audio_devices)
            device_names = [str(device["name"])[:200] for device in devices]
            report["audio"] = {
                "available": bool(device_names),
                "devices": device_names[:32],
                "truncated": len(device_names) > 32,
                "default": default_devices,
                "input_available": any(
                    device.get("max_input_channels", 0) > 0 for device in devices
                ),
                "output_available": any(
                    device.get("max_output_channels", 0) > 0 for device in devices
                ),
            }
        except Exception as error:
            report["audio"] = {
                "available": False,
                "input_available": False,
                "output_available": False,
                "detail": str(error)[:300],
            }

        tts_available = False
        tts_detail = "unavailable"
        try:
            tts = SystemTextToSpeech()
            try:
                await tts.probe()
                tts_available = True
                tts_detail = tts.backend_id
                voices = [
                    {"id": voice.voice_id, "locale": voice.locale}
                    for voice in await tts.list_voices()
                ][:64]
            finally:
                outcome = await tts.aclose()
                if isinstance(outcome, CleanupOutcome) and not outcome.resources_released:
                    raise _RuntimeCleanupUnresolved(tts)
        except _RuntimeCleanupUnresolved:
            raise
        except Exception as error:
            tts_detail = str(error)[:300]
            voices = []
        report["tts"] = {
            "available": tts_available,
            "backend": tts_detail,
            "detail": tts_detail,
            "voices": voices,
        }

        try:
            parsed_stt = urlsplit(args.stt_url)
            stt_host = parsed_stt.hostname or "127.0.0.1"
            stt_port = parsed_stt.port or (443 if parsed_stt.scheme == "https" else 80)
            async with asyncio.timeout(2):
                _reader, writer = await asyncio.open_connection(stt_host, stt_port)
            writer.close()
            await writer.wait_closed()
            stt_available = True
            stt_detail = "TCP reachable"
        except Exception as error:
            stt_available = False
            stt_detail = f"{type(error).__name__}: {error}"[:300]
        assets = local_asset_status(root)
        report["stt"] = {
            "available": stt_available,
            "endpoint": args.stt_url,
            "detail": stt_detail,
            "assets_available": assets["available"],
            "assets": assets,
        }

        ui_index = files("sam_ambient").joinpath("static/index.html")
        report["ui"] = {
            "available": ui_index.is_file(),
            "transport": "localhost-websocket",
            "url": f"http://127.0.0.1:{args.ui_port}",
            "running": await ui_http_ready(args.ui_port),
        }
        component_root = root / ".sam/components/sam-core"
        active: dict[str, object] = {"version": __version__, "source": "python-package"}
        if (component_root / "active.json").exists():
            try:
                pointer = read_active_pointer("sam-core", component_root)
                active = {
                    "version": pointer["version"],
                    "artifact_hash": pointer["artifact_hash"],
                    "source": "active.json",
                }
            except UpdateError as error:
                active = {"error": str(error), "source": "invalid-active.json"}
        report["active_component"] = active

        if state_db.is_file():
            report["supervisor"] = SupervisorStore(state_db).diagnostic_snapshot()
            try:
                report["updates"] = [
                    {
                        "update_tx_id": item.update_tx_id,
                        "component_id": item.component_id,
                        "state": item.state,
                    }
                    for item in UpdateStore(state_db).incomplete()
                ]
            except UpdateError as error:
                report["updates"] = {"error": str(error)}
        else:
            report["supervisor"] = {"state": "not_started", "state_db": str(state_db)}
            report["updates"] = []

        readiness = classify_readiness(report)
        report["readiness"] = [item.to_dict() for item in readiness]
        report["mode"] = (
            "READY"
            if all(
                item.level is ReadinessLevel.READY
                for item in readiness
                if item.id in {"runtime", "model", "ui"}
            )
            else "DEGRADED"
        )

        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True, default=str))
        else:
            _print_doctor(report, verbose=args.verbose)
        return 0 if health.available and bool(models) and ui_index.is_file() else 1
    finally:
        await provider.aclose()


def _doctor_paths(args: argparse.Namespace) -> tuple[Path, Path]:
    root = Path(args.root).resolve(strict=True)
    state_db = (
        Path(args.state_db).resolve(strict=False) if args.state_db else root / ".sam/state.db"
    )
    return root, state_db


def _print_doctor(report: dict[str, object], *, verbose: bool = False) -> None:
    provider = report["provider"]
    audio = report["audio"]
    tts = report["tts"]
    stt = report["stt"]
    ui = report["ui"]
    active = report["active_component"]
    assert isinstance(provider, dict)
    assert isinstance(audio, dict)
    assert isinstance(tts, dict)
    assert isinstance(stt, dict)
    assert isinstance(ui, dict)
    assert isinstance(active, dict)
    print(f"Sam {report['sam_version']} - {report['mode']}")
    for item in report["readiness"]:
        print(f"[{item['level']:<13}] {item['id']}: {item['summary']}")
        if item.get("action"):
            print(f"                Next: {item['action']}")
    if not verbose:
        print("Use --verbose for component inventory; --json for machine-readable output.")
        return
    print("\nDetails")
    supervisor = report["supervisor"]
    assert isinstance(supervisor, dict)
    print(f"Supervisor: {supervisor.get('state', 'persisted component status below')}")
    if "components" in supervisor:
        for component in supervisor["components"].values():
            print(f"  {component['component_id']}: {component['health']}")
    print(f"Security: {supervisor.get('security', {})}")
    print(f"Active core: {active.get('version', active.get('error', 'unknown'))}")
    print(
        f"Packaged UI: {'ready' if ui['available'] else 'missing'}; "
        f"{ui['url']}; running={ui['running']}"
    )
    print(f"Audio devices: {len(audio.get('devices', [])) if audio.get('available') else 0}")
    print(f"STT: {'reachable' if stt['available'] else 'unavailable'} ({stt['detail']})")
    print(f"  Assets: {stt.get('assets', {}).get('detail', 'not inspected')}")
    print(f"TTS: {'ready' if tts['available'] else 'unavailable'} ({tts['backend']})")
    if tts.get("voices"):
        print(
            "  Voices: "
            + ", ".join(f"{voice['id']} ({voice['locale']})" for voice in tts["voices"])
        )
    print(
        f"Provider: {'healthy' if provider['available'] else 'unavailable'} "
        f"({provider['detail']}); models={len(provider['models'])}"
    )
    for service in report.get("providers", []):
        print(
            f"{service['id']}: installed={bool(service['executable'])} "
            f"running={service['running']} "
            f"models={service['models']}; {service['detail']}"
        )
    print(f"Selected: {report.get('selection', {'provider': provider['id']})}")
    print(f"Authorized roots: {', '.join(report['authorized_roots'])}")


def _exit_cleanup_policy(args: argparse.Namespace, policy: CleanupPolicy) -> CleanupPolicy:
    """Session flags never mutate settings; a kept model also needs its endpoint."""
    keep_model = getattr(args, "keep_model", False)
    return CleanupPolicy(
        "keep" if keep_model else policy.model_on_exit,
        "keep" if keep_model or getattr(args, "keep_provider", False) else policy.provider_on_exit,
    )


async def _check_connection_profile(
    profile: ConnectionProfile, discovery: Discovery | None
) -> ProviderRefresh:
    """Validate one exact loopback route with a read-only inventory request."""
    if profile.endpoint is not None:
        candidate = (
            OllamaProvider(
                base_url=profile.endpoint,
                data_boundary=DataBoundary.LOCAL,
                generation=profile.generation,
            )
            if profile.provider == "ollama"
            else OpenAICompatibleProvider(
                provider_id=profile.provider,
                base_url=profile.endpoint,
                data_boundary=DataBoundary.LOCAL,
                generation=profile.generation,
            )
        )
        selected = False
        try:
            await candidate.pin_profile_model(profile.model, CancellationToken())
            if not profile.matches(candidate, profile.model):
                return ProviderRefresh(None, None, "Saved endpoint identity changed", ())
            selected = True
            return ProviderRefresh(
                candidate,
                profile.model,
                {
                    "ollama": "Exact local Ollama alias and inventory digest confirmed",
                    "lm-studio": "Exact LM Studio alias and loaded chat instance confirmed",
                    "openai-compatible": "Exact local alias advertised; loaded state is unknown",
                }[profile.provider],
                (),
            )
        except ProviderError:
            reason = (
                "LM Studio requires an already loaded chat instance advertised by its v1 inventory"
                if profile.provider == "lm-studio"
                else "Saved local endpoint or model is unavailable"
            )
            return ProviderRefresh(None, None, reason, ())
        finally:
            if not selected:
                await candidate.aclose()
    if discovery is not None:
        for entry in discovery.services:
            if entry.id != profile.provider:
                continue
            service = replace(entry, endpoint=local_url(entry.endpoint))
            candidate = provider_for(service)
            selected = False
            try:
                if not profile.matches(candidate, profile.model):
                    continue
                await probe_service(service)
                if service.running and profile.model in service.models:
                    reason = "Saved local endpoint and exact model confirmed"
                    checked = replace(
                        discovery,
                        services=[
                            service if item is entry else item for item in discovery.services
                        ],
                        selected=service,
                        model=profile.model,
                        reason=reason,
                    )
                    result = ProviderRefresh(
                        candidate, profile.model, reason, tuple(checked.to_dict()["providers"])
                    )
                    selected = True
                    return result
                break
            finally:
                if not selected:
                    await candidate.aclose()
    return ProviderRefresh(None, None, "Saved local endpoint or model is unavailable", ())


async def run_runtime(args: argparse.Namespace) -> int:
    args.state_db = args.state_db or str(Path(args.root) / ".sam/state.db")
    provider, model, discovery = await discover_provider(args, bootstrap=False)
    discoveries = [discovery] if discovery is not None else []
    # LM Studio aliases and server ports can be reused after a replacement.
    # Legacy alias/port observations are not restored as cleanup authority.
    lifecycle_intent = LifecycleIntent.FAILURE
    configured = getattr(args, "_sam_settings", SamSettings())
    lifecycle_policy = CleanupPolicy(
        configured.lifecycle.model_on_exit,
        configured.lifecycle.provider_on_exit,
    )
    runtime_holder = []

    async def progress(state, provider_id, requested_model):
        if runtime_holder:
            runtime = runtime_holder[0]
            task = asyncio.current_task()
            if task is runtime._provider_refresh_task and not task.cancelling():
                await runtime._publish_provider_status(
                    state,
                    provider=provider_id,
                    model=requested_model,
                    request_id=runtime._pending_provider_request_id,
                )

    async def refresh(provider_id: str | None, requested_model: str | None):
        refresh_args = copy.copy(args)
        if provider_id is not None:
            refresh_args.provider = provider_id
            if provider_id != args.provider:
                refresh_args.base_url = (
                    args.local_compatible_url if provider_id == "openai-compatible" else None
                )
        if requested_model is not None:
            refresh_args.model = requested_model
        refreshed_provider, refreshed_model, refreshed = await discover_provider(
            refresh_args, bootstrap=True, progress=progress
        )
        catalog = tuple(refreshed.to_dict()["providers"]) if refreshed else ()
        reason = refreshed.reason if refreshed else "explicit configuration"
        if refreshed is not None and refreshed.selected is None:
            await refreshed_provider.aclose()
            await refreshed.aclose()
            return ProviderRefresh(None, None, reason, catalog)
        if refreshed is not None:
            discoveries.append(refreshed)
        return ProviderRefresh(refreshed_provider, refreshed_model, reason, catalog)

    async def check_profile(profile: ConnectionProfile) -> ProviderRefresh:
        return await _check_connection_profile(profile, discoveries[-1] if discoveries else None)

    embedding = None
    try:
        selected_embedding = configured.memory.embedding
        if selected_embedding is not None and not getattr(args, "no_memory", False):
            embedding = OllamaEmbeddingAdapter(
                selected_embedding.endpoint,
                selected_embedding.model,
                selected_embedding.digest,
                selected_embedding.dimensions,
            )
        lifecycle_intent, effective_policy = await _serve_runtime(
            args,
            provider,
            model,
            discovery,
            refresh,
            runtime_observer=runtime_holder.append,
            profile_checker=check_profile,
            memory_retrieval=HybridMemoryStrategy(embedding) if embedding is not None else None,
        )
        lifecycle_policy = CleanupPolicy(
            str(effective_policy["model_on_exit"]),
            str(effective_policy["provider_on_exit"]),
        )
        return 0
    finally:
        if embedding is not None:
            try:
                async with asyncio.timeout(3):
                    await embedding.aclose()
            except Exception as error:
                log.warning("Local embedding transport cleanup failed: %s", type(error).__name__)
        try:
            async with asyncio.timeout(18):
                exit_policy = _exit_cleanup_policy(args, lifecycle_policy)
                diagnostic(
                    "cleanup.begin",
                    intent=lifecycle_intent.value,
                    policy=exit_policy.model_on_exit,
                    keep_model=exit_policy.model_on_exit == "keep",
                    keep_provider=exit_policy.provider_on_exit == "keep",
                )
                results = await cleanup_discoveries(
                    discoveries, intent=lifecycle_intent, policy=exit_policy
                )
                for result in results:
                    diagnostic(
                        "cleanup.result", resource=result.resource, state=result.status.value
                    )
                diagnostic("cleanup.complete", count=len(results))
        except Exception as error:
            diagnostic("cleanup.failed", state="failed", error_class=type(error).__name__)
            log.warning("Provider cleanup failed without blocking shutdown: %s", error)
        # Once composed, the runtime retains provider cleanup ownership too.
        if not runtime_holder:
            await provider.aclose()
        elif runtime_holder[0].cleanup_status.state.value != "completed":
            raise _RuntimeCleanupUnresolved(runtime_holder[0])


async def _serve_runtime(
    args: argparse.Namespace,
    provider: LLMProvider,
    model: str | None,
    discovery: Discovery | None,
    provider_refresher=None,
    runtime_observer=None,
    profile_checker=None,
    memory_retrieval: HybridMemoryStrategy | None = None,
) -> tuple[LifecycleIntent, dict[str, object]]:
    from sam_ambient.adapters.mcp import McpClient, McpError

    configured = getattr(args, "_sam_settings", SamSettings())

    parent_intent = LifecycleIntent.QUIT

    def set_parent_intent(value: str) -> None:
        nonlocal parent_intent
        parent_intent = LifecycleIntent(value)

    owner_session = read_owner_bootstrap() if args.owner_bootstrap_stdin else None
    stop = parent_stop_event(set_parent_intent) if args.runtime_instance_id else asyncio.Event()
    tts = None
    output = None
    if not args.no_tts:
        try:
            tts = SystemTextToSpeech()
            output = SoundDeviceOutput(tts.audio_format)
        except (TextToSpeechUnavailable, AudioDeviceError) as error:
            if tts is not None:
                await tts.aclose()
            tts = None
            output = None
            log.warning("Spoken output unavailable: %s; text output remains available", error)
    log.info("TTS: %s", tts.backend_id if tts else "disabled/unavailable")
    diagnostic(
        "speech.init",
        component="synthesis",
        state="disabled" if args.no_tts else "available" if tts else "unavailable",
    )
    voice = None
    stt_status = "disabled by --no-voice"
    if not args.no_voice:
        try:
            stt = WhisperCppServerSTT(
                base_url=args.stt_url, preferred_languages=args.preferred_languages
            )
        except ValueError:
            stt_status = "Unavailable: check that the Whisper.cpp URL and port are valid and local"
        else:
            try:
                await stt.ensure_ready(Path(args.root))
                voice = RuntimeVoiceAdapters(
                    SoundDeviceCapture(), WebRtcVoiceActivityDetector(), stt
                )
                stt_status = "Ready: Whisper.cpp health confirmed"
            except (SpeechRecognitionError, AudioDeviceError) as error:
                if isinstance(error, SpeechRecognitionUnavailable):
                    detail = error.startup_status
                elif isinstance(error, AudioDeviceError):
                    detail = "microphone capture or voice activity initialization failed"
                else:
                    detail = "recognition service initialization failed"
                stt_status = f"Unavailable: {detail}"
                await stt.aclose()
            except BaseException:
                await stt.aclose()
                raise
        if voice is None:
            log.warning("Speech input: %s; text input remains available", stt_status)
    log.info(
        "Microphone/STT: %s",
        stt_status + "; default audio device checked on capture" if voice else stt_status,
    )
    diagnostic(
        "speech.init",
        component="stt",
        state="disabled" if args.no_voice else "available" if voice else "unavailable",
    )
    runtime = SamRuntime(
        provider,
        RuntimeConfig(
            workspace_root=Path(args.root),
            port=args.port,
            owner_ui_port=args.owner_ui_port,
            model=model or args.model,
            provider_selection_reason=discovery.reason if discovery else "explicit configuration",
            model_unavailable_reason=discovery.reason
            if discovery and not discovery.selected
            else None,
            startup_provider=discovery.pending_provider if discovery else None,
            startup_model=discovery.pending_model if discovery else None,
            stt_status=stt_status,
            allow_cloud=args.allow_cloud,
            workspace_writable=args.allow_workspace_write,
            console_git_status_preview=args.console_git_status_preview,
            workspace_proposals=args.workspace_proposals,
            runtime_instance_id=args.runtime_instance_id,
            application_instance_id=args.application_instance_id,
            capability_epoch=args.capability_epoch,
            capabilities_active=not (args.capabilities_revoked or args.safe_mode),
            capability_reason=(
                "supervisor_safe_mode"
                if args.safe_mode
                else "supervisor_revoked_after_failure"
                if args.capabilities_revoked
                else None
            ),
            state_db=Path(args.state_db) if args.state_db else None,
            memory_db=None
            if args.no_memory
            else Path(args.memory_db)
            if args.memory_db
            else default_memory_path(),
            memory_backup_dir=configured.memory.backup_directory,
            tts_voice=args.tts_voice,
            language=args.stt_language,
            conversation=configured.conversation,
            conversation_sources=configured.conversation_sources,
            visual_settings=asdict(configured.visual),
            audio_settings=asdict(configured.audio),
            lifecycle_settings=asdict(configured.lifecycle),
        ),
        voice=voice,
        tts=tts,
        audio_output=output,
        provider_refresher=provider_refresher,
        profile_checker=profile_checker,
        owner_session=owner_session,
        memory_retrieval=memory_retrieval,
    )
    mcp_clients: list[McpClient] = []
    if runtime_observer is not None:
        runtime_observer(runtime)
    try:
        external = getattr(getattr(args, "_sam_settings", None), "external", None)
        for server in getattr(external, "mcp_servers", ()):
            client = McpClient(server)
            try:
                external_tools = await client.start()
                for tool in external_tools:
                    runtime.tools.register(tool)
            except (McpError, ValueError) as error:
                await client.close()
                log.error("MCP server %s unavailable (fail closed): %s", server.server_id, error)
                continue
            mcp_clients.append(client)
            log.info(
                "MCP server %s ready: %d approval-gated tools",
                server.server_id,
                len(external_tools),
            )
        if discovery is not None:
            runtime._provider_catalog = tuple(discovery.to_dict()["providers"])
        await runtime.start()
        health_state = "HEALTHY"
        health_detail = "runtime ready"
        try:
            async with asyncio.timeout(3):
                provider_health = await provider.health(CancellationToken())
            if not provider_health.available:
                health_state = "DEGRADED"
                health_detail = "provider unavailable; run sam doctor for discovery status"
        except Exception as error:
            health_state = "DEGRADED"
            health_detail = f"provider health failed: {type(error).__name__}"[:500]
        if not runtime.capability_authority.snapshot.active:
            health_state = "DEGRADED"
            health_detail = "runtime ready with computer-action capabilities revoked"
        if discovery is not None and discovery.selected is None:
            health_state, health_detail = "DEGRADED", discovery.reason
        log.info("Core %s: %s", health_state, health_detail)
        if args.runtime_instance_id:
            print(
                "SAM_READY "
                + json.dumps(
                    {
                        "health": health_state,
                        "instance_id": args.runtime_instance_id,
                        "detail": health_detail,
                        "port": runtime.bridge.port,
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                ),
                flush=True,
            )
        log.info("Core bridge: ws://127.0.0.1:%d", runtime.bridge.port)

        async def await_quit() -> None:
            shutdown = asyncio.create_task(runtime.shutdown_requested.wait())
            restart = asyncio.create_task(runtime.restart_requested.wait())
            done, pending = await asyncio.wait(
                {shutdown, restart}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            if args.runtime_instance_id:
                print(
                    ("SAM_RESTART " if restart in done else "SAM_SHUTDOWN ")
                    + json.dumps({"instance_id": args.runtime_instance_id}),
                    flush=True,
                )
            else:
                stop.set()

        quit_task = asyncio.create_task(await_quit())
        bootstrap_task = None
        if provider_refresher is not None and (
            model is None or discovery is None or not discovery.selected
        ):
            bootstrap_task = asyncio.create_task(runtime._refresh_providers(None, None, False))
        try:
            await serve_until_stop(runtime.serve_forever(), stop)
        finally:
            if bootstrap_task is not None:
                bootstrap_task.cancel()
                await asyncio.gather(bootstrap_task, return_exceptions=True)
            quit_task.cancel()
            await asyncio.gather(quit_task, return_exceptions=True)
        return parent_intent, dict(runtime._lifecycle_settings)
    finally:
        await runtime.close()
        await asyncio.gather(*(client.close() for client in mcp_clients), return_exceptions=True)
        log.info("Core stopped")


async def run_ui(args: argparse.Namespace) -> int:
    server = StaticUiServer(port=args.port)
    try:
        await server.start()
        if args.runtime_instance_id:
            print(
                "SAM_READY "
                + json.dumps(
                    {
                        "health": "HEALTHY",
                        "instance_id": args.runtime_instance_id,
                        "detail": "packaged ambient UI ready",
                        "port": server.port,
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                ),
                flush=True,
            )
        log.info("Sam UI: http://127.0.0.1:%d", server.port)
        if args.open_browser:
            await BrowserHandoff(server.port).open_once()
        stop = parent_stop_event() if args.runtime_instance_id else asyncio.Event()
        await serve_until_stop(server.serve_forever(), stop)
        return 0
    finally:
        await server.close()


async def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "chat":
        return await run_chat(args)
    if args.command == "models":
        return await run_models(args)
    if args.command == "doctor":
        return await run_doctor(args)
    if args.command == "bridge":
        if not args.demo:
            raise ValueError("bridge currently requires --demo until the core lifecycle is wired")
        await run_demo_bridge(args.port)
        return 0
    if args.command == "runtime":
        return await run_runtime(args)
    if args.command == "ui":
        return await run_ui(args)
    raise AssertionError(f"unhandled command: {args.command}")


class _RuntimeCleanupUnresolved(RuntimeError):
    def __init__(self, runtime: SamRuntime | SystemTextToSpeech):
        super().__init__("runtime cleanup is unresolved")
        self.runtime = runtime  # Retain the owner until the explicit process boundary.

    @property
    def outcome(self) -> ShutdownOutcome:
        result = self.runtime.cleanup_status
        if isinstance(result, CleanupOutcome):
            return ShutdownOutcome(
                result.operation_id,
                result.state,
                ("tts",) if not result.resources_released else (),
                ("tts",) if result.state == CleanupState.FAILED else (),
                result,
            )
        return result


async def _dispatch_with_cleanup_boundary(args: argparse.Namespace) -> int:
    try:
        return await _dispatch(args)
    except _RuntimeCleanupUnresolved as error:
        outcome = error.outcome  # Recheck after external cleanup, including doctor TTS.
        payload = {
            "instance_id": getattr(args, "runtime_instance_id", ""),
            "state": outcome.state.value,
            "pending": len(outcome.pending_components),
            "failures": len(outcome.failed_components),
        }
        try:
            print("SAM_CLEANUP " + json.dumps(payload, separators=(",", ":")), flush=True)
        except (OSError, ValueError):
            pass  # A lost parent channel must not trigger unsafe runner teardown.
        diagnostic("runtime.cleanup", **payload)
        if outcome.requires_live_loop:
            # asyncio.run would cancel every pending task, including the transport
            # observer. This core-only last resort reports unresolved ownership,
            # then exits abnormally; it never claims that children were reaped.
            try:
                sys.stderr.flush()
            except (OSError, ValueError):
                pass
            os._exit(3)
        return 0 if outcome.state.value == "completed" else 3


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(arguments)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        configure_namespace(args, arguments)
    except ConfigurationError as error:
        parser.error(str(error))
    configure_logging(args)
    try:
        return asyncio.run(_dispatch_with_cleanup_boundary(args))
    except OperationCancelled:
        print("Cancelled.", file=sys.stderr)
        return 130
    except (ProviderError, StaticUiUnavailable, ValueError) as error:
        print(
            f"Error: {type(error).__name__}" if args.diagnostic else f"Error: {error}",
            file=sys.stderr,
        )
        return 2
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
