"""Opt-in Start Sam.cmd acceptance with a disposable blocked-provider profile."""

import asyncio
import json
import os
import socket
import subprocess
import sys
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def install_owner_observer() -> None:
    """Instrument the real window without replacing the launcher, bootstrap or assets."""
    from playwright.async_api import expect

    from sam_ambient.supervisor import browser
    from scripts.owner_lifecycle_probe import Observer
    from tests.fixtures.r3_desktop import TracedWindow

    # Only the CMD entry-point process drives the window. Core children inherit
    # the isolated configuration but do not import the probe again.
    target = Path(os.environ.pop("SAM_S41_LAUNCH_PROBE"))
    observer = Observer()

    class ObservedWindow(TracedWindow):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, observer=observer, **kwargs)

        async def open(self, url):
            opened = await super().open(url)
            if not opened or self._page is None:
                return opened
            page = self._page
            try:
                ready = await observer.wait(lambda row: row["type"] == "system.ready", 18)
                frames = [row["type"] for row in observer.records]
                assert frames.index("sam.owner.accepted") < frames.index("system.ready")
                assert not ready["payload"].get("model")
                await expect(page.locator(".ambient-scene canvas")).to_be_visible(timeout=5000)
                await page.get_by_role("textbox", name="Text request", exact=True).fill(
                    "S41 disposable unsent draft"
                )
                await expect(page.get_by_role("button", name="Send", exact=True)).to_be_disabled()
                await expect(page.get_by_role("complementary", name="Sam startup")).to_be_visible()
                source = await page.locator("html").get_attribute("data-sam-ui-source")
                index = await asyncio.to_thread((self.assets / "index.html").read_bytes)
                index_hash = sha256(index).hexdigest()
                await page.screenshot(path=str(target.with_suffix(".png")))
                await page.locator(".quit-reveal").click(timeout=5000)
                await page.get_by_role("button", name="Confirm quit", exact=True).click(
                    timeout=5000
                )
                await observer.wait(lambda _: bool(observer.command("control.application.quit")), 6)
                await asyncio.to_thread(
                    target.write_text,
                    json.dumps(
                        {
                            "source": source,
                            "index_sha256": index_hash,
                            "interpreter_prefix": sys.prefix,
                            "owner_authenticated": True,
                            "blocked_model": True,
                            "send_disabled": True,
                            "quit_submitted": True,
                        }
                    ),
                    encoding="utf-8",
                )
                return opened
            except BaseException:
                await self.aclose()
                raise

    browser.OwnerWindow = ObservedWindow


def available_port(stack: ExitStack) -> int:
    reservation = stack.enter_context(socket.socket())
    reservation.bind(("127.0.0.1", 0))
    return reservation.getsockname()[1]


@pytest.mark.skipif(
    os.name != "nt" or os.environ.get("SAM_S41_CHECKOUT_LAUNCH") != "1",
    reason="Explicit prepared Windows checkout launcher acceptance",
)
def test_s41_start_sam_cmd_authenticates_and_quits(tmp_path):
    checkout_env = ROOT / ".venv"
    assert (checkout_env / "Scripts/sam-ambient.exe").is_file()
    target = Path(os.environ.get("SAM_S41_LAUNCH_EVIDENCE", tmp_path)).resolve()
    target.mkdir(parents=True, exist_ok=True)
    receipt = target / "checkout-launch.json"
    hook = tmp_path / "hooks"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(
        "import os\n"
        "if os.environ.get('SAM_S41_LAUNCH_PROBE'):\n"
        " from tests.browser.test_s41_checkout_launcher import install_owner_observer\n"
        " install_owner_observer()\n",
        encoding="utf-8",
    )
    config = tmp_path / "sam.toml"
    config.write_text("schema_version=1\n", encoding="utf-8")
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("SAM_", "PYTHON", "XDG_"))
    }
    environment.update(
        LOCALAPPDATA=str(tmp_path / "Local"),
        APPDATA=str(tmp_path / "Roaming"),
        PYTHONPATH=os.pathsep.join((str(hook), str(ROOT))),
        SAM_ALLOW_CLOUD="false",
        SAM_S41_LAUNCH_PROBE=str(receipt),
    )
    with ExitStack() as reservations:
        unavailable = available_port(reservations)
        with ExitStack() as selected_ports:
            core_port, ui_port = available_port(selected_ports), available_port(selected_ports)
        args = [
            "--root",
            str(tmp_path),
            "--config",
            str(config),
            "--state-db",
            str(tmp_path / "state.db"),
            "--port",
            str(core_port),
            "--ui-port",
            str(ui_port),
            "--owner-browser",
            "chrome",
            "--provider",
            "openai-compatible",
            "--base-url",
            f"http://127.0.0.1:{unavailable}/v1",
            "--model",
            "s41-disposable-unavailable",
            "--no-voice",
            "--no-tts",
        ]
        command = f'cmd.exe /d /s /c ""{ROOT / "Start Sam.cmd"}" {subprocess.list2cmdline(args)}"'
        result = subprocess.run(
            command,
            cwd=ROOT,
            env=environment,
            input=b"\r\n",
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=90,
        )
    assert result.returncode == 0, (result.stdout + result.stderr).decode(errors="replace")
    assert b"Starting Sam from this checkout" in result.stdout
    source = json.loads(receipt.read_bytes())
    assert Path(source["interpreter_prefix"]).resolve() == checkout_env.resolve()
    assert source["owner_authenticated"] and source["quit_submitted"]
    assets = ROOT / "src/sam_ambient/static"
    manifest = json.loads((assets / "assets/sam-build.json").read_bytes())
    assert source["source"] == manifest["sourceDigestSha256Lf"]
    assert source["index_sha256"] == sha256((assets / "index.html").read_bytes()).hexdigest()
    for port in (core_port, ui_port):
        with socket.socket() as probe:
            probe.settimeout(1)
            assert probe.connect_ex(("127.0.0.1", port)) != 0
    source.update(exit_code=result.returncode, core_and_ui_ports_closed=True)
    receipt.write_text(json.dumps(source, indent=2) + "\n", encoding="utf-8")
