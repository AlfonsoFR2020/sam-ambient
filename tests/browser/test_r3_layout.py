"""Real headed window bounds plus explicitly labeled viewport/DPR emulation."""

import asyncio
import os
from pathlib import Path

from playwright.async_api import async_playwright, expect

from sam_ambient.core.owner import OwnerSession
from sam_ambient.supervisor.app_window import find_app_browser
from sam_ambient.supervisor.owner_window import OwnerWindow
from tests.fixtures.r3_desktop import capture, controls, desktop, evidence_root, save_json


def test_r3_control_help_is_not_clipped_by_the_scrolling_panel(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        async with asyncio.timeout(25), desktop(tmp_path) as (_, window, _, _):
            page = window._page
            panel = await controls(page, "System")
            await panel.get_by_role("button", name="Choose model", exact=True).hover()
            popup = page.get_by_role("tooltip").filter(has_text="Choose an exact installed")
            await expect(popup).to_be_visible()
            await capture(page, target / "model-help.png")
            await expect(popup).to_be_in_viewport(ratio=0.99)
            await panel.get_by_role("button", name="Unload active model", exact=True).hover()
            unavailable = page.get_by_role("tooltip").filter(
                has_text="Sam cannot verify ownership of this loaded model"
            )
            await expect(unavailable).to_be_visible()

    asyncio.run(run())


def test_r3_sizes_reduced_motion_and_keyboard_return(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        receipts = []
        async with asyncio.timeout(60), desktop(tmp_path) as (_, window, _, errors):
            page = window._page
            cdp = await window._context.new_cdp_session(page)
            native = await cdp.send("Browser.getWindowForTarget")
            for name, width, height, dpr in [
                ("desktop-native", 1280, 900, None),
                ("narrow-native", 520, 850, None),
                ("short-native", 900, 500, None),
                ("narrow-css", 390, 844, 1),
                ("compact-css", 360, 800, 1.5),
            ]:
                if dpr is None:
                    await cdp.send(
                        "Browser.setWindowBounds",
                        {
                            "windowId": native["windowId"],
                            "bounds": {"windowState": "normal", "width": width, "height": height},
                        },
                    )
                    await page.evaluate(
                        "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
                    )
                else:
                    await cdp.send(
                        "Emulation.setDeviceMetricsOverride",
                        {
                            "width": width,
                            "height": height,
                            "deviceScaleFactor": dpr,
                            "mobile": False,
                        },
                    )
                panel = await controls(page, "Conversation")
                await capture(page, target / f"{name}-controls.png")
                facts = await page.evaluate("""() => {
                    const box = node => {const r=node.getBoundingClientRect();
                      return {x:r.x,y:r.y,w:r.width,h:r.height};};
                    const panel=document.querySelector('.controls');
                    const buttons=document.querySelectorAll(
                      '.controls-reveal,.quit-reveal,.workspace-tools > button');
                    return {width:innerWidth,height:innerHeight,dpr:devicePixelRatio,
                      buttons:[...buttons].map(box),controls:box(panel),
                      horizontalOverflow:panel.scrollWidth-panel.clientWidth};
                }""")
                facts["mode"] = (
                    "native window bounds"
                    if dpr is None
                    else "CDP viewport; app DPR override ignored; actual DPR recorded"
                )
                receipts.append({"name": name, **facts})
                save_json(target / "layout-matrix.json", receipts)
                assert facts["horizontalOverflow"] <= 1
                for index, a in enumerate(facts["buttons"]):
                    assert a["x"] >= 0 and a["y"] >= 0 and a["x"] + a["w"] <= facts["width"] + 1
                    assert a["y"] + a["h"] <= facts["height"] + 1
                    for b in facts["buttons"][index + 1 :]:
                        overlap = min(a["x"] + a["w"], b["x"] + b["w"]) > max(
                            a["x"], b["x"]
                        ) and min(a["y"] + a["h"], b["y"] + b["h"]) > max(a["y"], b["y"])
                        assert not overlap, (name, a, b)
                await page.keyboard.press("Escape")
                await expect(
                    page.get_by_role("button", name="Controls", exact=True)
                ).to_be_focused()
                await page.get_by_role("button", name="Memory", exact=True).focus()
                await page.keyboard.press("Enter")
                await expect(
                    page.get_by_role("region", name="Sam Memory", exact=True)
                ).to_be_visible()
                await page.keyboard.press("Escape")
                await expect(page.get_by_role("button", name="Memory", exact=True)).to_be_focused()
                panel = await controls(page, "System")
                quit_button = panel.get_by_role("button", name="Quit Sam", exact=True)
                await quit_button.click()
                await expect(page.get_by_role("button", name="Cancel", exact=True)).to_be_focused()
                await page.keyboard.press("Escape")
                await expect(quit_button).to_be_focused()
                await capture(page, target / f"{name}-system.png")
            await page.emulate_media(reduced_motion="reduce")
            await controls(page, "Appearance")
            await page.get_by_role("button", name="Toggle fullscreen", exact=True).click()
            await page.wait_for_function("Boolean(document.fullscreenElement)")
            await page.evaluate("document.exitFullscreen()")
            await capture(page, target / "reduced-motion.png")
            assert not errors

    asyncio.run(run())


def test_r3_headless_raster_dpr_is_measured_not_assumed(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        assets = os.environ.get("SAM_R3_ASSETS")
        resolver = OwnerWindow(
            tmp_path, OwnerSession(), asset_root=Path(assets) if assets else None
        )
        async with asyncio.timeout(30), async_playwright() as driver:
            browser = await driver.chromium.launch(
                executable_path=find_app_browser(), headless=True, chromium_sandbox=True
            )
            try:
                context = await browser.new_context(
                    viewport={"width": 640, "height": 800},
                    device_scale_factor=1.5,
                    service_workers="block",
                    accept_downloads=False,
                )

                async def local_only(route):
                    asset = resolver._asset_path(route.request.url, "http://127.0.0.1:1436")
                    if asset is None:
                        await route.abort()
                    else:
                        await route.fulfill(path=str(asset))

                await context.route("**/*", local_only)
                page = await context.new_page()
                await page.emulate_media(reduced_motion="reduce")
                await page.goto("http://127.0.0.1:1436/?transport=browser")
                await controls(page, "Conversation")
                dpr = await page.evaluate("devicePixelRatio")
                assert dpr == 1.5
                await capture(page, target / "headless-dpr-1.5.png")
                save_json(
                    target / "scale-proof.json",
                    {
                        "mode": "headless Edge viewport/raster DPR; not Windows DPI/owner proof",
                        "browser": browser.version,
                        "observed_dpr": dpr,
                        "css_width": 640,
                        "reduced_motion": True,
                    },
                )
                await context.close()
            finally:
                await browser.close()

    asyncio.run(run())
