"""Owner-only browser bootstrap over Playwright's private process pipes, never HTTP."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from sam_ambient.core.owner import OwnerAuthorityError, OwnerSession
from sam_ambient.diagnostic_log import diagnostic
from sam_ambient.supervisor.app_window import find_owner_browser, prepare_translation_preferences


class OwnerWindow:
    def __init__(
        self,
        root: Path,
        owner: OwnerSession,
        *,
        headless: bool = False,
        core_port: int = 8765,
        asset_root: Path | None = None,
        browser_preference: str = "auto",
    ) -> None:
        self.profile = root / ".sam" / "owner-ui-profile"
        self.browser_preference = browser_preference
        self.assets = (asset_root or Path(__file__).resolve().parents[1] / "static").resolve()
        if not 1 <= core_port <= 65535:
            raise ValueError("Invalid owner core port")
        self.core_url = f"ws://127.0.0.1:{core_port}"
        self.owner = owner
        self.headless = headless
        self._driver = None
        self._context = None
        self._page = None
        self._closed = asyncio.Event()
        self._browser_log_dir: tempfile.TemporaryDirectory[str] | None = None
        self._browser_log: Path | None = None
        self.failure_code: int | None = None

    async def open(self, url: str) -> bool:
        from playwright.async_api import async_playwright

        executable = find_owner_browser(self.browser_preference)
        if executable is None or not (self.assets / "index.html").is_file():
            return False
        if os.name == "nt" and Path(executable).name.lower() == "chrome.exe":
            self.profile = self.profile.parent / "owner-ui-profile-chrome"
        diagnostic("ui.owner_browser", component=Path(executable).stem.lower())
        started_ms = time.monotonic_ns() // 1_000_000
        try:
            fingerprint = hashlib.sha256((self.assets / "index.html").read_bytes()).hexdigest()[:16]
            diagnostic("ui.assets", resource=f"static_{fingerprint}")
        except OSError:
            diagnostic("ui.assets", state="unavailable")
        self.profile.mkdir(parents=True, exist_ok=True)
        prepare_translation_preferences(self.profile)
        try:
            if os.name == "nt":
                # The pinned Playwright driver reports process exit codes only in
                # browser diagnostics. Keep the raw trace private and temporary.
                self._browser_log_dir = tempfile.TemporaryDirectory(dir=self.profile)
                self._browser_log = Path(self._browser_log_dir.name) / "browser.log"
                keys = ("DEBUG", "DEBUG_FILE")
                prior = {key: os.environ.get(key) for key in keys}
                os.environ.update(DEBUG="pw:browser", DEBUG_FILE=str(self._browser_log))
                try:
                    self._driver = await async_playwright().start()
                finally:
                    for key, value in prior.items():
                        if value is None:
                            os.environ.pop(key, None)
                        else:
                            os.environ[key] = value
            else:
                self._driver = await async_playwright().start()
            # No debugger TCP listener. Browser gets no provider keys or owner secret.
            environment = {
                name: value
                for name, value in os.environ.items()
                if name.upper()
                in {
                    "SYSTEMROOT",
                    "WINDIR",
                    "PATH",
                    "TEMP",
                    "TMP",
                    "HOME",
                    "USERPROFILE",
                    "LOCALAPPDATA",
                    "APPDATA",
                    "DISPLAY",
                    "XAUTHORITY",
                    "WAYLAND_DISPLAY",
                    "XDG_RUNTIME_DIR",
                }
            }
            self._context = await self._driver.chromium.launch_persistent_context(
                str(self.profile),
                executable_path=executable,
                headless=self.headless,
                # Launch an actual application window from a harmless local stub.
                # Playwright's persistent default about:blank opens a normal tab
                # instead; no HTTP content may precede the private owner bootstrap.
                args=["--app=data:text/html,<title>Sam</title>"],
                ignore_default_args=["about:blank"],
                chromium_sandbox=True,
                no_viewport=True,
                timeout=8000,
                env=environment,
                accept_downloads=False,
                service_workers="block",
            )
            pages = self._context.pages
            self._page = pages[0] if pages else await self._context.new_page()
            await self._page.goto("about:blank")
            for other in pages[1:]:
                await other.close()
            self._page.on("close", lambda: self._closed.set())

            async def prove(source, challenge):
                if (
                    source["page"] is not self._page
                    or source["frame"] is not self._page.main_frame
                    or not self._trusted_url(source["frame"].url, url)
                ):
                    raise OwnerAuthorityError("Owner proof unavailable")
                return self.owner.proof(challenge)

            await self._context.expose_binding("samOwnerProof", prove)

            async def local_only(route):
                asset = self._asset_path(route.request.url, url)
                if asset is None or route.request.method != "GET":
                    await route.abort()
                else:
                    # Trusted shipped code over the private driver, not a localhost
                    # service that another process can impersonate or replace.
                    await route.fulfill(path=str(asset))

            await self._context.route("**/*", local_only)
            await self._context.add_init_script(
                f"if (window === top && location.origin === {json.dumps(url)}) "
                f"Object.defineProperty(window, 'samOwnerCoreUrl', "
                f"{{value: {json.dumps(self.core_url)}}});"
            )
            # Privately fulfilled assets have no network response address space.
            # Recent Chromium gates their loopback WebSocket on this permission.
            # Grant only the trusted owner origin, never the untrusted tool browser.
            await self._context.grant_permissions(["local-network-access"], origin=url)
            self._context.on("page", lambda page: asyncio.create_task(page.close()))
            await self._page.goto(url + "/?shell=app", wait_until="domcontentloaded")
            diagnostic(
                "ui.document_loaded",
                component="owner-window",
                elapsed_ms=time.monotonic_ns() // 1_000_000 - started_ms,
            )
            return True
        except BaseException:
            await self.aclose()
            raise

    def _asset_path(self, value: str, origin: str) -> Path | None:
        if not self._trusted_url(value, origin):
            return None
        try:
            path = unquote(urlsplit(value).path)
            relative = "index.html" if path in {"", "/", "/index.html"} else path.lstrip("/")
            if relative != "index.html" and not relative.startswith("assets/"):
                return None
            candidate = (self.assets / relative).resolve(strict=True)
            if candidate.is_relative_to(self.assets) and candidate.is_file():
                return candidate
        except (OSError, ValueError):
            pass
        return None

    @staticmethod
    def _trusted_url(value: str, origin: str) -> bool:
        parsed, trusted = urlsplit(value), urlsplit(origin)
        return (
            parsed.scheme == trusted.scheme
            and parsed.netloc == trusted.netloc
            and not parsed.username
            and not parsed.password
        )

    async def wait_closed(self) -> bool:
        await self._closed.wait()
        if self._browser_log is not None:
            # The page-close event can precede the browser's process-exit record.
            for _ in range(8):
                try:
                    with self._browser_log.open("rb") as trace:
                        trace.seek(max(0, self._browser_log.stat().st_size - 8192))
                        match = re.search(
                            rb"<process did exit: exitCode=(-?\d+),", trace.read(8192)
                        )
                except OSError:
                    break
                if match is not None:
                    self.failure_code = int(match[1]) or None
                    break
                await asyncio.sleep(0.05)
        return True

    async def aclose(self) -> None:
        context, self._context = self._context, None
        driver, self._driver = self._driver, None
        try:
            if context is not None:
                try:
                    await context.close()
                except Exception as error:
                    if not self._closed.is_set():
                        raise
                    # The optional browser dependency is already active on this path.
                    from playwright._impl._errors import TargetClosedError

                    if not isinstance(error, TargetClosedError):
                        raise
                    diagnostic("ui.context_already_closed", component="owner-window")
        finally:
            try:
                if driver is not None:
                    await driver.stop()
            finally:
                self._closed.set()
                if self._browser_log_dir is not None:
                    self._browser_log_dir.cleanup()
                    self._browser_log_dir = None
                    self._browser_log = None
