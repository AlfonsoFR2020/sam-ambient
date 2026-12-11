"""No-follow file and directory handles for local workspace inspection."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import BinaryIO

from sam_ambient.core.tools.models import ToolError


class PathAuthorizationError(ToolError):
    pass


def is_link(info: os.stat_result) -> bool:
    return bool(
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _identity(info: os.stat_result) -> tuple[int, int]:
    if not info.st_ino:
        raise PathAuthorizationError("filesystem path identity is unavailable")
    return info.st_dev, info.st_ino


def _validate_target(info: os.stat_result) -> None:
    if is_link(info) or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
        raise PathAuthorizationError("filesystem path contains a link or reparse point")
    if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
        raise PathAuthorizationError("filesystem path must be a regular file or directory")


if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.CreateFileW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    _kernel.CreateFileW.restype = wintypes.HANDLE
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel.CloseHandle.restype = wintypes.BOOL
    _kernel.GetDriveTypeW.argtypes = (wintypes.LPCWSTR,)
    _kernel.GetDriveTypeW.restype = wintypes.UINT
    _kernel.GetFileInformationByHandleEx.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    )
    _kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
    _kernel.GetFinalPathNameByHandleW.argtypes = (
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
    )
    _kernel.GetFinalPathNameByHandleW.restype = wintypes.DWORD

    def _local_windows_anchor(anchor: str) -> None:
        if len(anchor) != 3 or _kernel.GetDriveTypeW(anchor) not in (2, 3, 6):
            raise PathAuthorizationError("workspace must be on a local Windows drive")

    def _pin_windows_path(path: Path, *, read: bool) -> int:
        # Omit write and delete sharing while this name is part of the active path.
        expected = f"\\\\?\\{path}"
        handle = _kernel.CreateFileW(
            expected,
            0x80000000 if read else 0x80,  # GENERIC_READ or FILE_READ_ATTRIBUTES
            1,  # FILE_SHARE_READ
            None,
            3,  # OPEN_EXISTING
            0x02200000,  # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT
            None,
        )
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        attributes = (wintypes.DWORD * 2)()
        # FileAttributeTagInfo checks the handle that was actually opened.
        try:
            if not _kernel.GetFileInformationByHandleEx(
                handle, 9, attributes, ctypes.sizeof(attributes)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            if attributes[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise PathAuthorizationError("filesystem path contains a link or reparse point")
            actual = ctypes.create_unicode_buffer(len(expected.encode("utf-16-le")) // 2 + 1)
            length = _kernel.GetFinalPathNameByHandleW(handle, actual, len(actual), 0)
            if (
                not length
                or length >= len(actual)
                or actual.value.casefold() != expected.casefold()
            ):
                raise PathAuthorizationError("filesystem path resolved to a different Windows name")
        except BaseException:
            _kernel.CloseHandle(handle)
            raise
        return handle


class WorkspaceReadPath:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._anchored, self._root_info = self._capture_root()

    def _capture_root(self) -> tuple[tuple[tuple[int, int], ...], os.stat_result]:
        expected = []
        with ExitStack() as stack:
            if os.name == "nt":
                _local_windows_anchor(self.root.anchor)
            parent_fd = None
            for path in (*reversed(self.root.parents), self.root):
                parent_fd, info = self._directory(stack, path, parent_fd)
                expected.append(_identity(info))
        return tuple(expected), info

    def _directory(
        self, stack: ExitStack, path: Path, parent_fd: int | None
    ) -> tuple[int | None, os.stat_result]:
        if os.name == "nt":
            stack.callback(_kernel.CloseHandle, _pin_windows_path(path, read=False))
            info = path.stat(follow_symlinks=False)
            descriptor = None
        else:
            descriptor = os.open(
                path if parent_fd is None else path.name,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=parent_fd,
            )
            stack.callback(os.close, descriptor)
            info = os.fstat(descriptor)
        if not stat.S_ISDIR(info.st_mode) or is_link(info):
            raise PathAuthorizationError("filesystem path contains an unsupported directory")
        return descriptor, info

    @contextmanager
    def directory(
        self, parts: tuple[str, ...]
    ) -> Iterator[tuple[Path, int | None, os.stat_result]]:
        try:
            with ExitStack() as stack:
                if os.name == "nt":
                    _local_windows_anchor(self.root.anchor)
                parent_fd = None
                for path, expected in zip(
                    (*reversed(self.root.parents), self.root), self._anchored, strict=True
                ):
                    parent_fd, info = self._directory(stack, path, parent_fd)
                    if _identity(info) != expected:
                        raise PathAuthorizationError("workspace directory identity changed")
                for component in parts:
                    path = path / component
                    parent_fd, info = self._directory(stack, path, parent_fd)
                    self._validate_volume(info)
                yield path, parent_fd, info
        except OSError as error:
            raise PathAuthorizationError("filesystem directory is unavailable or unsafe") from error

    def metadata(self, parts: tuple[str, ...]) -> os.stat_result:
        if not parts:
            with self.directory(()) as (_, _, info):
                return info
        with self.directory(parts[:-1]) as (directory, descriptor, _):
            path = directory / parts[-1]
            if os.name == "nt":
                handle = _pin_windows_path(path, read=False)
                try:
                    info = path.stat(follow_symlinks=False)
                finally:
                    _kernel.CloseHandle(handle)
            else:
                info = os.stat(parts[-1], dir_fd=descriptor, follow_symlinks=False)
            _validate_target(info)
            self._validate_volume(info)
            return info

    @contextmanager
    def file(self, parts: tuple[str, ...]) -> Iterator[tuple[BinaryIO, os.stat_result]]:
        if not parts:
            raise PathAuthorizationError("filesystem read path must be a file")
        with self.directory(parts[:-1]) as (directory, parent_fd, _):
            if os.name == "nt":
                path = directory / parts[-1]
                handle = _pin_windows_path(path, read=True)
                try:
                    info = path.stat(follow_symlinks=False)
                    self._validate_file(info)
                    descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
                except BaseException:
                    _kernel.CloseHandle(handle)
                    raise
            else:
                before = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
                self._validate_file(before)
                descriptor = os.open(
                    parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd
                )
            with os.fdopen(descriptor, "rb", buffering=0) as file:
                if os.name != "nt":
                    info = os.fstat(file.fileno())
                    self._validate_file(info)
                    if _identity(info) != _identity(before):
                        raise PathAuthorizationError("filesystem file identity changed")
                yield file, info

    def _validate_file(self, info: os.stat_result) -> None:
        _validate_target(info)
        if not stat.S_ISREG(info.st_mode):
            raise PathAuthorizationError("filesystem read path must be a file")
        self._validate_volume(info)

    def _validate_volume(self, info: os.stat_result) -> None:
        if _identity(info)[0] != self._root_info.st_dev:
            raise PathAuthorizationError("filesystem path crosses the workspace volume")
