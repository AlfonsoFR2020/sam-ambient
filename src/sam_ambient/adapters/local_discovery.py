"""Known loopback discovery and opt-in bounded bootstrap; never download."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from sam_ambient.adapters.http import HttpStatusError, HttpxJsonTransport
from sam_ambient.adapters.ollama import DEFAULT_OLLAMA_BASE_URL, OllamaProvider
from sam_ambient.adapters.ollama.provider import normalize_ollama_base_url
from sam_ambient.adapters.openai_compatible import OpenAICompatibleProvider
from sam_ambient.core.providers import DataBoundary, LLMProvider
from sam_ambient.core.turns import CancellationToken

LM_STUDIO_URL = "http://127.0.0.1:1234/v1"
log = logging.getLogger(__name__)


class LifecycleIntent(StrEnum):
    QUIT = "quit"
    RESTART = "restart"
    FAILURE = "failure"


class CleanupStatus(StrEnum):
    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"
    UNSUPPORTED = "unsupported"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class CleanupPolicy:
    model_on_exit: str = "keep"
    provider_on_exit: str = "keep"

    def __post_init__(self) -> None:
        if self.model_on_exit not in {"keep", "unload_if_sam_loaded"}:
            raise ValueError("unsupported model exit policy")
        if self.provider_on_exit not in {"keep", "stop_if_sam_started"}:
            raise ValueError("unsupported provider exit policy")


@dataclass(frozen=True, slots=True)
class CleanupResult:
    resource: str
    provider: str
    status: CleanupStatus
    detail: str


def local_url(value: str) -> str:
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    try:
        loopback = host == "localhost" or ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if (
        parsed.scheme not in {"http", "https"}
        or not loopback
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Local discovery requires an http(s) loopback URL without credentials")
    _ = parsed.port  # Validate malformed/out-of-range ports before any network operation.
    return value.rstrip("/")


def find_lms() -> str | None:
    """Only probe the provider's per-user installation locations."""
    for directory in (Path.home() / ".lmstudio/bin", Path.home() / ".cache/lm-studio/bin"):
        candidate = directory / ("lms.exe" if os.name == "nt" else "lms")
        try:
            if candidate.is_file() and candidate.resolve(strict=True) == candidate:
                return str(candidate)
        except OSError:
            continue
    return None


async def lms_status(executable: str, subject: str) -> dict:
    """Only status commands: `ps`/`ls` can implicitly wake a stopped daemon."""
    if subject not in {"daemon", "server"}:
        raise ValueError("only read-only lms status is supported")
    process = None
    try:
        async with asyncio.timeout(2):
            process = await asyncio.create_subprocess_exec(
                executable,
                subject,
                "status",
                "--json",
                "--quiet",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            assert process.stdout is not None
            raw = bytearray()
            while chunk := await process.stdout.read(16_385 - len(raw)):
                raw.extend(chunk)
                if len(raw) > 16_384:
                    return {}
            if await process.wait() != 0:
                return {}
            body = json.loads(raw)
            return body if isinstance(body, dict) else {}
    except (OSError, ValueError, TimeoutError):
        return {}
    finally:
        if process is not None and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


@dataclass(frozen=True, slots=True)
class ModelInventory:
    status: str
    models: tuple[str, ...] = ()

    @property
    def retryable(self) -> bool:
        return self.status in {"timeout", "cli_failed"}


async def lms_models(executable: str) -> ModelInventory:
    """Read the installed LM Studio inventory without loading or downloading."""

    process = None
    try:
        async with asyncio.timeout(4):
            process = await asyncio.create_subprocess_exec(
                executable,
                "ls",
                "--json",
                "--quiet",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            assert process.stdout is not None
            # StreamReader.read(n) may return just the first available chunk.
            # Wait for EOF without permitting unbounded provider output.
            raw = bytearray()
            while chunk := await process.stdout.read(min(16_384, 262_145 - len(raw))):
                raw.extend(chunk)
                if len(raw) > 262_144:
                    return ModelInventory("malformed")
            if await process.wait() != 0:
                return ModelInventory("cli_failed")
            body = json.loads(raw)
            rows = body.get("models", body.get("data")) if isinstance(body, dict) else body
            if not isinstance(rows, list):
                return ModelInventory("malformed")
            if any(
                not isinstance(row, (dict, str))
                or (
                    isinstance(row, dict)
                    and not any(isinstance(row.get(key), str) for key in ("modelKey", "id", "path"))
                )
                for row in rows[:256]
            ):
                return ModelInventory("malformed")
            string_ids = [row for row in rows[:256] if isinstance(row, str)]
            models = (
                _ids(rows, "modelKey")
                or _ids(rows, "id")
                or _ids(rows, "path")
                or _ids([{"id": value} for value in string_ids], "id")
            )
            return ModelInventory("available" if models else "empty", tuple(models))
    except TimeoutError:
        return ModelInventory("timeout")
    except OSError:
        return ModelInventory("unavailable")
    except ValueError:
        return ModelInventory("malformed")
    finally:
        if process is not None and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


@dataclass
class LocalService:
    id: str
    endpoint: str
    executable: str | None = None
    running: bool = False
    models: list[str] = field(default_factory=list)
    available_models: list[str] = field(default_factory=list)
    installed_models: list[str] = field(default_factory=list)
    detail: str = "unavailable"
    daemon_running: bool | None = None
    started_by_sam: bool = False
    server_running: bool | None = None
    inventory_status: str = "unavailable"
    inventory_retryable: bool = False
    cli_state: str = "unknown"
    endpoint_source: str = "default"
    inventory_source: str = "unknown"


def _lm_native_v1(body: dict) -> tuple[list[str], list[str], list[str]] | None:
    rows = body.get("models")
    if not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or not isinstance(row.get("type"), str)
        or not isinstance(row.get("key"), str)
        for row in rows
    ):
        return None
    chat = [row for row in rows if row["type"] == "llm"]
    installed = _ids(chat, "key")
    unavailable = []
    loaded = []
    for row in chat:
        instances = row.get("loaded_instances")
        if isinstance(instances, list) and (
            not instances
            or all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in instances)
        ):
            if not instances:
                unavailable.extend(_ids([row], "key"))
            else:
                aliases = _ids(instances, "id")
                loaded.extend(aliases)
                if row["key"] not in aliases:
                    unavailable.extend(_ids([row], "key"))
    return installed, loaded, unavailable


@dataclass
class Discovery:
    services: list[LocalService]
    selected: LocalService | None
    model: str | None
    reason: str
    owned_processes: list[asyncio.subprocess.Process] = field(default_factory=list, repr=False)
    pending_provider: str | None = None
    pending_model: str | None = None
    _closed: bool = field(default=False, repr=False)

    async def aclose(
        self,
        *,
        intent: LifecycleIntent = LifecycleIntent.FAILURE,
        policy: CleanupPolicy | None = None,
    ) -> tuple[CleanupResult, ...]:
        """Release only resources this discovery instance proved it created.

        Restart/failure never invokes optional provider cleanup. Handles are not
        reconstructed from persisted PIDs or current external state.
        """
        policy = policy or CleanupPolicy()
        if self._closed:
            return ()
        self._closed = True
        results: list[CleanupResult] = []
        if intent is not LifecycleIntent.QUIT:
            log.info("Provider cleanup skipped: lifecycle reason=%s", intent)
            self.owned_processes.clear()
            return tuple(results)

        if policy.model_on_exit == "unload_if_sam_loaded" and self.selected:
            results.append(
                CleanupResult(
                    "model",
                    self.selected.id,
                    CleanupStatus.SKIPPED,
                    "Sam cannot verify model load ownership; manage the load in the provider",
                )
            )
        if policy.provider_on_exit == "stop_if_sam_started":
            if self.selected and (
                self.selected.id == "lm-studio" or not self.selected.started_by_sam
            ):
                results.append(await stop_owned_service(self.selected, []))
            for service in self.services:
                if service.id == "lm-studio" or not service.started_by_sam:
                    continue
                try:
                    result = await stop_owned_service(service, self.owned_processes)
                except Exception as error:
                    result = CleanupResult(
                        "provider", service.id, CleanupStatus.FAILED, type(error).__name__
                    )
                results.append(result)
                log.info(
                    "Provider cleanup provider=%s status=%s detail=%s",
                    service.id,
                    result.status,
                    result.detail,
                )
                service.started_by_sam = False
        for result in results:
            if result.status is CleanupStatus.SKIPPED:
                log.info(
                    "Exit cleanup resource=%s provider=%s status=%s detail=%s",
                    result.resource,
                    result.provider,
                    result.status,
                    result.detail,
                )
        self.owned_processes.clear()
        return tuple(results)

    def to_dict(self) -> dict:
        return {
            "providers": [asdict(service) for service in self.services],
            "selection": {
                "provider": self.selected.id if self.selected else None,
                "model": self.model,
                "reason": self.reason,
                "pending_provider": self.pending_provider,
                "pending_model": self.pending_model,
            },
        }


async def cleanup_discoveries(
    discoveries: list[Discovery], *, intent: LifecycleIntent, policy: CleanupPolicy
) -> tuple[CleanupResult, ...]:
    """Apply one ordered exit policy across refresh snapshots of the same services."""
    if not discoveries:
        return ()
    if intent is not LifecycleIntent.QUIT:
        for snapshot in discoveries:
            await snapshot.aclose(intent=intent, policy=policy)
        return ()
    log.info(
        "Exit cleanup requested model_policy=%s provider_policy=%s",
        policy.model_on_exit,
        policy.provider_on_exit,
    )
    services: dict[tuple[str, str], LocalService] = {}
    owned_processes: list[asyncio.subprocess.Process] = []
    for snapshot in discoveries:
        if snapshot._closed:
            continue
        for service in snapshot.services:
            key = (service.id, service.endpoint)
            previous = services.get(key)
            services[key] = replace(
                service,
                started_by_sam=service.started_by_sam or bool(previous and previous.started_by_sam),
            )
        for process in snapshot.owned_processes:
            if not any(process is existing for existing in owned_processes):
                owned_processes.append(process)
    latest = discoveries[-1]
    selected = (
        services.get((latest.selected.id, latest.selected.endpoint)) if latest.selected else None
    )
    merged = Discovery(
        list(services.values()), selected, latest.model, "exit cleanup", owned_processes
    )
    try:
        return await merged.aclose(intent=intent, policy=policy)
    finally:
        for snapshot in discoveries:
            snapshot._closed = True
            snapshot.owned_processes.clear()
            for service in snapshot.services:
                service.started_by_sam = False


def _ids(rows: object, key: str) -> list[str]:
    if not isinstance(rows, list):
        return []
    return sorted(
        {
            row[key]
            for row in rows[:256]
            if isinstance(row, dict)
            and isinstance(row.get(key), str)
            and 0 < len(row[key]) <= 256
            and not any(ord(char) < 32 for char in row[key])
            and row.get("type") not in {"embeddings", "embedding"}
            and "embed" not in row[key].lower()
            and not row[key].startswith("-")
        }
    )


async def probe_service(service: LocalService) -> None:
    service.running = False
    service.models = []
    installed = service.installed_models.copy()
    service.available_models = installed
    service.inventory_source = "unknown"
    transport = HttpxJsonTransport(
        trust_env=False, verify=service.endpoint.startswith("https:"), max_response_bytes=512 * 1024
    )
    token = CancellationToken()
    try:
        async with asyncio.timeout(3):
            if service.id == "ollama":
                body = await transport.request_json(
                    "GET", service.endpoint + "/api/tags", timeout_s=2, cancellation=token
                )
                service.models = _ids(body.get("models"), "name")

                # Ollama tags don't declare embedding capability. Require completion
                # support rather than discovering an embedding-only model as chat.
                async def conversational(name: str) -> bool:
                    try:
                        info = await transport.request_json(
                            "POST",
                            service.endpoint + "/api/show",
                            body={"model": name},
                            timeout_s=1,
                            cancellation=token,
                        )
                        return "completion" in info.get("capabilities", [])
                    except Exception:
                        return False

                names = service.models[:16]
                supported = await asyncio.gather(*(conversational(name) for name in names))
                service.models = [
                    name for name, usable in zip(names, supported, strict=True) if usable
                ]
                service.available_models = service.models.copy()
                service.installed_models = service.models.copy()
            else:
                body = await transport.request_json(
                    "GET", service.endpoint + "/models", timeout_s=2, cancellation=token
                )
                service.models = _ids(body.get("data"), "id")
                if not isinstance(body.get("data"), list):
                    service.detail = "Endpoint returned an incompatible model inventory response"
                    return
                service.inventory_source = "compatible"
                service.available_models = service.models.copy()
                if service.id == "lm-studio":
                    service.installed_models = sorted(set(installed + service.models))
                    service.available_models = service.installed_models.copy()
                    native_base = service.endpoint.removesuffix("/v1")
                    native_v1 = None
                    try:
                        native_v1 = _lm_native_v1(
                            await transport.request_json(
                                "GET",
                                native_base + "/api/v1/models",
                                timeout_s=0.5,
                                cancellation=token,
                            )
                        )
                    except Exception:
                        pass  # Legacy servers expose the v0 schema.
                    if native_v1 is not None:
                        native_installed, native_loaded, native_unloaded = native_v1
                        service.inventory_source = "native_v1"
                        service.installed_models = sorted(set(installed + native_installed))
                        service.available_models = sorted(
                            set(service.installed_models + native_loaded)
                        )
                        service.models = sorted(
                            (set(service.models) - set(native_unloaded)) | set(native_loaded)
                        )
                        service.inventory_status = (
                            "available" if service.available_models else "empty"
                        )
                        service.inventory_retryable = False
                    else:
                        await _probe_lm_native_v0(service, transport, token, native_base)
            service.running = True
            if service.id == "lm-studio" and service.installed_models:
                service.inventory_status = "available"
                service.inventory_retryable = False
            service.detail = (
                "ready"
                if service.models
                else "server running; installed chat model available but not loaded"
                if service.installed_models
                else "LM Studio is running; model inventory is temporarily unavailable"
                if service.id == "lm-studio" and service.inventory_retryable
                else "LM Studio model inventory could not be read; Rescan or check the local CLI"
                if service.id == "lm-studio" and service.inventory_status != "empty"
                else "server running; no conversational model installed"
            )
    except HttpStatusError as error:
        service.detail = (
            "Endpoint answered HTTP 503; model inventory is unavailable. "
            "Check the local provider for readiness, then Rescan."
            if error.status == 503
            else "Endpoint requires authorization; check the local provider configuration"
            if error.status in {401, 403}
            else f"Endpoint rejected the model inventory request (HTTP {error.status})"
        )
    except Exception as error:
        service.detail = f"unreachable ({type(error).__name__})"
    finally:
        await transport.aclose()


async def _probe_lm_native_v0(
    service: LocalService, transport: HttpxJsonTransport, token: CancellationToken, native_base: str
) -> None:
    try:
        native = await transport.request_json(
            "GET",
            native_base + "/api/v0/models",
            timeout_s=1,
            cancellation=token,
        )
        rows = native.get("data")
        if isinstance(rows, list):
            service.inventory_source = "native_v0"
            native_available = _ids(rows, "id")
            service.installed_models = sorted(set(service.installed_models + native_available))
            if native_available:
                service.inventory_status = "available"
                service.inventory_retryable = False
            service.available_models = service.installed_models.copy()
            native_loaded = _ids(
                [row for row in rows if isinstance(row, dict) and row.get("state") == "loaded"],
                "id",
            )
            native_unloaded = _ids(
                [row for row in rows if isinstance(row, dict) and row.get("state") == "not-loaded"],
                "id",
            )
            # Native status can be partial or use a different schema.
            # Apply explicit state per ID; preserve other callable IDs.
            service.models = sorted(
                (set(service.models) - set(native_unloaded)) | set(native_loaded)
            )
    except Exception:
        # Older compatible-only servers advertise callable models in /v1/models.
        pass


async def _local_command(argv: tuple[str, ...], *, timeout_s: float = 20) -> None:
    """Bounded CLI requests; never shell strings or interactive prompts."""
    process = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(timeout_s):
            assert process.stdout is not None
            raw = await process.stdout.read(65_537)
            if len(raw) > 65_536:
                raise RuntimeError("provider CLI output limit")
            if await process.wait() != 0:
                raise RuntimeError("provider CLI failed")
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def stop_owned_service(
    service: LocalService, owned_processes: list[asyncio.subprocess.Process]
) -> CleanupResult:
    if service.id == "lm-studio":
        # A running server on the same port may have been replaced. The CLI
        # targets the currently running server and provides no owned handle.
        return CleanupResult(
            "provider",
            service.id,
            CleanupStatus.SKIPPED,
            "Sam cannot verify LM Studio server ownership; manage it in LM Studio",
        )
    if not service.started_by_sam:
        return CleanupResult(
            "provider", service.id, CleanupStatus.SKIPPED, "Sam has no owned service handle"
        )
    if service.id == "ollama" and owned_processes:
        failed = False
        for process in tuple(owned_processes):
            if process.returncode is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
            try:
                await asyncio.wait_for(process.wait(), 2)
            except TimeoutError:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(process.wait(), 2)
                except TimeoutError:
                    failed = True
        return CleanupResult(
            "provider",
            service.id,
            CleanupStatus.FAILED if failed else CleanupStatus.SUCCEEDED,
            "owned process stop timed out" if failed else "owned process stopped",
        )
    return CleanupResult(
        "provider", service.id, CleanupStatus.UNSUPPORTED, "no owned service handle"
    )


async def bootstrap_service(
    service: LocalService,
    requested: str | None,
    owned: list,
    progress: Callable[[str, str, str], Awaitable[None]] | None = None,
) -> None:
    """Start installed local backends only. No downloads or model eviction."""
    if not service.executable or service.id not in {"ollama", "lm-studio"}:
        return
    try:
        # Service startup remains short; only an explicitly chosen, already
        # installed LM model receives the longer bounded loading window below.
        async with asyncio.timeout(205):
            if not service.running and not service.server_running:
                log.info(
                    "Starting installed %s on %s (bounded wait; no download)",
                    service.id,
                    service.endpoint,
                )
                if service.id == "lm-studio":
                    if Path(service.executable).stem.lower() != "lms":
                        service.detail = "llmster found but lms CLI missing; install/configure lms"
                        return
                    port = urlsplit(service.endpoint).port or 1234
                    await _local_command(
                        (
                            service.executable,
                            "server",
                            "start",
                            "--port",
                            str(port),
                            "--bind",
                            "127.0.0.1",
                        )
                    )
                else:
                    process = await asyncio.create_subprocess_exec(
                        service.executable,
                        "serve",
                        env={**os.environ, "OLLAMA_HOST": service.endpoint},
                        stdin=asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    owned.append(process)
                service.started_by_sam = True
            readiness_attempts = 0
            while not service.running:
                await probe_service(service)
                if not service.running:
                    readiness_attempts += 1
                    if readiness_attempts >= 80:
                        raise TimeoutError("provider service readiness exceeded 20 seconds")
                    await asyncio.sleep(0.25)
            inventory = service.installed_models or service.available_models
            if service.id == "lm-studio" and requested not in service.models and inventory:
                # Never evict a loaded model to satisfy a stale preference.
                model = requested if requested in inventory else None
                if model is None and requested is None and len(inventory) == 1:
                    model = inventory[0]
                if model is None:
                    service.detail = (
                        "server running; several conversational models are installed; "
                        "choose one in configuration"
                    )
                    return
                log.info(
                    "Loading installed %s model %s (separate 180 s model-load phase)",
                    service.id,
                    model,
                )
                if progress is not None:
                    await progress("loading_model", service.id, model)
                await _local_command(
                    (
                        service.executable,
                        "load",
                        model,
                        "--identifier",
                        model,
                        "--context-length",
                        "4096",
                        "--ttl",
                        "600",
                        "--yes",
                    ),
                    timeout_s=180,
                )
                await probe_service(service)
                if model not in service.models:
                    raise RuntimeError("loaded model was not advertised by the serving endpoint")
            if service.started_by_sam:
                service.detail += "; started by Sam" + (
                    "; manage server shutdown in LM Studio" if service.id == "lm-studio" else ""
                )
            else:
                service.detail += "; already running; reused"
    except (OSError, RuntimeError, TimeoutError) as error:
        service.detail = (
            f"local startup/load failed ({type(error).__name__}); "
            "check installed runtime/model; no downloads attempted"
        )
        log.warning("%s: %s", service.id, service.detail)


async def discover_local(
    *,
    provider: str = "auto",
    base_url: str | None = None,
    model: str | None = None,
    compatible_url: str | None = None,
    bootstrap: bool = False,
    preferred: tuple[str, str] | None = None,
    progress: Callable[[str, str, str], Awaitable[None]] | None = None,
) -> Discovery:
    if provider not in {"auto", "ollama", "lm-studio", "openai-compatible"}:
        raise ValueError("unsupported local provider")
    if provider == "openai-compatible" and not base_url:
        raise ValueError("--base-url is required for an explicit compatible provider")
    configured_lm = base_url if provider == "lm-studio" else None
    configured_lm = local_url(configured_lm) if configured_lm else None
    lms = None if configured_lm else find_lms()
    daemon = await lms_status(lms, "daemon") if lms else {}
    server, installed_lm = (
        await asyncio.gather(lms_status(lms, "server"), lms_models(lms))
        if lms and daemon.get("status") == "running"
        else ({}, ModelInventory("unavailable"))
    )
    lm_url = LM_STUDIO_URL
    if server.get("running") is True and type(server.get("port")) is int:
        if 1 <= server["port"] <= 65_535:
            lm_url = f"http://127.0.0.1:{server['port']}/v1"
    configured_ollama = (base_url if provider in {"auto", "ollama"} else None) or os.getenv(
        "OLLAMA_HOST"
    )
    ollama_url = local_url(normalize_ollama_base_url(configured_ollama or DEFAULT_OLLAMA_BASE_URL))
    services = [
        LocalService("ollama", ollama_url, shutil.which("ollama")),
        LocalService(
            "lm-studio",
            configured_lm or lm_url,
            lms,
        ),
    ]
    daemon_status = daemon.get("status")
    services[1].daemon_running = (
        daemon_status == "running"
        if daemon_status in ("running", "not-running", "stopped")
        else None
    )
    services[1].cli_state = (
        "endpoint_only"
        if configured_lm
        else "missing"
        if not lms
        else "daemon_stopped"
        if services[1].daemon_running is False
        else "running"
        if services[1].daemon_running is True
        else "unusable"
    )
    services[1].endpoint_source = (
        "configured"
        if configured_lm
        else "cli"
        if server.get("running") is True and server.get("port") == urlsplit(lm_url).port
        else "default"
    )
    services[1].server_running = server.get("running") if server else None
    services[1].installed_models = list(installed_lm.models)
    services[1].available_models = list(installed_lm.models)
    services[1].inventory_status = installed_lm.status
    services[1].inventory_retryable = installed_lm.retryable
    if ollama_url != DEFAULT_OLLAMA_BASE_URL:
        services.insert(1, LocalService("ollama", DEFAULT_OLLAMA_BASE_URL, shutil.which("ollama")))
    if provider == "openai-compatible":
        services.append(LocalService("openai-compatible", local_url(base_url)))
    elif compatible_url:
        services.append(LocalService("openai-compatible", local_url(compatible_url)))
    await asyncio.gather(*(probe_service(service) for service in services))
    for service in services:
        if not service.running and not service.executable and service.id == "ollama":
            service.detail += "; CLI not found; start external service or install runtime"
    lm = next(service for service in services if service.id == "lm-studio")
    # Only retry inventory requests against an observed running daemon or API.
    lm.inventory_retryable = lm.inventory_retryable and (
        lm.inventory_status == "timeout"
        or bool(lm.running or lm.daemon_running or lm.server_running)
    )
    log.info(
        "lm_inventory status=%s endpoint_ready=%s installed_count=%d",
        lm.inventory_status,
        lm.running,
        len(lm.installed_models),
    )
    if not lm.running:
        recovery = {
            "endpoint_only": "Check the configured endpoint and local server setting.",
            "missing": "LM Studio CLI not found in a supported install location. "
            "Start the local server or configure its endpoint.",
            "daemon_stopped": "LM Studio CLI reports the daemon is stopped. "
            "Start the desired local server manually and Rescan.",
            "unusable": "LM Studio CLI did not confirm installation readiness. "
            "Start the desired local server manually or configure its endpoint.",
            "running": "LM Studio daemon is running. Check its local server and port, then Rescan.",
        }
        lm.detail += "; " + recovery[lm.cli_state]
    explicit_provider = provider != "auto" or base_url is not None
    owned: list[asyncio.subprocess.Process] = []
    order = services.copy()
    if preferred and not explicit_provider:
        order.sort(key=lambda service: service.id != preferred[0])
    desired: tuple[str, str] | None = None
    if model:
        targets = [item for item in order if provider == "auto" or item.id == provider]
        target = next(
            (
                item
                for item in targets
                if model in set(item.models + item.installed_models + item.available_models)
            ),
            None,
        )
        if target:
            desired = (target.id, model)
        elif provider in {"lm-studio", "openai-compatible"}:
            desired = (provider, model)  # Preserve intent, never claim availability.
    elif preferred and not explicit_provider:
        target = next((item for item in services if item.id == preferred[0]), None)
        if target and (
            preferred[1] in set(target.models + target.installed_models + target.available_models)
            or target.inventory_retryable
        ):
            desired = preferred
    candidates = sorted(
        {
            (service.id, candidate)
            for service in services
            if not explicit_provider or service.id == provider
            for candidate in (
                service.installed_models or service.available_models or service.models
            )
            if not model or candidate == model
        }
    )
    if desired is None:
        if len(candidates) == 1:
            desired = candidates[0]
    if bootstrap and desired:
        try:
            for service in order:
                if service.id != desired[0]:
                    continue
                if desired[1] not in set(
                    service.models + service.installed_models + service.available_models
                ):
                    continue
                if not service.running or desired[1] not in service.models:
                    if service.id == "lm-studio" and not (
                        model
                        and service.running
                        and service.server_running
                        and service.endpoint_source == "cli"
                        and service.cli_state == "running"
                    ):
                        continue
                    if progress is None:
                        await bootstrap_service(service, desired[1], owned)
                    else:
                        await bootstrap_service(service, desired[1], owned, progress)
                if service.running and desired[1] in service.models:
                    break
        except BaseException:
            await Discovery([], None, None, "cancelled", owned).aclose()
            raise
    eligible = [
        service
        for service in order
        if desired and service.id == desired[0] and service.running and desired[1] in service.models
    ]
    selected = eligible[0] if eligible else None
    reason = (
        (
            "explicit configuration"
            if explicit_provider or model
            else "last successful local provider/model"
            if preferred and desired == preferred
            else "sole installed local conversational model"
        )
        if selected
        else (
            "Several local conversational models are installed; choose one"
            if len(candidates) > 1 and not desired
            else "No usable local chat model. " + "; ".join(f"{s.id}: {s.detail}" for s in services)
        )
    )
    if selected:
        reason += "; " + (
            "started by Sam" if selected.started_by_sam else "already running; reused"
        )
    elif provider == "lm-studio" and model:
        if not lm.running:
            reason = lm.detail
        elif model in lm.installed_models:
            reason = (
                "The requested LM Studio model is installed but not loaded. "
                "Load it locally, then Rescan."
            )
        elif lm.inventory_source in {"native_v0", "native_v1"}:
            reason = "The requested LM Studio model or alias is missing from the local inventory."
        else:
            reason = "LM Studio did not advertise the requested alias. Check it, then Rescan."
    elif provider == "openai-compatible":
        compatible = next(service for service in services if service.id == provider)
        if model and compatible.running and model not in compatible.models:
            reason = (
                "The local endpoint does not advertise the requested alias. Check it, then Rescan."
            )
        elif len(candidates) <= 1 or desired:
            reason = compatible.detail
    chosen = desired[1] if desired and selected else None
    return Discovery(
        services,
        selected,
        chosen if selected else None,
        reason,
        owned,
        desired[0] if desired and not selected else None,
        desired[1] if desired and not selected else None,
    )


def provider_for(service: LocalService) -> LLMProvider:
    if service.id == "ollama":
        return OllamaProvider(base_url=service.endpoint)
    return OpenAICompatibleProvider(
        provider_id=service.id,
        base_url=service.endpoint,
        data_boundary=DataBoundary.LOCAL,
        transport=HttpxJsonTransport(trust_env=False, verify=service.endpoint.startswith("https:")),
    )
