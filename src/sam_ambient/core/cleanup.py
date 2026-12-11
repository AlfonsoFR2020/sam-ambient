"""Observed cleanup outcomes; revocation is not evidence of resource retirement."""

from dataclasses import dataclass
from enum import StrEnum


class CleanupState(StrEnum):
    COMPLETED = "completed"
    PENDING_QUARANTINED = "pending_quarantined"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class CleanupOutcome:
    operation_id: str
    state: CleanupState
    native_exited: bool | None
    pipe_closed: bool | None
    tasks_completed: bool
    resources_released: bool
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ShutdownOutcome:
    operation_id: str
    state: CleanupState
    pending_components: tuple[str, ...] = ()
    failed_components: tuple[str, ...] = ()
    tts: CleanupOutcome | None = None

    @property
    def requires_live_loop(self) -> bool:
        return bool(self.pending_components)
