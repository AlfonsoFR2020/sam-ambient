"""Readiness contract for an independently owned llama.cpp acceptance server.

The caller owns process creation, loopback transport and the enclosing watchdog.
Neither this module nor Sam's generic provider adapter starts or restarts a server.
"""

from __future__ import annotations

import json
import math
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from pathlib import Path

import httpx


class Milestone(IntEnum):
    NONE = 0
    MODEL_LOADING = 1
    SLOTS_INITIALIZED = 2
    MODEL_LOADED = 3
    LISTENING_LOGGED = 4


_MARKERS = (
    (Milestone.MODEL_LOADING, "load_model: loading model"),
    (Milestone.SLOTS_INITIALIZED, "load_model: initializing, n_slots"),
    (Milestone.MODEL_LOADED, "server_run_i: model loaded"),
    (Milestone.LISTENING_LOGGED, "server_on_li: listening on"),
)


def log_milestone(path: Path) -> Milestone:
    """Read at most 16 KiB of the current attempt's privately owned log."""
    try:
        with path.open("rb") as stream:
            end = stream.seek(0, 2)
            stream.seek(max(0, end - 16_384))
            tail = stream.read(16_384).decode(errors="replace")
    except FileNotFoundError:
        return Milestone.NONE
    return max(
        (stage for stage, marker in _MARKERS if marker in tail),
        default=Milestone.NONE,
    )


@dataclass(frozen=True)
class Policy:
    initial_s: float = 20.0
    progress_s: float = 12.0
    hard_s: float = 45.0
    poll_s: float = 0.2
    request_s: float = 0.6

    def __post_init__(self) -> None:
        values = (self.initial_s, self.progress_s, self.hard_s, self.poll_s, self.request_s)
        if not all(math.isfinite(v) and v > 0 for v in values) or self.initial_s > self.hard_s:
            raise ValueError("Invalid llama readiness deadlines")


DEFAULT_POLICY = Policy()


@dataclass(frozen=True)
class Reply:
    status: int
    body: object = None


@dataclass(frozen=True)
class Readiness:
    outcome: str
    timeline: tuple[tuple[str, float], ...]
    provider_status: int | None
    exit_code: int | None = None
    health_status: int | None = None
    inventory_status: int | None = None
    elapsed_s: float = 0.0
    last_phase: str = "process"
    first_unavailable_s: float | None = None


def wait_for_llama(
    alias: str,
    *,
    poll: Callable[[], int | None],
    get: Callable[[str, float], Reply | None],
    milestone: Callable[[], Milestone],
    policy: Policy = DEFAULT_POLICY,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    cancelled: Callable[[], bool] = lambda: False,
) -> Readiness:
    """Require native health and the exact OpenAI model alias.

    The injected GET returns None for a transport failure and preserves HTTP
    status even when the body is absent or malformed. The caller caps transport
    requests by the supplied remaining budget and owns the hard watchdog.
    """
    if not alias:
        raise ValueError("Expected a configured model alias")
    start = clock()
    hard = start + policy.hard_s
    deadline = start + policy.initial_s
    progress = Milestone.NONE
    timeline: list[tuple[str, float]] = []
    seen: set[str] = set()
    status: int | None = None
    health_status: int | None = None
    inventory_status: int | None = None
    first_unavailable_s: float | None = None
    alias_mismatch = False

    def record(stage: str, *, advances: bool = False) -> None:
        nonlocal deadline
        if stage not in seen:
            now = clock()
            seen.add(stage)
            timeline.append((stage, now - start))
            if advances:
                deadline = min(hard, max(deadline, now + policy.progress_s))

    def result(outcome: str, code: int | None = None) -> Readiness:
        phase = (
            "ready"
            if "model_ready" in seen
            else "inventory"
            if "health_ok" in seen
            else "initialization"
            if progress != Milestone.NONE
            else "http"
            if "http_bound" in seen
            else "process"
        )
        return Readiness(
            outcome,
            tuple(timeline),
            status,
            code,
            health_status,
            inventory_status,
            clock() - start,
            phase,
            first_unavailable_s,
        )

    def interrupted() -> Readiness | None:
        if cancelled():
            return result("cancelled")
        code = poll()
        return result("process_exited", code) if code is not None else None

    def probe(path: str) -> Reply | None:
        allowance = min(policy.request_s, deadline - clock())
        return get(path, allowance) if allowance > 0 else None

    while clock() < deadline:
        if stopped := interrupted():
            return stopped
        record("process_alive")
        latest = milestone()
        if latest > progress:
            progress = latest
            record(latest.name.lower(), advances=True)
        health = probe("/health")
        if health is not None:
            status = health_status = health.status
            if health.status == 503 and first_unavailable_s is None:
                first_unavailable_s = clock() - start
        if stopped := interrupted():
            return stopped
        if clock() >= deadline:
            break
        if health is not None:
            record("http_bound")
            if health.status == 200:
                if not isinstance(health.body, dict) or health.body.get("status") != "ok":
                    return result("unexpected_health_payload")
                record("health_ok", advances=True)
                inventory = probe("/v1/models")
                if inventory is not None:
                    status = inventory_status = inventory.status
                if stopped := interrupted():
                    return stopped
                if clock() >= deadline:
                    break
                if inventory is not None:
                    if inventory.status == 200:
                        rows = (
                            inventory.body.get("data") if isinstance(inventory.body, dict) else None
                        )
                        if not isinstance(rows, list):
                            return result("unexpected_inventory_payload")
                        ids = {
                            row["id"]
                            for row in rows
                            if isinstance(row, dict)
                            and isinstance(row.get("id"), str)
                            and row["id"]
                        }
                        if alias in ids:
                            record("model_ready")
                            return result("ready")
                        alias_mismatch = bool(ids)
                    elif inventory.status not in {429, 503}:
                        return result("inventory_probe_rejected")
            elif health.status not in {429, 503}:
                return result("health_probe_rejected")
        remaining = deadline - clock()
        if remaining > 0:
            sleep(min(policy.poll_s, remaining))
    if stopped := interrupted():
        return stopped
    if "health_ok" in seen:
        return result("alias_mismatch" if alias_mismatch else "exact_model_unconfirmed")
    if progress >= Milestone.MODEL_LOADED:
        return result("model_loaded_health_unconfirmed")
    if progress != Milestone.NONE:
        return result("loading_progress_expired")
    if "http_bound" in seen:
        return result("http_service_unavailable")
    return result("listener_unconfirmed")


def probe_owned_loopback(
    *,
    port: int,
    alias: str,
    log: Path,
    poll: Callable[[], int | None],
    policy: Policy = DEFAULT_POLICY,
    cancelled: Callable[[], bool] = lambda: False,
) -> Readiness:
    """Probe the caller-owned native loopback endpoint without proxy or redirects."""
    if not 1 <= port <= 65535:
        raise ValueError("Invalid loopback port")
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}", trust_env=False, follow_redirects=False, verify=False
    ) as client:

        def get(path: str, budget: float) -> Reply | None:
            try:
                deadline = time.monotonic() + budget
                with client.stream("GET", path, timeout=budget) as response:
                    if response.status_code != 200:
                        return Reply(response.status_code)
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        if cancelled() or time.monotonic() >= deadline:
                            return None
                        if len(body) + len(chunk) > 512 * 1024:
                            return Reply(response.status_code)
                        body.extend(chunk)
                    try:
                        return Reply(response.status_code, json.loads(body))
                    except (ValueError, UnicodeDecodeError):
                        return Reply(response.status_code)
            except httpx.TransportError:
                return None

        return wait_for_llama(
            alias,
            poll=poll,
            get=get,
            milestone=lambda: log_milestone(log),
            policy=policy,
            cancelled=cancelled,
        )


class Retirement(StrEnum):
    NOT_OWNED = "not_owned"
    EXITED = "exited"
    TERMINATED = "terminated"
    CONTAINMENT_REQUIRED = "containment_required"


@dataclass(frozen=True)
class RetirementObservation:
    elapsed_s: float
    exit_code: int | None
    endpoint_listening: bool | None
    complete: bool


def observe_retirement(
    *,
    poll: Callable[[], int | None],
    endpoint_listening: Callable[[], bool | None],
    window_s: float,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> RetirementObservation:
    """Record a separate, read-only follow-up after the owned cleanup deadline."""
    if not math.isfinite(window_s) or window_s <= 0:
        raise ValueError("Retirement observation requires a bounded window")
    start = clock()
    deadline = start + window_s
    while True:
        exit_code = poll()
        listening = endpoint_listening()
        now = clock()
        complete = exit_code is not None and listening is False
        if complete or now >= deadline:
            return RetirementObservation(now - start, exit_code, listening, complete)
        sleep(min(0.1, deadline - now))


def retire_owned(
    *,
    poll: Callable[[], int | None],
    terminate: Callable[[], None],
    wait: Callable[..., int],
    timeout_s: float = 6.0,
    owned: bool = True,
) -> Retirement:
    """Report the owned process state and leave whole-job cleanup to its caller."""
    if not owned:
        return Retirement.NOT_OWNED
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("Termination requires a bounded timeout")
    if poll() is not None:
        return Retirement.EXITED
    try:
        terminate()
    except OSError:
        return Retirement.EXITED if poll() is not None else Retirement.CONTAINMENT_REQUIRED
    try:
        wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return Retirement.EXITED if poll() is not None else Retirement.CONTAINMENT_REQUIRED
    return Retirement.TERMINATED
