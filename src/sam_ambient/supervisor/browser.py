"""One browser handoff per supervisor lifetime, after HTTP readiness."""

import asyncio
import logging
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path

from sam_ambient.core.owner import OwnerSession
from sam_ambient.supervisor.app_window import AppWindow
from sam_ambient.supervisor.owner_window import OwnerWindow

log = logging.getLogger(__name__)


async def ui_http_ready(port: int) -> bool:
    writer = None
    try:
        async with asyncio.timeout(2):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            await writer.drain()
            return (await reader.readline()).startswith(b"HTTP/1.1 200 ")
    except (OSError, TimeoutError, ValueError):
        return False
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass


class BrowserHandoff:
    def __init__(
        self,
        port: int,
        *,
        core_port: int = 8765,
        opener: Callable[..., bool] = webbrowser.open,
        mode: str = "browser",
        root: Path | None = None,
        owner_session: OwnerSession | None = None,
        owner_browser: str = "auto",
    ) -> None:
        self.port = port
        self.opener = opener
        self.attempted = False
        self.window = (
            OwnerWindow(
                root or Path.cwd(),
                owner_session,
                core_port=core_port,
                browser_preference=owner_browser,
            )
            if mode == "app" and owner_session is not None
            else AppWindow(root or Path.cwd())
            if mode == "app"
            else None
        )

    async def aclose(self) -> None:
        if isinstance(self.window, OwnerWindow):
            await self.window.aclose()
        else:
            self.close()

    def close(self) -> None:
        if self.window is not None and not isinstance(self.window, OwnerWindow):
            try:
                self.window.close()
            except OSError:
                log.warning("Sam window could not close automatically; close it manually")

    async def open_once(self) -> bool:
        if self.attempted:
            return False
        self.attempted = True
        url = f"http://127.0.0.1:{self.port}"
        log.info("Sam UI: %s", url)
        if not await ui_http_ready(self.port):
            log.warning("UI HTTP readiness failed; open %s manually when ready", url)
            return False
        try:
            if self.window is not None:
                if isinstance(self.window, OwnerWindow):
                    opened = await self.window.open(url)
                    if not opened:
                        log.warning("Owner window unavailable; no browser tab is granted authority")
                    return opened
                try:
                    if self.window.open(url):
                        log.info("Sam dedicated window opened (private app profile)")
                        return True
                except OSError:
                    pass
                log.info("Dedicated window unavailable; falling back to normal browser")
            async with asyncio.timeout(5):
                opened = await self._open_detached(url)
            if not opened:
                log.warning("Browser did not open; Sam is running. Open %s manually", url)
            return False
        except Exception as error:
            if isinstance(self.window, OwnerWindow):
                log.error(
                    "Authenticated owner window could not start (%s). "
                    "Check the installed browser and its disposable profile.",
                    type(error).__name__,
                )
            else:
                log.warning(
                    "Browser launch failed (%s); open %s manually", type(error).__name__, url
                )
            return False

    @property
    def owner_browser_failure(self) -> int | None:
        return self.window.failure_code if isinstance(self.window, OwnerWindow) else None

    async def wait_for_app_close(self) -> bool:
        return self.window is not None and await self.window.wait_closed()

    async def _open_detached(self, url: str) -> bool:
        # An OS/browser handler may block until its window exits. This thread
        # must not join asyncio's executor and hold up Sam shutdown.
        loop = asyncio.get_running_loop()
        result = loop.create_future()

        def complete(value, error):
            if not result.done():
                if error is not None:
                    result.set_exception(error)
                else:
                    result.set_result(value)

        def open_url():
            value, error = False, None
            try:
                value = self.opener(url, new=2)
            except Exception as caught:
                error = caught
            try:
                loop.call_soon_threadsafe(complete, value, error)
            except RuntimeError:
                pass

        threading.Thread(target=open_url, name="sam-browser-handoff", daemon=True).start()
        return await result
