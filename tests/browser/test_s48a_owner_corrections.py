"""Opt-in local owner-window regression for the S47B usability reports."""

import asyncio

from playwright.async_api import expect

from tests.browser.test_s26_owner_workspace import evidence_root, owner_window
from tests.browser.test_s26_owner_workspace import pytestmark as pytestmark
from tests.fixtures.r3_desktop import capture, controls, save_json


def test_s48a_owner_corrections(tmp_path):
    async def scenario():
        root = tmp_path / "workspace"
        root.mkdir()
        (root / "guide.txt").write_text("Synthetic navigation example.\n", encoding="utf-8")
        target = evidence_root(tmp_path, "s48a-corrections")
        async with (
            asyncio.timeout(60),
            owner_window(root, target, "owner") as (
                runtime,
                window,
                observer,
                events,
            ),
        ):
            page = window._page
            appearance = await controls(page, "Appearance")
            await appearance.get_by_label("Reduced motion", exact=True).select_option("on")
            await expect(
                appearance.get_by_text("it stops when you release it", exact=False)
            ).to_be_visible()
            await page.keyboard.press("Escape")
            await page.evaluate("document.activeElement?.blur()")
            await page.keyboard.press("Control+Alt+v")
            diagnostic = page.get_by_role("complementary", name="Sam status and diagnostics")
            await diagnostic.get_by_text("Renderer & motion", exact=True).click()
            orientation = diagnostic.get_by_test_id("orientation-q")
            before = await orientation.inner_text()
            hit = await page.locator(".ambient-scene__interaction").evaluate("""node => {
              const {left, top, width, height} = node.getBoundingClientRect();
              const x = left + width * .30, y = top + height * .50;
              return document.elementFromPoint(x, y) === node ? {x, y} : null;
            }""")
            assert hit is not None
            await page.mouse.move(hit["x"], hit["y"])
            await page.mouse.down()
            await page.mouse.move(hit["x"] + 50, hit["y"], steps=5)
            await page.mouse.up()
            await expect(orientation).not_to_have_text(before)
            await expect(diagnostic.get_by_text("Inertia 0.00", exact=True)).to_be_visible()
            after = await orientation.inner_text()
            await diagnostic.get_by_role("button", name="Close diagnostics").click()

            history = page.get_by_role("button", name="History", exact=True)
            await history.click()
            history_panel = page.get_by_role("region", name="Conversation history", exact=True)
            await expect(history_panel).to_have_attribute("data-empty", "true")
            await history_panel.get_by_role("button", name="Close History", exact=True).click()
            await expect(history_panel).to_be_hidden()
            await expect(history).to_be_focused()

            await page.get_by_role("button", name="Console", exact=True).click()
            console = page.get_by_role("region", name="Sam Console")
            run = console.get_by_role("button", name="Run action", exact=True)
            action = console.get_by_label("Action", exact=True)
            await run.click()
            await console.get_by_role("button", name="Prepare text read for guide.txt").click()
            path = console.get_by_label("Workspace path", exact=True)
            await expect(path).to_be_focused()
            await expect(path).to_have_value("guide.txt")

            def reads():
                return sum(
                    event.payload.get("capability") == "files.read"
                    and event.payload.get("state") == "completed"
                    for event in events
                )

            assert reads() == 0
            await path.press("Enter")
            await expect(
                console.get_by_text("Synthetic navigation example.", exact=False)
            ).to_be_visible()
            assert reads() == 1
            await action.select_option("browser.read")
            await run.click()
            await expect(
                console.get_by_text("Open a public HTTPS page before", exact=False)
            ).to_be_visible()
            await action.select_option("browser.close")
            await run.click()
            await expect(
                console.get_by_text("Browser was already closed.", exact=True)
            ).to_be_visible()
            await expect(
                console.get_by_text("Synthetic navigation example.", exact=False)
            ).to_be_hidden()
            await (
                console.get_by_role("article")
                .filter(has_text="Read text file")
                .get_by_role("button", name="View result")
                .click()
            )
            await expect(
                console.get_by_text("Synthetic navigation example.", exact=False)
            ).to_be_visible()
            await capture(page, target / "console.png")
            await console.get_by_role("button", name="Close Sam Console").click()

            system = await controls(page, "System")
            await system.get_by_role("button", name="Quit Sam", exact=True).click()
            dialog = page.get_by_role("dialog", name="Quit Sam?")
            await expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
            bounds = await dialog.evaluate("""node => {
              const {x, y, width, height} = node.getBoundingClientRect();
              return {dx: Math.abs(x + width / 2 - innerWidth / 2),
                dy: Math.abs(y + height / 2 - innerHeight / 2),
                width: innerWidth, height: innerHeight, dpr: devicePixelRatio};
            }""")
            assert bounds["dx"] < 2 and bounds["dy"] < 2
            await capture(page, target / "quit.png")
            await dialog.get_by_role("button", name="Confirm quit", exact=True).click()
            await asyncio.wait_for(runtime.shutdown_requested.wait(), 10)
            await observer.wait(lambda row: row["type"] == "system.stopping", deadline_s=10)
            save_json(target / "corrections.json", {"drag": [before, after], "dialog": bounds})

    asyncio.run(scenario())
