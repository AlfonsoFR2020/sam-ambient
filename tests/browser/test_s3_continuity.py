"""Real private Windows owner window, synthetic committed history and no devices."""

import asyncio
import re

from playwright.async_api import expect

from sam_ambient.core.protocol import ProtocolEvent
from sam_ambient.core.storage.sqlite import RuntimeStateError
from tests.fixtures.r3_desktop import capture, controls, desktop, evidence_root, save_json


def test_s3_retained_history_pages_and_reconnect_keep_mounted_draft(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        async with asyncio.timeout(60), desktop(tmp_path) as (runtime, window, trace, errors):
            page = window._page
            panel = await controls(page, "Conversation")
            text = page.get_by_role("textbox", name="Text request", exact=True)
            await text.fill("Synthetic first typed request")
            await text.press("Enter")
            await expect(page.get_by_text("Hello Sam", exact=True)).to_be_visible()
            await expect(text).to_have_value("")
            # Existing runtime admission/storage/event publication, not invented UI history.
            for index in range(26):
                runtime.submit_user_message(f"Synthetic retained request {index}")
                await asyncio.wait_for(runtime._active_done.wait(), 2)
            panel = await controls(page, "Conversation")
            await panel.get_by_role("button", name="Inspect current history", exact=True).click()
            history = page.get_by_role("region", name="Conversation history", exact=True)
            await expect(history).to_be_focused()
            earlier = history.get_by_role("button", name="Earlier messages", exact=True)
            await expect(earlier).to_be_enabled()
            await earlier.click()
            await expect(history).to_contain_text("Synthetic first typed request")
            await expect(history.get_by_role("button", name="Newer messages")).to_be_enabled()
            await history.get_by_role("button", name="Latest messages").click()
            await expect(history).to_contain_text("Synthetic retained request 25")
            await capture(page, target / "history-latest.png")

            panel = await controls(page, "Conversation")
            await text.fill("Synthetic unsent mounted draft")
            session = runtime.session_id
            count = len([e for e in trace.trace if e["type"] == "control.user_message.submit"])
            await runtime.events.publish(
                ProtocolEvent(
                    type="control.acknowledged",
                    monotonic_ms=runtime._next_event_ms(),
                    session_id="retired-session",
                    payload={
                        "command_id": "foreign",
                        "command_type": "control.user_message.submit",
                    },
                )
            )
            await expect(text).to_have_value("Synthetic unsent mounted draft")
            ready_count = len([e for e in trace.trace if e["type"] == "system.ready"])
            for peer in tuple(runtime.bridge._server.connections):
                await peer.close()
            await trace.wait(
                lambda _e: (
                    len([e for e in trace.trace if e["type"] == "system.ready"]) > ready_count
                ),
                deadline_s=5,
            )
            await expect(text).to_have_value("Synthetic unsent mounted draft")
            assert runtime.session_id == session
            assert (
                len([e for e in trace.trace if e["type"] == "control.user_message.submit"]) == count
            )
            await capture(page, target / "draft-reconnected.png")
            save_json(target / "continuity-wire.json", list(trace.trace))
            assert not errors

    asyncio.run(run())


def test_s3_storage_refusal_never_renders_completed_answer_and_explicit_recovery_works(
    tmp_path, monkeypatch
):
    async def run():
        target = evidence_root(tmp_path)
        async with asyncio.timeout(35), desktop(tmp_path) as (runtime, window, trace, errors):
            write = runtime.state.append
            fail = True

            def append(**kwargs):
                if fail and kwargs["role"] == "assistant":
                    raise RuntimeStateError("Synthetic storage refusal")
                return write(**kwargs)

            monkeypatch.setattr(runtime.state, "append", append)
            page = window._page
            await controls(page, "Conversation")
            text = page.get_by_role("textbox", name="Text request", exact=True)
            await text.fill("Synthetic durable-boundary request")
            await text.press("Enter")
            await trace.wait(lambda e: e["type"] == "component.error", deadline_s=5)
            await expect(page.get_by_text("Hello Sam", exact=True)).to_have_count(0)
            await expect(text).to_have_value("")  # User text itself was committed.
            assert [
                m.role for m in runtime.state.read_conversation(runtime.session_id).history
            ] == ["user"]
            assert not any(e["type"] == "model.completed" for e in trace.trace)
            await capture(page, target / "storage-refused.png")
            fail = False
            await text.fill("Synthetic deliberate recovery")
            await text.press("Enter")
            await expect(page.get_by_text("Hello Sam", exact=True)).to_be_visible()
            assert [
                m.role for m in runtime.state.read_conversation(runtime.session_id).history
            ] == ["user", "user", "assistant"]
            await capture(page, target / "storage-recovered.png")
            save_json(target / "storage-wire.json", list(trace.trace))
            assert not errors

    asyncio.run(run())


def test_s3_compact_status_history_and_controls_have_separate_readable_lanes(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        async with asyncio.timeout(40), desktop(tmp_path) as (_, window, _, errors):
            page = window._page
            request = page.get_by_role("textbox", name="Text request", exact=True)
            await request.fill("Synthetic transcript for compact layout")
            await request.press("Enter")
            await expect(page.get_by_text("Hello Sam", exact=True)).to_be_visible()
            cdp = await window._context.new_cdp_session(page)
            for width, height in [(360, 800), (390, 844), (360, 500), (760, 500)]:
                await cdp.send(
                    "Emulation.setDeviceMetricsOverride",
                    {
                        "width": width,
                        "height": height,
                        "deviceScaleFactor": 1,
                        "mobile": False,
                    },
                )
                await controls(page, "Conversation")
                await expect(page.locator(".status-notice")).to_be_visible()
                facts = await page.evaluate("""() => {
                    const box = selector => {
                        const r=document.querySelector(selector).getBoundingClientRect();
                        return {top:r.top,bottom:r.bottom,
                            left:r.left,right:r.right,height:r.height}; };
                    return {width:innerWidth,height:innerHeight,status:box('.status'),
                        strip:box('.conversation-strip'),
                        notice:box('.status-notice'),history:box('.transcript'),controls:box('.controls')};
                }""")
                await capture(page, target / f"compact-lanes-{width}-{height}.png")
                save_json(target / f"compact-lanes-{width}-{height}.json", facts)
                assert facts["status"]["bottom"] <= facts["notice"]["top"], facts
                assert facts["notice"]["bottom"] <= facts["history"]["top"], facts
                assert facts["history"]["bottom"] <= facts["controls"]["top"], facts
                assert facts["history"]["height"] >= 50, facts
                assert facts["controls"]["height"] >= 100, facts
                assert facts["controls"]["bottom"] <= facts["strip"]["top"], facts
                assert facts["strip"]["bottom"] <= facts["height"], facts
                await expect(page.get_by_role("textbox", name="Text request")).to_be_in_viewport()
                await expect(
                    page.get_by_role("button", name="Send", exact=True)
                ).to_be_in_viewport()
                await expect(page.get_by_role("button", name="Stop speaking")).to_be_in_viewport()
                await expect(
                    page.get_by_role("button", name=re.compile(r"^Microphone "))
                ).to_be_in_viewport()
                history = page.get_by_role("region", name="Conversation history", exact=True)
                await history.focus()
                await expect(history).to_be_focused()
            assert not errors

    asyncio.run(run())
