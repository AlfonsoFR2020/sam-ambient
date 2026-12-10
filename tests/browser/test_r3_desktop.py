"""Explicit graphical acceptance; fake inference and private owner profile only."""

import asyncio

from playwright.async_api import expect

from sam_ambient.core.protocol import ProtocolEvent
from sam_ambient.core.voice import AudioFormat, AudioFrame
from sam_ambient.runtime import ProviderRefresh, RuntimeVoiceAdapters
from tests.fixtures.r3_desktop import capture, controls, desktop, evidence_root, save_json
from tests.integration.test_core_experience import Capture, Speech, Stt, Vad
from tests.integration.test_incremental_delivery import Output, Tts
from tests.unit.test_cli import FakeProvider


def test_r3_shipped_owner_window_smoke(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        async with asyncio.timeout(45), desktop(tmp_path) as (runtime, window, trace, errors):
            page = window._page
            await controls(page, "Conversation")
            await expect(
                page.get_by_role("textbox", name="Text request", exact=True)
            ).to_be_enabled()
            await capture(page, target / "smoke-owner-window.png")
            environment = await page.evaluate(
                """() => ({ viewport: {width: innerWidth, height: innerHeight},
                outer: {width: outerWidth, height: outerHeight}, dpr: devicePixelRatio,
                screen: {width: screen.width,height:screen.height},
                source: document.documentElement.dataset.samUiSource,
                renderer: document.querySelector('[data-sam-renderer]')?.dataset.samRenderer,
                userAgent: navigator.userAgent })"""
            )
            environment["mode"] = (
                "headed sandboxed Edge OwnerWindow; private shipped assets; not Tauri/WebView2"
            )
            environment["browser_version"] = window._context.browser.version
            environment["authenticated"] = runtime.bridge.connected.is_set()
            environment["page_errors"] = errors
            save_json(target / "smoke.json", environment)
            save_json(target / "smoke-wire.json", list(trace.trace))
            assert not errors

    asyncio.run(run())


def test_r3_all_controls_use_real_authenticated_commands(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        inventory = {}
        async with (
            asyncio.timeout(90),
            desktop(
                tmp_path,
                voice=RuntimeVoiceAdapters(Capture(), Vad(), Stt()),
                tts=Tts(),
                output=Output(),
            ) as (runtime, window, trace, errors),
        ):
            page = window._page

            async def admitted(action, kind):
                prior = {
                    row.get("command_id") for row in trace.records if row["direction"] == "sent"
                }
                await action
                command = await trace.wait(
                    lambda row: (
                        row["direction"] == "sent"
                        and row["type"] == kind
                        and row.get("command_id") not in prior
                    ),
                    deadline_s=5,
                )
                await trace.wait(
                    lambda row: (
                        row["type"] == "control.acknowledged"
                        and row.get("payload", {}).get("command_id") == command["command_id"]
                    ),
                    deadline_s=5,
                )

            panel = await controls(page, "Conversation")
            mute = panel.get_by_role("button", name="Mute input to change policy", exact=True)
            await admitted(mute.click(), "control.microphone.set")
            policy = panel.get_by_label("Interruption during responses (this Sam run)", exact=True)
            await admitted(policy.select_option("explicit_only"), "control.interruption_policy.set")
            assert runtime._interruption_policy == "explicit_only"
            await admitted(policy.select_option("standard"), "control.interruption_policy.set")
            await admitted(
                panel.get_by_label("Recognition language", exact=True).select_option("es"),
                "control.recognition_language.set",
            )
            await admitted(
                panel.get_by_label("Voice input method", exact=True).select_option("push_to_talk"),
                "control.voice_input_mode.set",
            )
            await expect(
                panel.get_by_label("Keyboard push-to-talk area", exact=True)
            ).to_be_visible()
            await admitted(
                panel.get_by_label("Voice input method", exact=True).select_option("ordinary"),
                "control.voice_input_mode.set",
            )
            for name in ["Microphone gain", "Output volume"]:
                slider = panel.get_by_role("slider", name=name, exact=True)
                await slider.focus()
                await admitted(slider.press("ArrowLeft"), "control.audio_settings.set")
            await admitted(
                panel.get_by_role("button", name="Spoken replies on", exact=True).click(),
                "control.tts_output.set",
            )
            assert not runtime.controls.tts_output_enabled
            await admitted(
                panel.get_by_role("button", name="Spoken replies muted", exact=True).click(),
                "control.tts_output.set",
            )

            for tab in ["Conversation", "Appearance", "System"]:
                panel = await controls(page, tab)
                inventory[tab] = await panel.aria_snapshot()
                await capture(page, target / f"controls-{tab.lower()}.png")
                if tab == "Appearance":
                    for name in [
                        "Visual intensity",
                        "Motion speed",
                        "Surface Flow",
                        "Audio reactivity",
                        "Particle amount",
                    ]:
                        slider = panel.get_by_role("slider", name=name, exact=True)
                        await slider.focus()
                        await admitted(slider.press("ArrowLeft"), "control.visual_settings.set")
                    await admitted(
                        panel.get_by_label("Reduced motion").select_option("on"),
                        "control.visual_settings.set",
                    )
                    await admitted(
                        panel.get_by_label("Reduced motion").select_option("off"),
                        "control.visual_settings.set",
                    )
                    await admitted(
                        panel.get_by_label("Performance profile").select_option("desktop"),
                        "control.visual_settings.set",
                    )
                    for quality in ["low", "medium", "high", "auto"]:
                        await admitted(
                            panel.get_by_label("Quality").select_option(quality),
                            "control.visual_settings.set",
                        )
                if tab == "System":
                    await expect(
                        panel.get_by_label("Model when Sam quits").locator(
                            'option[value="unload_if_sam_loaded"]'
                        )
                    ).to_be_disabled()
                    await expect(panel.get_by_label("Model when Sam quits")).to_have_value("keep")
                    await admitted(
                        panel.get_by_label("Local AI service when Sam quits").select_option(
                            "stop_if_sam_started"
                        ),
                        "control.lifecycle_settings.set",
                    )
                    await expect(
                        panel.get_by_role("button", name="Unload active model", exact=True)
                    ).to_be_disabled()
                    await panel.get_by_role("button", name="Restart Sam", exact=True).click()
                    await page.get_by_role("button", name="Cancel", exact=True).click()
                    await panel.get_by_role("button", name="Quit Sam", exact=True).click()
                    await page.get_by_role("button", name="Cancel", exact=True).click()
                    await panel.get_by_role(
                        "button", name="Open status & diagnostics", exact=True
                    ).click()
                    diagnostic = page.get_by_role(
                        "complementary", name="Sam status and diagnostics"
                    )
                    await expect(diagnostic).to_be_visible()
                    await capture(page, target / "diagnostics.png")
                    await diagnostic.get_by_role(
                        "button", name="Close diagnostics", exact=True
                    ).click()
            save_json(target / "controls-accessibility.json", inventory)
            save_json(target / "controls-wire.json", list(trace.trace))
            assert not errors

    asyncio.run(run())


def test_r3_session_controls_do_not_overlap_speech_status(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        async with asyncio.timeout(30), desktop(tmp_path) as (_, window, _, _):
            page = window._page
            await controls(page, "Conversation")
            sessions = page.locator(".controls__sessions")
            speech = page.locator(".controls__speech-status")
            boxes = {
                "sessions": await sessions.bounding_box(),
                "speech": await speech.bounding_box(),
            }
            await capture(page, target / "controls-layout.png")
            save_json(target / "controls-layout.json", boxes)
            assert boxes["speech"]["y"] >= boxes["sessions"]["y"] + boxes["sessions"]["height"]
            for element in await sessions.locator("select, button, output").all():
                box = await element.bounding_box()
                assert (
                    box["x"] + box["width"] <= boxes["sessions"]["x"] + boxes["sessions"]["width"]
                )

    asyncio.run(run())


def test_r3_text_only_sessions_and_old_session_draft_fence(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        async with asyncio.timeout(35), desktop(tmp_path) as (runtime, window, trace, errors):
            page = window._page
            panel = await controls(page, "Conversation")
            await expect(
                panel.get_by_role("button", name="New conversation", exact=True)
            ).to_be_enabled()
            text = page.get_by_role("textbox", name="Text request", exact=True)
            await text.fill("Texto de prueba: café y ñ")
            await text.press("Enter")
            await expect(page.get_by_text("Hello Sam", exact=True)).to_be_visible()
            await expect(text).to_have_value("")
            previous = runtime.session_id
            panel = await controls(page, "Conversation")
            await panel.get_by_role("button", name="New conversation", exact=True).click()
            await trace.wait(
                lambda row: (
                    row["type"] == "control.acknowledged"
                    and row.get("payload", {}).get("command_type") == "control.conversation.select"
                ),
                deadline_s=5,
            )
            assert runtime.session_id != previous
            await text.fill("Current unsubmitted draft")
            await runtime.events.publish(
                ProtocolEvent(
                    type="turn.committed",
                    session_id=previous,
                    turn_id="retired-turn",
                    monotonic_ms=runtime._next_event_ms(),
                    payload={"role": "user", "text": "Current unsubmitted draft"},
                )
            )
            await expect(text).to_have_value("Current unsubmitted draft")
            await text.dispatch_event("compositionstart", {"data": "ñ"})
            await text.dispatch_event("keydown", {"key": "Escape", "isComposing": True})
            await expect(panel).to_be_visible()
            await text.dispatch_event("compositionend", {"data": "ñ"})
            await page.get_by_role("button", name="Console", exact=True).click()
            await page.get_by_role("button", name="Close Sam Console", exact=True).click()
            await controls(page, "Conversation")
            await expect(text).to_have_value("Current unsubmitted draft")
            await panel.get_by_label("Retained conversations", exact=True).select_option(previous)
            resume = panel.get_by_role("button", name="Resume selected conversation", exact=True)
            # R5 deliberately requires owner resolution of a mounted draft.
            await expect(resume).to_be_disabled()
            assert runtime.session_id != previous  # Metadata inspection is inert.
            await expect(text).to_have_value("Current unsubmitted draft")
            await page.get_by_role("button", name="Clear draft", exact=True).click()
            await resume.click()
            await expect(page.get_by_text("Hello Sam", exact=True)).to_be_visible()
            await expect(text).to_have_value("")  # Cleared explicitly, never by navigation.
            await capture(page, target / "session-draft.png")
            save_json(target / "session-wire.json", list(trace.trace))
            assert not errors

    asyncio.run(run())


def test_r3_composing_enter_does_not_submit(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        async with asyncio.timeout(30), desktop(tmp_path) as (_, window, trace, _):
            page = window._page
            await controls(page, "Conversation")
            text = page.get_by_role("textbox", name="Text request", exact=True)
            await text.fill("Draft ")
            await text.focus()
            await page.evaluate("""() => {window.r3Keys=[];
                document.addEventListener('keydown', e =>
                  window.r3Keys.push({key:e.key,composing:e.isComposing}));}""")
            cdp = await window._context.new_cdp_session(page)
            await cdp.send(
                "Input.imeSetComposition", {"text": "ñ", "selectionStart": 1, "selectionEnd": 1}
            )
            await text.press("Enter")
            await capture(page, target / "ime-enter.png")
            save_json(target / "ime-keys.json", await page.evaluate("window.r3Keys"))
            assert not any(row["type"] == "control.user_message.submit" for row in trace.trace)
            await cdp.send("Input.insertText", {"text": "ñ"})
            await text.press("Enter")
            await expect(page.get_by_text("Hello Sam", exact=True)).to_be_visible()

    asyncio.run(run())


def test_r3_fake_speech_stop_preserves_committed_text_and_fences_late_meter(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        accepted, release = asyncio.Event(), asyncio.Event()

        class HeldOutput(Output):
            async def play(self, frames, cancellation, *, on_frame=None):
                self.calls += 1
                self.observers.append(on_frame)
                async for frame in frames:
                    cancellation.raise_if_cancelled()
                    self.accepted.append((cancellation.cancellation_id, frame))
                    if on_frame:
                        await on_frame(frame)
                    accepted.set()
                    await release.wait()

        sink = HeldOutput()
        try:
            async with (
                asyncio.timeout(35),
                desktop(tmp_path, tts=Speech(), output=sink) as (runtime, window, _trace, errors),
            ):
                events = []
                runtime.events.add_observer(events.append)
                page = window._page
                await controls(page, "Conversation")
                text = page.get_by_role("textbox", name="Text request", exact=True)
                await text.fill("First synthetic speech")
                await text.press("Enter")
                await asyncio.wait_for(accepted.wait(), 3)
                await capture(page, target / "speech-before-stop.png")
                assert runtime.conversations.history[-1].content == "Hello Sam"
                await page.get_by_role("button", name="Stop speaking", exact=True).click()
                release.set()
                await asyncio.wait_for(runtime._active_done.wait(), 3)
                assert any(e.type == "tts.cancelled" for e in events)
                before = len(runtime.conversations.history)
                await text.fill("Next synthetic request")
                await text.press("Enter")
                await expect(page.get_by_text("Hello Sam", exact=True)).to_have_count(2)
                await asyncio.wait_for(runtime._active_done.wait(), 3)
                meters = sum(e.type == "tts.level" for e in events)
                await sink.observers[0](AudioFrame(AudioFormat(), bytes(640), 9999, 999))
                assert sum(e.type == "tts.level" for e in events) == meters
                assert len(runtime.conversations.history) == before + 2
                await capture(page, target / "speech-after-next.png")
                save_json(
                    target / "speech-correlation.json",
                    [
                        {
                            "type": e.type,
                            "generation": e.generation_id,
                            "cancellation": e.cancellation_id,
                        }
                        for e in events
                        if e.type.startswith("tts.") or e.type == "model.completed"
                    ],
                )
                assert not errors
        finally:
            release.set()

    asyncio.run(run())


def test_r3_ambiguous_submission_keeps_draft_without_automatic_replay(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        arrived, release = asyncio.Event(), asyncio.Event()
        try:
            async with asyncio.timeout(35), desktop(tmp_path) as (runtime, window, trace, errors):
                original = runtime.controls.dispatch

                async def held(command, **kwargs):
                    if command.type == "control.user_message.submit":
                        arrived.set()
                        await release.wait()
                    return await original(command, **kwargs)

                runtime.controls.dispatch = held
                page = window._page
                await controls(page, "Conversation")
                text = page.get_by_role("textbox", name="Text request", exact=True)
                await text.fill("Ambiguous synthetic request")
                await text.press("Enter")
                await asyncio.wait_for(arrived.wait(), 3)
                prior = max(row["elapsed_ms"] for row in trace.records)
                for peer in tuple(runtime.bridge._server.connections):
                    await peer.close()
                release.set()
                await trace.wait(
                    lambda row: row["type"] == "system.ready" and row["elapsed_ms"] > prior,
                    deadline_s=5,
                )
                await expect(text).to_have_value("Ambiguous synthetic request")
                assert sum(row["type"] == "control.user_message.submit" for row in trace.trace) == 1
                assert (
                    sum(
                        m.content == "Ambiguous synthetic request"
                        for m in runtime.conversations.history
                    )
                    <= 1
                )
                await capture(page, target / "ambiguous-draft.png")
                save_json(target / "ambiguous-wire.json", list(trace.trace))
                assert not errors
        finally:
            release.set()

    asyncio.run(run())


def test_r3_real_startup_selection_and_ready_model_change(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        entered, release = asyncio.Event(), asyncio.Event()
        release.set()
        mode = "empty"

        class LocalFake(FakeProvider):
            id = "lm-studio"

        provider = LocalFake()
        catalog = (
            {
                "id": "lm-studio",
                "running": True,
                "models": [],
                "installed_models": ["alpha", "beta"],
                "detail": "Synthetic inventory",
            },
        )

        async def refresh(provider_id, model):
            entered.set()
            if mode == "load":
                await runtime._publish_provider_status(
                    "loading_model",
                    provider="lm-studio",
                    model=model,
                    request_id=runtime._pending_provider_request_id,
                )
            await release.wait()
            if mode == "empty":
                return ProviderRefresh(
                    None,
                    None,
                    "No installed models",
                    (
                        {
                            "id": "lm-studio",
                            "running": True,
                            "models": [],
                            "installed_models": [],
                            "detail": "Empty synthetic inventory",
                        },
                    ),
                )
            if mode == "discover":
                return ProviderRefresh(None, None, "Choose an installed model", catalog)
            if mode == "fail":
                raise RuntimeError("Synthetic provider loss")
            return ProviderRefresh(provider, model, "Synthetic readiness confirmed", catalog)

        async with (
            asyncio.timeout(60),
            desktop(
                tmp_path, provider=provider, refresher=refresh, unavailable="No local model found"
            ) as (runtime, window, trace, errors),
        ):
            page = window._page
            panel = await controls(page, "System")
            await capture(page, target / "no-model.png")
            release.clear()
            await panel.get_by_role("button", name="Rescan providers/models", exact=True).click()
            await asyncio.wait_for(entered.wait(), 2)
            await expect(page.locator(".runtime-status summary")).to_have_text(
                "Checking local models"
            )
            await capture(page, target / "scanning.png")
            release.set()
            await runtime._provider_refresh_task
            mode = "discover"
            await expect(
                panel.get_by_role("button", name="Rescan providers/models")
            ).to_be_enabled()
            await panel.get_by_role("button", name="Rescan providers/models").click()
            await expect(
                panel.get_by_role("button", name="Choose model", exact=True)
            ).to_be_enabled()
            await panel.get_by_role("button", name="Choose model", exact=True).click()
            await expect(page.get_by_label("Conversational model", exact=True)).to_be_visible()
            await page.get_by_label("Conversational model", exact=True).select_option(
                "lm-studio\talpha"
            )
            mode = "load"
            release.clear()
            await page.get_by_role("button", name="Load selected model", exact=True).click()
            await expect(page.locator(".runtime-status summary")).to_have_text("Loading alpha")
            assert runtime._model is None
            await capture(page, target / "loading.png")
            release.set()
            await expect(page.locator(".runtime-status summary")).to_have_text("lm-studio · alpha")
            before = len([r for r in trace.trace if r["type"] == "control.model.select"])
            await panel.get_by_role("button", name="Choose model", exact=True).click()
            await expect(page.get_by_label("Conversational model", exact=True)).to_be_visible()
            assert runtime._model == "alpha"
            assert len([r for r in trace.trace if r["type"] == "control.model.select"]) == before
            await page.get_by_label("Conversational model", exact=True).select_option(
                "lm-studio\tbeta"
            )
            assert runtime._model == "alpha"
            await capture(page, target / "ready-choose-model.png")
            await page.get_by_role("button", name="Load selected model", exact=True).click()
            await expect(page.locator(".runtime-status summary")).to_have_text("lm-studio · beta")
            # A foreign readiness result cannot overwrite the admitted exact route.
            await runtime.events.publish(
                ProtocolEvent(
                    type="provider.discovery",
                    monotonic_ms=runtime._next_event_ms(),
                    session_id=runtime.session_id,
                    payload={
                        "state": "ready",
                        "request_id": "stale",
                        "provider": "wrong",
                        "model": "wrong",
                        "catalog": [],
                    },
                )
            )
            await expect(page.locator(".runtime-status summary")).to_have_text("lm-studio · beta")
            mode = "fail"
            await panel.get_by_role("button", name="Rescan providers/models").click()
            await expect(page.locator(".runtime-status summary")).to_have_text(
                "Provider temporarily unavailable"
            )
            await capture(page, target / "provider-failure.png")
            mode = "load"
            await panel.get_by_role("button", name="Rescan providers/models").click()
            await expect(page.locator(".runtime-status summary")).to_have_text("lm-studio · beta")
            prior = max(row["elapsed_ms"] for row in trace.records)
            peers = tuple(runtime.bridge._server.connections)
            for peer in peers:
                await peer.close()
            await trace.wait(
                lambda row: row["type"] == "system.ready" and row["elapsed_ms"] > prior,
                deadline_s=5,
            )
            await expect(page.locator(".runtime-status summary")).to_have_text("lm-studio · beta")
            await capture(page, target / "recovered.png")
            save_json(target / "startup-wire.json", list(trace.trace))
            assert not errors
        release.set()

    asyncio.run(run())
