"""Optional Chromium app window. Never terminate the user's browser."""

import asyncio
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

log = logging.getLogger(__name__)


def prepare_translation_preferences(profile: Path) -> None:
    """Disable translation only in Sam's isolated profile, preserving other prefs.

    Chromium/Edge may offer translation despite HTML translate=no. Do not touch
    the owner's normal browser profile or replace malformed/oversized settings.
    """
    preferences = profile / "Default" / "Preferences"
    staged: Path | None = None
    try:
        if preferences.exists() and preferences.stat().st_size > 2 * 1024 * 1024:
            return
        if preferences.exists():
            with preferences.open("rb") as source:
                raw = source.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                return
            existing = json.loads(raw)
        else:
            existing = {}
        if not isinstance(existing, dict) or not isinstance(existing.get("translate", {}), dict):
            return
        translation = existing.get("translate", {})
        if translation.get("enabled") is False:
            return
        existing["translate"] = {**translation, "enabled": False}
        preferences.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=preferences.parent,
            prefix="Preferences.sam-",
            delete=False,
        ) as target:
            staged = Path(target.name)
            json.dump(existing, target, ensure_ascii=False)
        staged.replace(preferences)
    except (OSError, ValueError):
        log.warning("Sam profile translation preference could not be prepared")
    finally:
        if staged is not None:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                pass


_WINDOWS_BROWSERS = {
    "edge": "Microsoft/Edge/Application/msedge.exe",
    "chrome": "Google/Chrome/Application/chrome.exe",
}


def find_owner_browser(preference: str = "auto") -> str | None:
    """Select an installed owner browser without handing authority to a normal tab."""
    if preference not in {"auto", *_WINDOWS_BROWSERS}:
        raise ValueError("Unsupported owner browser")
    if os.name != "nt":
        return find_app_browser() if preference == "auto" else None
    # Chrome survived the same authenticated Windows launch that repeatedly failed in Edge.
    names = ("chrome", "edge") if preference == "auto" else (preference,)
    roots = (
        os.environ.get("PROGRAMFILES"),
        os.environ.get("PROGRAMFILES(X86)"),
        os.environ.get("LOCALAPPDATA"),
    )
    for name in names:
        for root in roots:
            if root and (candidate := Path(root) / _WINDOWS_BROWSERS[name]).is_file():
                return str(candidate)
    return None


def find_app_browser() -> str | None:
    if os.name == "nt":
        for root in (
            os.environ.get("PROGRAMFILES(X86)"),
            os.environ.get("PROGRAMFILES"),
            os.environ.get("LOCALAPPDATA"),
        ):
            if root:
                for relative in (
                    "Microsoft/Edge/Application/msedge.exe",
                    "Google/Chrome/Application/chrome.exe",
                ):
                    candidate = Path(root) / relative
                    if candidate.is_file():
                        return str(candidate)
    for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        if executable := shutil.which(name):
            return executable
    return None


class AppWindow:
    """Private Sam profile isolates app windows from unrelated browsing sessions."""

    def __init__(self, root: Path) -> None:
        self.profile = root / ".sam" / "ui-profile"
        self.process: subprocess.Popen | None = None

    def open(self, url: str) -> bool:
        executable = find_app_browser()
        if executable is None:
            return False
        self.profile.mkdir(parents=True, exist_ok=True)
        prepare_translation_preferences(self.profile)
        self.process = subprocess.Popen(
            [
                executable,
                f"--app={url}/?shell=app",
                f"--user-data-dir={self.profile.resolve()}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-mode",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
        )
        return True

    async def wait_closed(self) -> bool:
        """Return when the Sam-owned app process exits; false if none was opened."""
        process = self.process
        if process is None:
            return False
        loop = asyncio.get_running_loop()
        closed = loop.create_future()

        def wait() -> None:
            process.wait()
            try:
                loop.call_soon_threadsafe(lambda: closed.done() or closed.set_result(True))
            except RuntimeError:
                pass

        threading.Thread(target=wait, name="sam-app-window", daemon=True).start()
        return await closed

    def close(self) -> None:
        process, self.process = self.process, None
        if process is None or process.poll() is not None:
            return
        if os.name == "nt":
            _request_window_close(process.pid)
        # No termination fallback: Linux/window-manager refusal leaves a page the
        # owner can close. Neither window loss nor browser exit affects the core.


def _request_window_close(pid: int) -> None:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]

    @callback_type
    def visit(hwnd, _parameter):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE; no process kill.
        return True

    user32.EnumWindows(visit, 0)
