"""Fixed Console command preview with no process or file-content access."""

from __future__ import annotations

import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sam_ambient.core.tools.agency import CapabilityKind
from sam_ambient.core.tools.filesystem import AuthorizedPaths
from sam_ambient.core.tools.models import (
    RiskClass,
    SideEffect,
    ToolDescriptor,
    ToolError,
    ToolResult,
)
from sam_ambient.core.turns import CancellationToken

GIT_STATUS_PREVIEW_ARGV = (
    "git",
    "--no-optional-locks",
    "-c",
    "core.fsmonitor=false",
    "status",
    "--porcelain=v1",
    "--untracked-files=no",
)


@dataclass(frozen=True, slots=True)
class ConsoleWorkspaceIdentity:
    cwd: Path
    entries: tuple[tuple[int, int], ...]

    @classmethod
    def capture(cls, paths: AuthorizedPaths) -> ConsoleWorkspaceIdentity:
        cwd = paths.root("workspace").path
        return cls(cwd, cls._entries(cwd))

    @staticmethod
    def _entries(cwd: Path) -> tuple[tuple[int, int], ...]:
        identities = []
        try:
            for path in (*reversed(cwd.parents), cwd):
                info = path.stat(follow_symlinks=False)
                if (
                    not stat.S_ISDIR(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or info.st_ino == 0
                ):
                    raise ToolError("Console workspace contains an unsupported path component")
                identities.append((info.st_dev, info.st_ino))
        except OSError as error:
            raise ToolError("Console workspace identity is unavailable") from error
        return tuple(identities)

    def is_current(self) -> bool:
        try:
            return self.entries == self._entries(self.cwd)
        except ToolError:
            return False


class GitStatusPreviewTool:
    """Exercise owner review with a sample of tracked-file status."""

    descriptor = ToolDescriptor(
        id=CapabilityKind.CONSOLE_GIT_STATUS_PREVIEW,
        description="Simulate checking tracked file changes in the authorized workspace.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        result_schema={"type": "object"},
        risk=RiskClass.READ_ONLY,
        platforms=("windows", "linux", "darwin"),
        requires_confirmation=True,
        supports_cancellation=True,
        timeout_s=2.0,
        side_effect=SideEffect.NONE,
        owner_only=True,
    )

    def __init__(self, paths: AuthorizedPaths) -> None:
        self.paths = paths

    async def execute(
        self, _arguments: Mapping[str, Any], cancellation: CancellationToken
    ) -> ToolResult:
        cancellation.raise_if_cancelled()
        # The workspace is selected by trusted launch, with no path or argv from the request.
        self.paths.root("workspace")
        return ToolResult(
            {
                "mode": "simulation",
                "operation": "git_tracked_status",
                "process_started": False,
                "workspace_inspected": False,
                "example_changes": [{"path": "example.txt", "status": "modified"}],
            }
        )
