"""Opt-in Windows acceptance helpers: shipped UI, real owner proof, fake inference.

No capture, speech adapter, model server, personal Memory, external HTTP or OS UI.
The fixed production bridge port is checked before admission; profiles are private.
"""

import json
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path

from playwright.async_api import expect

from sam_ambient.core.cleanup import CleanupState
from sam_ambient.core.owner import OwnerSession
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from sam_ambient.supervisor.owner_window import OwnerWindow
from tests.fixtures.owner_ci_trace import OwnerCiTrace
from tests.unit.test_cli import FakeProvider


def evidence_root(fallback):
    path = Path(os.environ.get("SAM_R3_EVIDENCE_DIR", fallback))
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


class TracedWindow(OwnerWindow):
    def __init__(self, *args, observer, **kwargs):
        super().__init__(*args, **kwargs)
        self.observer = observer
        self.attached = False

    def _asset_path(self, value, origin):
        if not self.attached and self._page is not None:
            self.observer.attach(self._page)
            self.attached = True
        return super()._asset_path(value, origin)


@asynccontextmanager
async def desktop(
    root,
    *,
    provider=None,
    refresher=None,
    unavailable=None,
    headed=True,
    voice=None,
    tts=None,
    output=None,
):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 8765))  # Never disturb an existing instance.
    owner = OwnerSession()
    trace = OwnerCiTrace()
    runtime = SamRuntime(
        provider or FakeProvider(),
        RuntimeConfig(
            root,
            port=8765,
            model="discovered-model",
            state_db=root / "state.sqlite3",
            memory_db=root / "memory.sqlite3",
            model_unavailable_reason=unavailable,
        ),
        owner_session=owner,
        provider_refresher=refresher,
        voice=voice,
        tts=tts,
        audio_output=output,
    )
    asset_root = os.environ.get("SAM_R3_ASSETS")
    window = TracedWindow(
        root,
        owner,
        observer=trace,
        headless=not headed,
        asset_root=Path(asset_root) if asset_root else None,
    )
    errors = []
    try:
        await runtime.start()
        assert runtime.voice is voice and runtime.tts is tts
        if voice is not None:
            assert type(voice.capture).__module__.startswith("tests.")
        if tts is not None:
            assert type(tts).__module__.startswith("tests.")
        assert await window.open("http://127.0.0.1:8766")
        page = window._page
        page.on("pageerror", lambda error: errors.append(type(error).__name__))
        await trace.wait(lambda row: row["type"] == "system.ready", deadline_s=20)
        await expect(page.get_by_role("button", name="Controls", exact=True)).to_be_visible()
        yield runtime, window, trace, errors
    except Exception:
        target = evidence_root(root)
        save_json(target / "last-failure-wire.json", list(trace.trace))
        if window._page is not None and not window._page.is_closed():
            try:
                await window._page.screenshot(path=str(target / "last-failure.png"), timeout=1000)
            except Exception:
                pass  # Never let optional diagnostics skip owned cleanup.
        raise
    finally:
        await window.aclose()
        outcome = await runtime.close()
        assert outcome.state == CleanupState.COMPLETED
        assert window._driver is None and window._context is None


async def capture(page, path):
    # Only the synthetic test page, never the desktop or unrelated windows.
    await page.screenshot(path=str(path), animations="disabled")
    metadata = await page.evaluate("""() => ({source:document.documentElement.dataset.samUiSource,
        width:innerWidth,height:innerHeight,dpr:devicePixelRatio,
        renderer:document.querySelector('[data-sam-renderer]')?.dataset.samRenderer})""")
    save_json(path.with_suffix(".json"), metadata)


async def controls(page, tab):
    panel = page.get_by_role("region", name="Sam controls", exact=True)
    if not await panel.is_visible():
        await page.get_by_role("button", name="Controls", exact=True).click()
    await panel.get_by_role("button", name=tab, exact=True).click()
    return panel
