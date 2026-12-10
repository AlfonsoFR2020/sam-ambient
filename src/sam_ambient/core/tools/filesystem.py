"""Authorized-root, bounded filesystem capabilities."""

from __future__ import annotations

import asyncio
import codecs
import fnmatch
import hmac
import json
import os
import re
import secrets
import stat
import tempfile
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from difflib import unified_diff
from itertools import islice
from pathlib import Path, PurePath
from threading import Event
from time import monotonic
from typing import Any

from sam_ambient.core.tools.models import (
    RiskClass,
    SideEffect,
    ToolDescriptor,
    ToolError,
    ToolResult,
)
from sam_ambient.core.tools.workspace_read import (
    PathAuthorizationError as PathAuthorizationError,
)
from sam_ambient.core.tools.workspace_read import WorkspaceReadPath, is_link
from sam_ambient.core.turns import CancellationToken

_PLATFORMS = ("linux", "windows", "darwin")
_OBJECT_RESULT = {"type": "object"}
_SEARCH_FILE_BYTES = 1_048_576
_SEARCH_RESULT_BYTES = 15_000
_SEARCH_WORK_SECONDS = 4.0
_MAX_READ_DEPTH = 64
_TOTAL_SCAN_ENTRIES = 12_000
_OBSERVATION = {"type": "string", "pattern": "^[0-9a-f]{64}$", "maxLength": 64}
_COMPARE_MAX_LINES = 40
_COMPARE_MAX_BYTES = 2048
_COMPARE_RESULT_BYTES = 12_000
_COMPARE_MAX_PATH = 320
_COMPARE_SIDE = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "minLength": 1, "maxLength": _COMPARE_MAX_PATH},
        "token": _OBSERVATION,
        "start_line": {"type": "integer", "minimum": 1, "maximum": 1_048_576},
        "max_lines": {"type": "integer", "minimum": 1, "maximum": _COMPARE_MAX_LINES},
        "max_bytes": {"type": "integer", "minimum": 1, "maximum": _COMPARE_MAX_BYTES},
    },
    "required": ["path", "token", "start_line", "max_lines", "max_bytes"],
    "additionalProperties": False,
}
_WINDOWS_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
    | {f"{prefix}{index}" for prefix in ("COM", "LPT") for index in "¹²³"}
)


@dataclass(frozen=True, slots=True)
class AuthorizedRoot:
    id: str
    path: Path
    readable: bool = True
    writable: bool = False


class AuthorizedPaths:
    def __init__(self, roots: tuple[AuthorizedRoot, ...]) -> None:
        if not roots:
            raise ValueError("at least one filesystem root must be configured")
        self._roots: dict[str, AuthorizedRoot] = {}
        self._read_paths: dict[str, WorkspaceReadPath] = {}
        self._observation_key = secrets.token_bytes(32)
        for root in roots:
            if not root.id.strip() or root.id in self._roots:
                raise ValueError("filesystem root ids must be unique and non-blank")
            canonical = root.path.resolve(strict=True)
            if not canonical.is_dir():
                raise ValueError(f"filesystem root is not a directory: {canonical}")
            self._roots[root.id] = AuthorizedRoot(
                root.id,
                canonical,
                readable=root.readable,
                writable=root.writable,
            )
            if root.readable:
                try:
                    self._read_paths[root.id] = WorkspaceReadPath(canonical)
                except (OSError, PathAuthorizationError):
                    # The runtime remains usable when a configured root cannot be safely pinned.
                    pass

    def root(self, root_id: str, *, write: bool = False) -> AuthorizedRoot:
        try:
            root = self._roots[root_id]
        except KeyError as error:
            raise PathAuthorizationError(f"unauthorized filesystem root: {root_id}") from error
        if write and not root.writable:
            raise PathAuthorizationError(f"filesystem root is not writable: {root_id}")
        if not write and not root.readable:
            raise PathAuthorizationError(f"filesystem root is not readable: {root_id}")
        return root

    def resolve(
        self,
        root_id: str,
        relative_path: str,
        *,
        write: bool = False,
        must_exist: bool = True,
    ) -> Path:
        root = self.root(root_id, write=write)
        candidate_path = Path(*_relative_parts(relative_path))
        try:
            candidate = (root.path / candidate_path).resolve(strict=must_exist)
        except (FileNotFoundError, OSError) as error:
            raise ToolError(f"filesystem path is unavailable: {relative_path}") from error
        if not candidate.is_relative_to(root.path):
            raise PathAuthorizationError("filesystem path escapes its authorized root")
        return candidate

    def relative(self, root_id: str, path: Path) -> str:
        root = self.root(root_id)
        return path.relative_to(root.path).as_posix() or "."

    def read_path(self, root_id: str) -> WorkspaceReadPath:
        self.root(root_id)
        try:
            return self._read_paths[root_id]
        except KeyError as error:
            raise PathAuthorizationError("workspace directory identity is unavailable") from error

    def observation(self, root: str, path: tuple[str, ...], info: os.stat_result) -> str:
        version = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        payload = json.dumps((root, path, version), ensure_ascii=True).encode("ascii")
        return hmac.digest(self._observation_key, payload, "sha256").hex()

    def require_observation(
        self, root: str, path: tuple[str, ...], info: os.stat_result, expected: str | None
    ) -> None:
        if expected is not None and not hmac.compare_digest(
            expected, self.observation(root, path, info)
        ):
            raise ToolError("Search observation is stale; search again before inspecting this file")

    def comparison_token(self, version: str, bounds: dict[str, int]) -> str:
        payload = json.dumps(("workspace compare", version, bounds), sort_keys=True).encode("ascii")
        return hmac.digest(self._observation_key, payload, "sha256").hex()

    def require_current_read(self, path: str, receipt: Mapping[str, int | str]) -> None:
        parts = _relative_parts(path)
        with self.read_path("workspace").file(parts) as (_, info):
            version = self.observation("workspace", parts, info)
            bounds = {key: int(receipt[key]) for key in ("start_line", "max_lines", "max_bytes")}
            if not hmac.compare_digest(
                str(receipt["token"]), self.comparison_token(version, bounds)
            ):
                raise ToolError(
                    "A selected excerpt changed. Read it again before requesting suggestions."
                )

    def owner_comparison_token(self, token: str, scope: str) -> str:
        payload = json.dumps(("owner comparison", token, scope)).encode("ascii")
        return hmac.digest(self._observation_key, payload, "sha256").hex()


def _relative_parts(relative_path: str) -> tuple[str, ...]:
    raw = relative_path or "."
    if "\x00" in raw:
        raise PathAuthorizationError("NUL bytes are not accepted in filesystem paths")
    path = PurePath(raw)
    if path.anchor:
        raise PathAuthorizationError("absolute filesystem paths are not accepted")
    if os.name == "nt":
        _validate_windows_relative_path(raw)
    if ".." in path.parts:
        raise PathAuthorizationError("parent traversal is not accepted")
    return path.parts


def _relative_name(parts: tuple[str, ...]) -> str:
    return "/".join(parts) or "."


async def _workspace_job(
    job: Callable[[Callable[[], None]], ToolResult], cancellation: CancellationToken
) -> ToolResult:
    cancellation.raise_if_cancelled()
    retired = Event()

    def check() -> None:
        if retired.is_set():
            raise asyncio.CancelledError
        cancellation.raise_if_cancelled()

    try:
        result = await asyncio.to_thread(job, check)
        cancellation.raise_if_cancelled()
        return result
    finally:
        retired.set()


def _target(
    paths: AuthorizedPaths, arguments: Mapping[str, Any]
) -> tuple[str, WorkspaceReadPath, tuple[str, ...]]:
    root_id = str(arguments["root"])
    parts = _relative_parts(str(arguments.get("path", ".")))
    if len(parts) > _MAX_READ_DEPTH:
        raise PathAuthorizationError("filesystem path exceeds the workspace depth limit")
    return root_id, paths.read_path(root_id), parts


def _entry_metadata(path: tuple[str, ...], info: os.stat_result) -> dict[str, Any]:
    directory = stat.S_ISDIR(info.st_mode)
    return {
        "path": _relative_name(path),
        "kind": "symlink" if is_link(info) else "directory" if directory else "file",
        "size": None if directory else info.st_size,
        "modified_ms": info.st_mtime_ns // 1_000_000,
    }


def _base_schema(extra: dict[str, Any], *, required: tuple[str, ...] = ()) -> dict[str, Any]:
    properties = {
        "root": {"type": "string", "minLength": 1, "maxLength": 64},
        "path": {"type": "string", "maxLength": 4096},
        **extra,
    }
    return {
        "type": "object",
        "properties": properties,
        "required": ["root", *required],
        "additionalProperties": False,
    }


class FilesListTool:
    descriptor = ToolDescriptor(
        id="files.list",
        description="List bounded metadata below an explicitly authorized local root.",
        input_schema=_base_schema(
            {
                "depth": {"type": "integer", "minimum": 0, "maximum": 3},
                "max_entries": {"type": "integer", "minimum": 1, "maximum": 200},
                "include_hidden": {"type": "boolean"},
            }
        ),
        result_schema=_OBJECT_RESULT,
        risk=RiskClass.READ_ONLY,
        platforms=_PLATFORMS,
        requires_confirmation=False,
        supports_cancellation=True,
        timeout_s=3.0,
        side_effect=SideEffect.NONE,
    )

    def __init__(self, paths: AuthorizedPaths, *, per_directory_scan_limit: int = 1_000) -> None:
        if per_directory_scan_limit < 1:
            raise ValueError("directory scan limit must be positive")
        self.paths = paths
        self.per_directory_scan_limit = per_directory_scan_limit

    async def execute(
        self,
        arguments: Mapping[str, Any],
        cancellation: CancellationToken,
    ) -> ToolResult:
        return await _workspace_job(lambda check: self._list(arguments, check), cancellation)

    def _list(self, arguments: Mapping[str, Any], check: Callable[[], None]) -> ToolResult:
        root_id, workspace, target = _target(self.paths, arguments)
        depth = int(arguments.get("depth", 0))
        maximum = int(arguments.get("max_entries", 100))
        include_hidden = bool(arguments.get("include_hidden", False))
        entries: list[dict[str, Any]] = []
        queue = deque(((target, 0),))
        truncated = False
        remaining_entries = _TOTAL_SCAN_ENTRIES
        while queue and len(entries) < maximum and remaining_entries:
            check()
            directory, level = queue.popleft()
            try:
                scanned, scan_truncated, examined = _bounded_scandir(
                    workspace,
                    directory,
                    min(self.per_directory_scan_limit, remaining_entries),
                    include_hidden,
                    check,
                )
            except PathAuthorizationError:
                if directory == target:
                    raise
                truncated = True
                continue
            remaining_entries -= examined
            truncated = truncated or scan_truncated
            for name, info in scanned:
                check()
                if not (is_link(info) or stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    continue
                path = (*directory, name)
                entries.append({"name": name, **_entry_metadata(path, info)})
                if len(entries) >= maximum:
                    truncated = True
                    break
                if stat.S_ISDIR(info.st_mode) and not is_link(info) and level < depth:
                    if len(path) <= _MAX_READ_DEPTH:
                        queue.append((path, level + 1))
                    else:
                        truncated = True
        if queue:
            truncated = True
        with workspace.directory(()):
            check()
        return ToolResult(
            {
                "root": root_id,
                "path": _relative_name(target),
                "entries": entries,
                "hidden_policy": "dot-prefixed names excluded unless include_hidden=true",
            },
            truncated=truncated,
        )


@dataclass(frozen=True, slots=True)
class WorkspaceReadResult(ToolResult):
    # Kept outside ToolResult.data so it cannot reach a model tool message or shared tool trace.
    comparison_observation: dict[str, int | str] | None = None


class FilesReadTool:
    descriptor = ToolDescriptor(
        id="files.read",
        description="Read bounded text from a file inside an explicitly authorized local root.",
        input_schema=_base_schema(
            {
                "max_bytes": {"type": "integer", "minimum": 1, "maximum": 262_144},
                "max_lines": {"type": "integer", "minimum": 1, "maximum": 2_000},
                "start_line": {"type": "integer", "minimum": 1, "maximum": 1_048_576},
                "observation": _OBSERVATION,
            }
        ),
        result_schema=_OBJECT_RESULT,
        risk=RiskClass.READ_ONLY,
        platforms=_PLATFORMS,
        requires_confirmation=False,
        supports_cancellation=True,
        timeout_s=3.0,
        side_effect=SideEffect.NONE,
    )

    def __init__(self, paths: AuthorizedPaths) -> None:
        self.paths = paths

    async def execute(
        self,
        arguments: Mapping[str, Any],
        cancellation: CancellationToken,
    ) -> ToolResult:
        return await _workspace_job(lambda check: self._read(arguments, check), cancellation)

    def _read(
        self,
        arguments: Mapping[str, Any],
        check: Callable[[], None],
        *,
        comparison_token: str | None = None,
        comparison_scope: str = "",
    ) -> ToolResult:
        root_id, workspace, target = _target(self.paths, arguments)
        maximum_bytes = int(arguments.get("max_bytes", 64 * 1024))
        maximum_lines = int(arguments.get("max_lines", 500))
        start_line = int(arguments.get("start_line", 1))
        if comparison_token is not None and (
            not 1 <= maximum_bytes <= _COMPARE_MAX_BYTES
            or not 1 <= maximum_lines <= _COMPARE_MAX_LINES
            or not 1 <= start_line <= 1_048_576
            or not re.fullmatch(r"[0-9a-f]{64}", comparison_token)
        ):
            raise ToolError("Comparison excerpt bounds or token are invalid")
        # Search only reports lines in files up to 1 MiB. A ranged read can locate those
        # lines within the same ceiling while keeping the returned text independently bounded.
        sample_limit = maximum_bytes if start_line == 1 else _SEARCH_FILE_BYTES
        with workspace.file(target) as (file, info):
            check()
            observed = self.paths.observation(root_id, target, info)
            self.paths.require_observation(root_id, target, info, arguments.get("observation"))
            bounds = {
                "start_line": start_line,
                "max_lines": min(maximum_lines, _COMPARE_MAX_LINES),
                "max_bytes": min(maximum_bytes, _COMPARE_MAX_BYTES),
            }
            token = self.paths.comparison_token(observed, bounds)
            if comparison_token is not None:
                scoped = self.paths.owner_comparison_token(token, comparison_scope)
                if not hmac.compare_digest(comparison_token, scoped):
                    raise ToolError("Comparison observation is stale; read both excerpts again")
            raw = file.read(sample_limit + 1)
            if (
                os.name != "nt"
                and self.paths.observation(root_id, target, os.fstat(file.fileno())) != observed
            ):
                raise ToolError("File changed during the read; read the excerpt again")
        check()
        byte_truncated = len(raw) > sample_limit
        raw = raw[:sample_limit]
        decoded = _decode_text(raw, partial=byte_truncated)
        base = {
            "root": root_id,
            "path": _relative_name(target),
            "file_size": info.st_size,
            "bytes_sampled": len(raw),
        }
        if decoded is None:
            return ToolResult(
                {**base, "binary": True, "content": None},
                truncated=byte_truncated,
            )
        content, encoding = decoded
        lines = content.splitlines(keepends=True)
        end_line = start_line - 1 + maximum_lines
        line_truncated = len(lines) > end_line
        selected = lines[start_line - 1 : end_line]
        content = "".join(selected)
        if start_line != 1:
            encoded = content.encode("utf-8")
            byte_truncated = byte_truncated or len(encoded) > maximum_bytes
            content = encoded[:maximum_bytes].decode("utf-8", errors="ignore")
        check()
        path = base["path"]
        comparable = (
            root_id == "workspace"
            and comparison_token is None
            and len(path) <= _COMPARE_MAX_PATH
            and path.isprintable()
        )
        return WorkspaceReadResult(
            {
                **base,
                "binary": False,
                "encoding": encoding,
                "content": content,
                **({"start_line": start_line} if "start_line" in arguments else {}),
                "lines_returned": len(content.splitlines()),
            },
            truncated=byte_truncated or line_truncated,
            comparison_observation={**bounds, "token": token} if comparable else None,
        )


class FilesCompareTool:
    descriptor = ToolDescriptor(
        id="files.compare",
        description="Compare two bounded, current workspace excerpts selected by the owner.",
        input_schema={
            "type": "object",
            "properties": {"left": _COMPARE_SIDE, "right": _COMPARE_SIDE},
            "required": ["left", "right"],
            "additionalProperties": False,
        },
        result_schema=_OBJECT_RESULT,
        risk=RiskClass.READ_ONLY,
        platforms=_PLATFORMS,
        requires_confirmation=False,
        supports_cancellation=True,
        timeout_s=3.0,
        side_effect=SideEffect.NONE,
        owner_only=True,
    )

    def __init__(
        self, paths: AuthorizedPaths, owner_scope: Callable[[CancellationToken], str | None]
    ) -> None:
        self.paths = paths
        self._owner_scope = owner_scope
        self._reader = FilesReadTool(paths)

    async def execute(
        self, arguments: Mapping[str, Any], cancellation: CancellationToken
    ) -> ToolResult:
        scope = self._owner_scope(cancellation)
        if scope is None:
            raise ToolError("Comparison requires a current authenticated owner action")
        return await _workspace_job(
            lambda check: self._compare(arguments, check, scope), cancellation
        )

    def _compare(
        self, arguments: Mapping[str, Any], check: Callable[[], None], scope: str
    ) -> ToolResult:
        reports: dict[str, Any] = {}
        excerpts: list[list[str]] = []
        observed = []
        limited = False
        for side in ("left", "right"):
            check()
            receipt = arguments[side]
            bounds = {field: receipt[field] for field in ("start_line", "max_lines", "max_bytes")}
            path, token = receipt["path"], receipt["token"]
            candidate = {"root": "workspace", "path": path, **bounds}
            sample = self._reader._read(
                candidate, check, comparison_token=token, comparison_scope=scope
            )
            content = sample.data.get("content")
            if not isinstance(content, str):
                raise ToolError("Comparison requires two readable text excerpts")
            lines = content.splitlines()
            excerpts.append(lines)
            limited |= sample.truncated
            reports[side] = {"path": path, "start_line": bounds["start_line"], "lines": len(lines)}
            observed.append((_relative_parts(path), bounds, token))

        reports.update(root="workspace", equal=excerpts[0] == excerpts[1], diff="")
        used = len(json.dumps(reports).encode("utf-8"))
        rows = []
        for line in unified_diff(
            *excerpts, fromfile="first excerpt", tofile="second excerpt", n=2, lineterm=""
        ):
            check()
            row = f"{line}\n"
            size = len(json.dumps(row).encode("utf-8")) - 2
            if used + size > _COMPARE_RESULT_BYTES:
                limited = True
                break
            rows.append(row)
            used += size
        reports["diff"] = "".join(rows)

        # A first file can change while the other one is being sampled.
        workspace = self.paths.read_path("workspace")
        for target, bounds, token in observed:
            check()
            version = self.paths.observation("workspace", target, workspace.metadata(target))
            expected = self.paths.owner_comparison_token(
                self.paths.comparison_token(version, bounds), scope
            )
            if not hmac.compare_digest(token, expected):
                raise ToolError("Comparison observation is stale; read both excerpts again")
        return ToolResult(reports, truncated=limited)


class FilesStatTool:
    descriptor = ToolDescriptor(
        id="files.stat",
        description="Inspect file or directory metadata inside the authorized workspace.",
        input_schema=_base_schema({"observation": _OBSERVATION}),
        result_schema=_OBJECT_RESULT,
        risk=RiskClass.READ_ONLY,
        platforms=_PLATFORMS,
        requires_confirmation=False,
        supports_cancellation=True,
        timeout_s=3.0,
        side_effect=SideEffect.NONE,
        owner_only=True,
    )

    def __init__(self, paths: AuthorizedPaths) -> None:
        self.paths = paths

    async def execute(
        self, arguments: Mapping[str, Any], cancellation: CancellationToken
    ) -> ToolResult:
        def inspect(check: Callable[[], None]) -> ToolResult:
            root, workspace, target = _target(self.paths, arguments)
            check()
            info = workspace.metadata(target)
            self.paths.require_observation(root, target, info, arguments.get("observation"))
            return ToolResult({"root": root, **_entry_metadata(target, info)})

        return await _workspace_job(inspect, cancellation)


class FilesWriteTool:
    """Create or atomically replace bounded UTF-8 text inside a writable root."""

    descriptor = ToolDescriptor(
        id="files.write",
        description=(
            "Create or atomically replace one bounded UTF-8 text file inside an explicitly "
            "writable root after owner approval."
        ),
        input_schema=_base_schema(
            {
                "content": {"type": "string", "maxLength": 60_000},
                "overwrite": {"type": "boolean"},
            },
            required=("path", "content"),
        ),
        result_schema=_OBJECT_RESULT,
        risk=RiskClass.REVERSIBLE_WRITE,
        platforms=_PLATFORMS,
        requires_confirmation=True,
        supports_cancellation=False,
        timeout_s=5.0,
        side_effect=SideEffect.LOCAL_STATE,
    )

    def __init__(self, paths: AuthorizedPaths) -> None:
        self.paths = paths

    async def execute(
        self,
        arguments: Mapping[str, Any],
        cancellation: CancellationToken,
    ) -> ToolResult:
        root_id = str(arguments["root"])
        target = self.paths.resolve(
            root_id,
            str(arguments["path"]),
            write=True,
            must_exist=False,
        )
        if not target.parent.is_dir():
            raise ToolError("files.write parent directory does not exist")
        if target.exists() and not target.is_file():
            raise ToolError("files.write target must be a regular file")
        content = str(arguments["content"])
        encoded = content.encode("utf-8")
        if len(encoded) > 64 * 1024:
            raise ToolError("files.write UTF-8 content exceeds 64 KiB")
        cancellation.raise_if_cancelled()
        try:
            created = await asyncio.to_thread(
                _atomic_write_utf8,
                target,
                encoded,
                bool(arguments.get("overwrite", False)),
            )
        except FileExistsError as error:
            raise ToolError("files.write target already exists; set overwrite=true") from error
        except OSError as error:
            raise ToolError("files.write atomic replacement failed") from error
        cancellation.raise_if_cancelled()
        return ToolResult(
            {
                "root": root_id,
                "path": self.paths.relative(root_id, target),
                "bytes_written": len(encoded),
                "created": created,
                "overwritten": not created,
                "encoding": "utf-8",
                "atomic_replace": True,
            }
        )


class FilesSearchTool:
    descriptor = ToolDescriptor(
        id="files.search",
        description="Search bounded text excerpts below an explicitly authorized local root.",
        input_schema=_base_schema(
            {
                "query": {"type": "string", "minLength": 1, "maxLength": 256},
                "glob": {"type": "string", "minLength": 1, "maxLength": 256},
                "case_sensitive": {"type": "boolean"},
                "max_matches": {"type": "integer", "minimum": 1, "maximum": 100},
                "excerpt_chars": {"type": "integer", "minimum": 20, "maximum": 300},
            },
            required=("query",),
        ),
        result_schema=_OBJECT_RESULT,
        risk=RiskClass.READ_ONLY,
        platforms=_PLATFORMS,
        requires_confirmation=False,
        supports_cancellation=True,
        timeout_s=5.0,
        side_effect=SideEffect.NONE,
    )

    def __init__(
        self,
        paths: AuthorizedPaths,
        *,
        max_files: int = 2_000,
        max_file_bytes: int = _SEARCH_FILE_BYTES,
        max_directories: int = 1_000,
        per_directory_scan_limit: int = 1_000,
        max_total_bytes: int = 8 * _SEARCH_FILE_BYTES,
        max_total_entries: int = _TOTAL_SCAN_ENTRIES,
    ) -> None:
        if (
            min(
                max_files,
                max_file_bytes,
                max_directories,
                per_directory_scan_limit,
                max_total_bytes,
                max_total_entries,
            )
            < 1
        ):
            raise ValueError("filesystem search bounds must be positive")
        self.paths = paths
        self.max_files = max_files
        self.max_file_bytes = max_file_bytes
        self.max_directories = max_directories
        self.per_directory_scan_limit = per_directory_scan_limit
        self.max_total_bytes = max_total_bytes
        self.max_total_entries = max_total_entries

    async def execute(
        self,
        arguments: Mapping[str, Any],
        cancellation: CancellationToken,
    ) -> ToolResult:
        return await _workspace_job(lambda check: self._search(arguments, check), cancellation)

    def _search(self, arguments: Mapping[str, Any], check: Callable[[], None]) -> ToolResult:
        root_id, workspace, target = _target(self.paths, arguments)
        query = str(arguments["query"])
        pattern = str(arguments.get("glob", "*"))
        case_sensitive = bool(arguments.get("case_sensitive", False))
        maximum = int(arguments.get("max_matches", 50))
        excerpt_chars = int(arguments.get("excerpt_chars", 160))
        needle = query if case_sensitive else query.casefold()
        matches: list[dict[str, Any]] = []
        match_bytes = len(json.dumps({"path": _relative_name(target), "query": query})) + 384
        files_scanned = 0
        skipped_binary = 0
        skipped_large = 0
        truncated = False
        queue = deque((target,))
        directories_scanned = 0
        bytes_scanned = 0
        remaining_entries = self.max_total_entries
        deadline = monotonic() + _SEARCH_WORK_SECONDS
        stop = False
        while queue and remaining_entries and not stop:
            check()
            if monotonic() >= deadline:
                break
            directory = queue.popleft()
            directories_scanned += 1
            limit = min(self.per_directory_scan_limit, remaining_entries)
            try:
                entries, scan_truncated, scanned = _bounded_scandir(
                    workspace, directory, limit, False, check
                )
            except PathAuthorizationError:
                if directory == target:
                    raise
                truncated = True
                continue
            remaining_entries -= scanned
            truncated = truncated or scan_truncated
            for name, info in entries:
                check()
                if monotonic() >= deadline:
                    stop = True
                    break
                path = (*directory, name)
                if is_link(info):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if (
                        len(path) >= _MAX_READ_DEPTH
                        or directories_scanned + len(queue) >= self.max_directories
                    ):
                        truncated = True
                        continue
                    queue.append(path)
                    continue
                if not stat.S_ISREG(info.st_mode) or not fnmatch.fnmatch(name, pattern):
                    continue
                if files_scanned >= self.max_files:
                    stop = True
                    break
                files_scanned += 1
                try:
                    with workspace.file(path) as (file, current):
                        check()
                        if current.st_size > self.max_file_bytes:
                            skipped_large += 1
                            continue
                        remaining_bytes = self.max_total_bytes - bytes_scanned
                        if current.st_size > remaining_bytes:
                            stop = True
                            break
                        read_limit = min(current.st_size + 1, remaining_bytes)
                        raw = file.read(read_limit)
                        observation = self.paths.observation(root_id, path, current)
                        # Windows pins the file without write sharing during this read.
                        stable = os.name == "nt" or observation == self.paths.observation(
                            root_id, path, os.fstat(file.fileno())
                        )
                except PathAuthorizationError:
                    continue
                bytes_scanned += len(raw)
                if not stable or len(raw) != current.st_size:
                    truncated = True
                    continue
                check()
                decoded = _decode_text(raw)
                if decoded is None:
                    skipped_binary += 1
                    continue
                text, _encoding = decoded
                for line_number, line in enumerate(text.splitlines(), start=1):
                    check()
                    span = _literal_match(line, needle, case_sensitive)
                    if span is None:
                        continue
                    column, length = span
                    match = {
                        "path": _relative_name(path),
                        "line": line_number,
                        "column": column + 1,
                        "excerpt": _excerpt(line, column, length, excerpt_chars),
                        "observation": observation,
                    }
                    match_bytes += len(json.dumps(match)) + 2
                    if match_bytes > _SEARCH_RESULT_BYTES:
                        stop = True
                        break
                    matches.append(match)
                    if len(matches) >= maximum:
                        stop = True
                        break
                if stop:
                    break
        with workspace.directory(()):
            check()
        return ToolResult(
            {
                "root": root_id,
                "path": _relative_name(target),
                "query": query,
                "matches": matches,
                "files_scanned": files_scanned,
                "directories_scanned": directories_scanned,
                "bytes_scanned": bytes_scanned,
                "skipped_binary": skipped_binary,
                "skipped_large": skipped_large,
            },
            truncated=truncated or stop or bool(queue),
        )


def _bounded_scandir(
    workspace: WorkspaceReadPath,
    parts: tuple[str, ...],
    limit: int,
    include_hidden: bool,
    check: Callable[[], None],
) -> tuple[list[tuple[str, os.stat_result]], bool, int]:
    entries = []
    scanned = 0
    with (
        workspace.directory(parts) as (directory, descriptor, _),
        os.scandir(directory if descriptor is None else descriptor) as iterator,
    ):
        for entry in islice(iterator, limit):
            check()
            scanned += 1
            if not include_hidden and entry.name.startswith("."):
                continue
            try:
                if _relative_parts(entry.name) == (entry.name,):
                    entries.append((entry.name, entry.stat(follow_symlinks=False)))
            except (OSError, PathAuthorizationError):
                continue
    entries.sort(key=lambda item: (item[0].casefold(), item[0]))
    return entries, scanned == limit, scanned


def _atomic_write_utf8(target: Path, content: bytes, overwrite: bool) -> bool:
    existed = target.exists()
    if existed and not overwrite:
        raise FileExistsError(target)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".sam-write-",
        suffix=".tmp",
        dir=target.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if overwrite:
            os.replace(temporary, target)
        else:
            os.link(temporary, target)
            temporary.unlink()
        return not existed
    finally:
        temporary.unlink(missing_ok=True)


def _validate_windows_relative_path(raw: str) -> None:
    if any(ord(character) < 32 for character in raw):
        raise PathAuthorizationError("control characters are not accepted in Windows paths")
    if any(character in '<>:"|?*' for character in raw):
        raise PathAuthorizationError("reserved characters are not accepted in Windows paths")
    for component in re.split(r"[\\/]", raw):
        if component in {"", ".", ".."}:
            continue
        if component.endswith((".", " ")):
            raise PathAuthorizationError("Windows path components cannot end in dot or space")
        device_name = component.split(".", 1)[0].upper()
        if device_name in _WINDOWS_DEVICE_NAMES:
            raise PathAuthorizationError("reserved Windows device paths are not accepted")


def _decode_text(raw: bytes, *, partial: bool = False) -> tuple[str, str] | None:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif b"\x00" in raw:
        return None
    else:
        encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        decoder = codecs.getincrementaldecoder(encoding)()
        return decoder.decode(raw, final=not partial), encoding
    except UnicodeDecodeError:
        return None


def _literal_match(line: str, needle: str, case_sensitive: bool) -> tuple[int, int] | None:
    haystack = line if case_sensitive else line.casefold()
    column = haystack.find(needle)
    if column < 0:
        return None
    if len(haystack) == len(line):
        return column, len(needle)

    start = None
    offset = 0
    for index, character in enumerate(line):
        offset += len(character.casefold())
        if start is None and offset > column:
            start = index
        if start is not None and offset >= column + len(needle):
            return start, index - start + 1
    return None


def _excerpt(line: str, column: int, query_length: int, maximum: int) -> str:
    if len(line) <= maximum:
        return line
    context = max(0, (maximum - query_length) // 2)
    start = max(0, column - context)
    end = min(len(line), start + maximum)
    start = max(0, end - maximum)
    return f"{'…' if start else ''}{line[start:end]}{'…' if end < len(line) else ''}"
