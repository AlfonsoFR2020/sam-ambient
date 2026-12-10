"""Opt-in Windows acceptance against the canonical, privately served owner UI."""

import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path

import pytest
from playwright.async_api import expect

from sam_ambient.core.cleanup import CleanupState
from sam_ambient.core.memory.hybrid import EmbeddingIdentity, HybridMemoryStrategy
from sam_ambient.core.owner import OwnerSession
from sam_ambient.core.providers import DataBoundary, MessageRole, ModelEvent, ModelEventKind
from sam_ambient.core.voice.speech import SpeechCapabilities, SpeechVoice, select_voice
from sam_ambient.runtime import ProviderRefresh, RuntimeConfig, SamRuntime
from scripts.owner_lifecycle_probe import Observer
from tests.fixtures.r3_desktop import TracedWindow, capture, controls, save_json
from tests.integration.test_incremental_delivery import Output, Tts
from tests.unit.test_cli import FakeProvider

pytestmark = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("SAM_S26_OWNER_WINDOW") != "1",
    reason="Explicit Windows owner-window acceptance",
)

MODEL = "discovered-model"
PROFILE = "S26 acceptance route renamed"
EN_QUESTION = "Which fruit did I mention? Please answer in English."
EN_ANSWER = "The fruit was an orange."
ES_QUESTION = "Mi fruta favorita es la naranja. ¿Puedes recordarla?"
ES_ANSWER = "Sí, recordaré que tu fruta favorita es la naranja."
PROPOSE = "Propose a durable preference for the observatory."
PROPOSAL = "The preferred observatory is Amber Ridge. Confirm the observatory opening time."
CORRECTION = "The preferred observatory is Violet Ridge. Confirm the observatory opening time."
RECALL = "Which observatory do I prefer?"
ABSENT = "No reviewed observatory in durable memory."


class FixtureProvider(FakeProvider):
    id = "ollama"
    base_url = "http://127.0.0.1:14191"

    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.available = True
        self.probes = 0

    async def check(self, profile):
        self.probes += 1
        assert (profile.provider, profile.model) == (self.id, MODEL)
        assert profile.endpoint_key == sha256(self.base_url.encode()).hexdigest()
        if self.available:
            return ProviderRefresh(self, MODEL, "Fixture read-only inventory", ())
        return ProviderRefresh(None, None, "Fixture route unavailable", ())

    async def stream_chat(self, messages, tools, *, model, cancellation):
        assert model == MODEL
        cancellation.raise_if_cancelled()
        question = next(m.content for m in reversed(messages) if m.role is MessageRole.USER)
        if question == PROPOSE and not any(m.role is MessageRole.TOOL for m in messages):
            assert "memory.propose" in {tool.name for tool in tools}
            yield ModelEvent(
                ModelEventKind.TOOL_CALL,
                payload={
                    "id": "s26-observatory-proposal",
                    "function": {
                        "name": "memory.propose",
                        "arguments": {
                            "kind": "preference",
                            "scope": "personal",
                            "content": PROPOSAL,
                            "rationale": "The owner should explicitly review the proposal.",
                        },
                    },
                },
            )
        else:
            if question == ES_QUESTION:
                answer = ES_ANSWER
            elif question == EN_QUESTION:
                assert any(m.content == ES_QUESTION for m in messages)
                answer = EN_ANSWER
            elif question == RECALL:
                memory = next((m for m in messages if m.name == "sam_memory"), None)
                answer = json.loads(memory.content)["entries"][0]["content"] if memory else ABSENT
            elif question == PROPOSE:
                answer = "I prepared an observatory proposal for review."
            else:
                self.started.set()
                await self.release.wait()
                cancellation.raise_if_cancelled()
                answer = "The fixture finished the held turn."
            yield ModelEvent(ModelEventKind.TEXT_DELTA, answer)
        yield ModelEvent(ModelEventKind.COMPLETED)


class FixtureTts(Tts):
    capabilities = SpeechCapabilities(voice_enumeration=True)
    cached_voices = (
        SpeechVoice("Fixture English", "en-US", "female"),
        SpeechVoice("Fixture Castilian", "es-ES", "female"),
    )
    last_selection = None

    async def synthesize(self, text, *, voice, language, cancellation):
        self.last_selection = select_voice(
            self.cached_voices, language, voice, self.cached_voices[0]
        )
        async for frame in super().synthesize(
            text, voice=voice, language=language, cancellation=cancellation
        ):
            yield frame


class FixtureOutput(Output):
    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.action = self.hold_first

    async def hold_first(self):
        if self.calls == 1:
            self.started.set()
            await self.release.wait()


class OwnerObserver(Observer):
    def __init__(self):
        super().__init__()
        self.errors = []
        self.warnings = []

    def attach(self, page):
        super().attach(page)
        page.on("pageerror", lambda error: self.errors.append(str(error)))

        def console(message):
            if message.type == "error":
                self.errors.append(message.text)
            elif message.type == "warning":
                self.warnings.append(message.text)

        page.on("console", console)


def evidence_root(fallback, name):
    target = Path(os.getenv("SAM_S26_OWNER_EVIDENCE", fallback)) / name
    target.mkdir(parents=True, exist_ok=True)
    return target


@asynccontextmanager
async def owner_window(
    root,
    target,
    label,
    *,
    provider=None,
    model=MODEL,
    observer=None,
    tts=None,
    output=None,
    preview=False,
    workspace_proposals=False,
    memory_retrieval=None,
    backup_directory=None,
):
    owner = OwnerSession()
    observer = observer or OwnerObserver()
    provider = provider or FixtureProvider()
    runtime = SamRuntime(
        provider,
        RuntimeConfig(
            root,
            port=0,
            model=model,
            state_db=root / "state.sqlite3",
            memory_db=root / "memory.sqlite3",
            memory_backup_dir=backup_directory,
            console_git_status_preview=preview,
            workspace_proposals=workspace_proposals,
        ),
        owner_session=owner,
        profile_checker=getattr(provider, "check", None),
        tts=tts,
        audio_output=output,
        memory_retrieval=memory_retrieval,
    )
    events = []
    runtime.events.add_observer(events.append)
    window = None
    facts = {}
    try:
        await runtime.start()
        window = TracedWindow(root, owner, observer=observer, core_port=runtime.bridge.port)
        assert await window.open("http://127.0.0.1:8766")
        page = window._page
        await observer.wait(lambda row: row["type"] == "system.ready", deadline_s=15)
        frames = [row["type"] for row in observer.records]
        assert frames.index("sam.owner.challenge") < frames.index("sam.owner.authenticate")
        assert frames.index("sam.owner.accepted") < frames.index("system.ready")
        assert runtime.bridge.connected.is_set()
        manifest = json.loads((window.assets / "assets" / "sam-build.json").read_text("utf-8"))
        browser_source = await page.locator("html").get_attribute("data-sam-ui-source")
        assert browser_source == manifest["sourceDigestSha256Lf"]
        facts.update(
            source=browser_source,
            commit=manifest["sourceCommit"],
            index_sha256=sha256((window.assets / "index.html").read_bytes()).hexdigest(),
            browser_version=window._context.browser.version,
            user_agent=await page.evaluate("navigator.userAgent"),
            authenticated=True,
        )
        yield runtime, window, observer, events
    except Exception:
        if window is not None and window._page is not None and not window._page.is_closed():
            try:
                await window._page.screenshot(
                    path=str(target / f"{label}-failure.png"), timeout=1500
                )
            except Exception:
                pass
        raise
    finally:
        try:
            if window is not None:
                await window.aclose()
                facts["window_closed"] = window._driver is None and window._context is None
        finally:
            cleanup = await runtime.close()
            facts.update(
                cleanup=cleanup.state.value,
                connections=observer.connections,
                application_errors=observer.errors,
                warnings=observer.warnings,
            )
            save_json(target / f"{label}-window.json", facts)
            save_json(target / f"{label}-wire.json", list(observer.records))
        assert cleanup.state is CleanupState.COMPLETED
    assert not observer.errors


async def quit_owner(runtime, page, observer):
    system = await controls(page, "System")
    await system.get_by_role("button", name="Quit Sam", exact=True).click()
    await (
        page.get_by_role("dialog", name="Quit Sam?")
        .get_by_role("button", name="Confirm quit", exact=True)
        .click()
    )
    await asyncio.wait_for(runtime.shutdown_requested.wait(), 10)
    await observer.wait(lambda row: row["type"] == "system.stopping", deadline_s=10)
    await expect(page.get_by_role("heading", name="Shutdown requested")).to_be_visible()


async def submit(page, question):
    composer = page.get_by_role("textbox", name="Text request", exact=True)
    await composer.fill(question)
    await page.get_by_role("button", name="Send", exact=True).click()
    await expect(composer).to_have_value("")


@pytest.mark.skipif(
    os.environ.get("SAM_S30_OWNER_WORKSPACE") != "1", reason="Opt-in S30 owner flow"
)
def test_s30_owner_reviewed_workspace_and_language(tmp_path):
    multi_observation = os.environ.get("SAM_S32_OWNER_WORKSPACE") == "1"

    class WorkspaceProvider(FixtureProvider):
        async def stream_chat(self, messages, tools, *, model, cancellation):
            assert model == MODEL
            question = messages[-1].content
            attached = [
                message for message in messages if message.name == "sam_workspace_observation"
            ]
            if attached:
                assert not tools
                (message,) = attached
                context = json.loads(message.content)
                if multi_observation:
                    assert context["type"] == "sam.workspace.observations"
                    assert [row["path"] for row in context["observations"]] == [
                        "fixture.txt",
                        "comparison.txt",
                    ]
                    assert all(len(row["excerpt"]) <= 320 for row in context["observations"])
                else:
                    assert context["type"] == "sam.workspace.observation"
                yield ModelEvent(ModelEventKind.TEXT_DELTA, "Workspace observation received.")
            elif question == "Suggest an inspection" and not any(
                message.role is MessageRole.TOOL for message in messages
            ):
                assert "workspace.propose" in {schema.name for schema in tools}
                yield ModelEvent(
                    ModelEventKind.TOOL_CALL,
                    payload={
                        "id": "workspace-owner-fixture",
                        "function": {
                            "name": "workspace.propose",
                            "arguments": {
                                "steps": [
                                    {
                                        "capability": "files.read",
                                        "path": "fixture.txt",
                                        "start_line": 1,
                                    },
                                ]
                            },
                        },
                    },
                )
            else:
                yield ModelEvent(ModelEventKind.TEXT_DELTA, "Review the suggested Console step.")
            yield ModelEvent(ModelEventKind.COMPLETED)

    async def scenario():
        (tmp_path / "fixture.txt").write_text("S30 disposable observation", encoding="utf-8")
        if multi_observation:
            (tmp_path / "comparison.txt").write_text(
                "S32 comparison " + "x" * 400, encoding="utf-8"
            )
        target = evidence_root(tmp_path, "s30-workspace-language")
        async with owner_window(
            tmp_path, target, "owner", provider=WorkspaceProvider(), workspace_proposals=True
        ) as (
            runtime,
            window,
            observer,
            events,
        ):
            page = window._page
            composer = page.get_by_role("textbox", name="Text request", exact=True)
            await composer.fill("Responde en castellano")
            await page.get_by_role("button", name="Review as reply-language preference").click()
            await page.get_by_role("button", name="Load preferences", exact=True).click()
            await page.get_by_role("button", name="Prepare reply-language change").click()
            await expect(page.get_by_label("Reply language", exact=True)).to_have_value("es-ES")
            assert runtime._conversation_preferences().reply_language == "auto"
            await page.get_by_role("button", name="Save preferences").click()
            await expect(
                page.get_by_text("Saved for the next response. No restart required.")
            ).to_be_visible()
            assert runtime._conversation_preferences().reply_language == "es-ES"
            assert not runtime.state.recent()
            await composer.fill("Da más detalles")
            await page.get_by_role("button", name="Review as response-detail preference").click()
            await expect(
                page.get_by_text("Suggested response detail from your draft: Detailed.")
            ).to_be_visible()
            await page.get_by_role("button", name="Prepare response-detail change").click()
            assert runtime._conversation_preferences().response_style == "standard"
            await page.get_by_role("button", name="Save preferences").click()
            await expect(
                page.get_by_text("Saved for the next response. No restart required.")
            ).to_be_visible()
            assert runtime._conversation_preferences().response_style == "detailed"

            await submit(page, "Suggest an inspection")
            await wait_text(page, "Review the suggested Console step.")
            await page.get_by_role("button", name="Console", exact=True).click()
            console = page.get_by_role("region", name="Sam Console", exact=True)
            await console.get_by_role("button", name="Review workspace proposal from Sam").click()
            assert not any(event.type == "capability.state" for event in events)
            await console.get_by_role("button", name="Submit this step").click()
            await console.get_by_role("button", name="Select observed excerpt").click()
            await expect(
                page.get_by_text("Next request includes an observed excerpt", exact=False)
            ).to_be_visible()
            if multi_observation:
                await console.get_by_label("Action", exact=True).select_option("files.read")
                await console.get_by_label("Workspace path", exact=True).fill("comparison.txt")
                await console.get_by_role("button", name="Run action", exact=True).click()
                await console.get_by_role(
                    "button",
                    name="Select observed excerpt",
                    exact=True,
                    pressed=False,
                ).click()
                selected = page.get_by_role("list", name="Selected workspace observations")
                await expect(selected.get_by_role("listitem")).to_have_count(2)
                await expect(selected).to_contain_text("fixture.txt")
                await expect(selected).to_contain_text("comparison.txt")
                await capture(page, target / "console-observations.png")
            await submit(page, "Explain my attached excerpt")
            await wait_text(page, "Workspace observation received.")
            await expect(
                page.get_by_role("list", name="Selected workspace observations")
            ).to_be_hidden()
            assert not any(
                "S30 disposable observation" in item.content for item in runtime.state.recent()
            )
            assert all(
                item.content != "Workspace observation received."
                for item in runtime.state.recent(for_context=True)
            )
            await page.get_by_role("button", name="Console", exact=True).click()
            await console.get_by_label("Action", exact=True).select_option("files.list")
            await console.get_by_label("Workspace path", exact=True).fill(".")
            await console.get_by_role("button", name="Run action", exact=True).click()
            follow_up = console.get_by_role(
                "button", name="Prepare file inspection for fixture.txt"
            )
            await expect(follow_up).to_be_visible()
            listing = observer.command("control.capability.execute")
            await follow_up.click()
            await expect(console.get_by_label("Workspace path", exact=True)).to_have_value(
                "fixture.txt"
            )
            assert observer.command("control.capability.execute") == listing
            await console.get_by_role("button", name="Run action", exact=True).click()
            result = console.locator("article").filter(has_text="Inspect file or directory")
            await expect(result).to_contain_text("fixture.txt")
            await quit_owner(runtime, page, observer)

    asyncio.run(scenario())


async def wait_text(page, content):
    await expect(page.locator(".transcript__line--assistant").last).to_contain_text(content)


def saved_turns(runtime):
    rows = runtime.state.read_conversation(runtime.session_id).history
    return [(row.role, row.content, row.turn_id) for row in rows]


async def speech_preferences(page):
    panel = await controls(page, "Conversation")
    details = panel.locator("details").filter(
        has=page.get_by_text("Reply language, speech voice and persona", exact=True)
    )
    if await details.get_attribute("open") is None:
        await details.locator("summary").click()
    load = details.get_by_role("button", name=re.compile("^(Load|Refresh) preferences$"))
    await load.click()
    await expect(details.get_by_label("Reply language", exact=True)).to_be_editable()
    return details


async def save_speech_preference(details, language, voice):
    await details.get_by_label("Reply language", exact=True).fill(language)
    await details.get_by_label("Preferred speech voice").select_option(voice)
    await details.get_by_role("button", name="Save preferences", exact=True).click()
    await expect(
        details.get_by_text("Saved for the next response. No restart required.", exact=True)
    ).to_be_visible()


async def profile_settings(page):
    system = await controls(page, "System")
    profiles = system.locator("details").filter(
        has=page.get_by_text("Connection profiles", exact=True)
    )
    if await profiles.get_attribute("open") is None:
        await profiles.locator("summary").click()
    await expect(profiles.get_by_label("Saved profiles")).to_be_visible()
    return profiles


async def show_memory(page):
    await page.get_by_role("button", name="Memory", exact=True).click()
    return page.get_by_role("region", name="Sam Memory", exact=True)


async def search_memory(memory, query):
    await memory.get_by_label("Search memory").fill(query)
    await memory.get_by_role("button", name="Search / refresh", exact=True).click()


async def make_proposal(runtime, page, target):
    await submit(page, PROPOSE)
    approval = page.get_by_role("button", name="Allow", exact=True)
    await expect(approval).to_be_visible()
    await approval.click(trial=True)
    await capture(page, target / "memory-approval-reachable.png")
    await approval.click()
    await wait_text(page, "I prepared an observatory proposal for review.")
    await asyncio.wait_for(runtime._active_done.wait(), 5)
    await submit(page, RECALL)
    await wait_text(page, ABSENT)
    await asyncio.wait_for(runtime._active_done.wait(), 5)

    memory = await show_memory(page)
    await expect(memory.get_by_text("No saved memories in this view.")).to_be_visible()
    await memory.get_by_role("button", name="Proposals to review").click()
    row = memory.locator("article")
    await expect(row).to_contain_text("Pending review")
    await expect(row.get_by_role("button", name="Approve as written")).to_have_count(0)
    await row.get_by_role("button", name="Review proposal", exact=True).click()
    await expect(row.get_by_label("Correct memory")).to_have_value(PROPOSAL)
    await capture(page, target / "memory-proposal-inspected.png")
    await row.get_by_role("button", name="Approve as written", exact=True).click()
    await expect(memory.get_by_text("No proposals waiting for review.")).to_be_visible()
    await memory.get_by_role("button", name="Saved memories", exact=True).click()
    await expect(row).to_contain_text("Saved · reviewed")
    await row.get_by_role("button", name="Inspect / correct", exact=True).click()
    await row.get_by_label("Correct memory").fill(CORRECTION)
    await row.get_by_role("button", name="Save correction", exact=True).click()
    await expect(row).to_contain_text(CORRECTION)
    await row.get_by_role("button", name="Inspect / correct", exact=True).click()
    await expect(row).to_contain_text("Revision 3")
    await row.get_by_role("button", name="Close entry", exact=True).click()
    await search_memory(memory, "Amber Ridge")
    await expect(memory.get_by_text("No matching memories.", exact=True)).to_be_visible()
    await search_memory(memory, "Violet Ridge")
    await expect(row).to_contain_text(CORRECTION)
    await memory.get_by_role("button", name="Close Sam Memory", exact=True).click()
    stored = runtime.memory.list(runtime.memory.owner_id, review="reviewed")
    assert [(record.content, record.revision) for record in stored] == [(CORRECTION, 3)]
    return stored[0].id


def test_s26_owner_profiles_bilingual_delivery_and_memory_persist(tmp_path):
    async def scenario():
        target = evidence_root(tmp_path, "continuity")
        first, tts, output = FixtureProvider(), FixtureTts(), FixtureOutput()
        async with asyncio.timeout(140):
            async with owner_window(
                tmp_path, target, "initial", provider=first, tts=tts, output=output
            ) as (runtime, window, observer, events):
                page = window._page
                await page.get_by_role("button", name="Console", exact=True).click()
                console = page.get_by_role("region", name="Sam Console", exact=True)
                await expect(console.get_by_label("Action")).to_be_visible()
                await expect(
                    console.locator('option[value="console.git_status_preview"]')
                ).to_have_count(0)
                await console.get_by_role("button", name="Close Sam Console", exact=True).click()
                panel = await controls(page, "Conversation")
                recognition = panel.get_by_label("Recognition language", exact=True)
                await recognition.select_option("en")
                await expect(recognition).to_have_value("en")
                details = await speech_preferences(page)
                await save_speech_preference(details, "es-ES", "Fixture Castilian")
                assert runtime.state.recognition_language() == "en"
                await capture(page, target / "preferences-saved.png")

                await submit(page, ES_QUESTION)
                await asyncio.wait_for(output.started.wait(), 10)
                await wait_text(page, ES_ANSWER)
                first_rows = saved_turns(runtime)
                assert [(role, text) for role, text, _ in first_rows] == [
                    ("user", ES_QUESTION),
                    ("assistant", ES_ANSWER),
                ]
                stop = page.get_by_role("button", name="Stop speaking", exact=True)
                await expect(stop).to_be_enabled()
                await stop.click()
                await expect(
                    page.get_by_text("Saved text · speech stopped", exact=True)
                ).to_be_visible()
                output.release.set()
                await asyncio.wait_for(runtime._active_done.wait(), 8)
                assert saved_turns(runtime) == first_rows

                details = await speech_preferences(page)
                await expect(details).to_contain_text("Fixture Castilian")
                await expect(recognition).to_have_value("en")
                await save_speech_preference(details, "en-US", "Fixture English")
                await submit(page, EN_QUESTION)
                await wait_text(page, EN_ANSWER)
                await asyncio.wait_for(runtime._active_done.wait(), 8)
                bilingual = saved_turns(runtime)
                assert [(role, text) for role, text, _ in bilingual] == [
                    ("user", ES_QUESTION),
                    ("assistant", ES_ANSWER),
                    ("user", EN_QUESTION),
                    ("assistant", EN_ANSWER),
                ]
                assert bilingual[0][2] == bilingual[1][2] != bilingual[2][2] == bilingual[3][2]
                assert [(call[1], call[2]) for call in tts.calls] == [
                    ("Fixture Castilian", "es-ES"),
                    ("Fixture English", "en-US"),
                ]
                selected_voices = [
                    {"turn": event.turn_id, **event.payload["tts_selection"]["voice"]}
                    for event in events
                    if event.type == "component.health" and event.payload.get("tts_selection")
                ]
                assert [
                    (voice["turn"], voice["voice_id"], voice["locale"]) for voice in selected_voices
                ] == [
                    (bilingual[0][2], "Fixture Castilian", "es-ES"),
                    (bilingual[2][2], "Fixture English", "en-US"),
                ]
                speech_events = [
                    {
                        "type": event.type,
                        "turn": event.turn_id,
                        "generation": event.generation_id,
                        "cancellation": event.cancellation_id,
                    }
                    for event in events
                    if event.type in {"tts.cancelled", "tts.completed", "model.completed"}
                ]
                speech_cancel = next(row for row in speech_events if row["type"] == "tts.cancelled")
                spanish_commit = next(
                    row
                    for row in speech_events
                    if row["type"] == "model.completed" and row["turn"] == bilingual[0][2]
                )
                assert speech_cancel["turn"] == spanish_commit["turn"]
                assert speech_cancel["generation"] == spanish_commit["generation"]
                assert speech_cancel["cancellation"] == spanish_commit["cancellation"]
                assert any(
                    row["type"] == "tts.completed" and row["turn"] == bilingual[2][2]
                    for row in speech_events
                )
                save_json(
                    target / "bilingual-delivery.json",
                    {
                        "selected_voices": selected_voices,
                        "terminal_events": speech_events,
                    },
                )
                await capture(page, target / "history-two-languages.png")

                profiles = await profile_settings(page)
                name = profiles.get_by_label("Profile name", exact=True)
                choices = profiles.get_by_label("Saved profiles", exact=True)
                await name.fill("S26 acceptance route")
                await profiles.get_by_role("button", name="Save current local route").click()
                await expect(profiles.get_by_text("Connection profile saved.")).to_be_visible()
                await choices.select_option(label="S26 acceptance route")
                profile_id = await choices.input_value()
                await name.fill(PROFILE)
                await profiles.get_by_role("button", name="Rename profile", exact=True).click()
                await expect(profiles.get_by_text("Connection profile renamed.")).to_be_visible()
                assert first.probes == 0
                record_id = await make_proposal(runtime, page, target)

                composer = page.get_by_role("textbox", name="Text request", exact=True)
                await composer.fill("S26 synthetic unsent private draft")
                session_id = runtime.session_id
                committed = saved_turns(runtime)
                assert len(committed) == 8
                await quit_owner(runtime, page, observer)

            second = FixtureProvider()
            second.available = False
            async with owner_window(
                tmp_path, target, "restarted", provider=second, tts=FixtureTts(), output=Output()
            ) as (runtime, window, observer, _):
                page = window._page
                assert runtime.session_id == session_id
                assert saved_turns(runtime) == committed
                history = page.get_by_role("region", name="Conversation history", exact=True)
                if not await history.is_visible():
                    await page.get_by_role("button", name="History", exact=True).click()
                await expect(history.locator(".transcript__line")).to_have_count(len(committed))
                for index, (role, text, _) in enumerate(committed):
                    row = history.locator(".transcript__line").nth(index)
                    await expect(row).to_have_class(re.compile(f"transcript__line--{role}"))
                    await expect(row).to_contain_text(text)
                await expect(
                    page.get_by_role("textbox", name="Text request", exact=True)
                ).to_have_value("")
                save_json(
                    target / "history-before-and-after.json", {"rows": committed, "matched": True}
                )

                details = await speech_preferences(page)
                await expect(details.get_by_label("Reply language", exact=True)).to_have_value(
                    "en-US"
                )
                await expect(details.get_by_label("Preferred speech voice")).to_have_value(
                    "Fixture English"
                )
                await expect(page.get_by_label("Recognition language", exact=True)).to_have_value(
                    "en"
                )

                profiles = await profile_settings(page)
                choices = profiles.get_by_label("Saved profiles", exact=True)
                await expect(profiles.get_by_text("No saved profile is active.")).to_be_visible()
                await choices.select_option(label=PROFILE)
                assert await choices.input_value() == profile_id
                assert second.probes == 0
                activate = profiles.get_by_role("button", name="Activate profile", exact=True)
                await activate.click()
                await expect(
                    profiles.get_by_text("Saved local endpoint or model is unavailable")
                ).to_be_visible()
                await expect(profiles.get_by_text("No saved profile is active.")).to_be_visible()
                await capture(page, target / "profile-unavailable.png")
                second.available = True
                await activate.click()
                await expect(profiles.get_by_text(f"{PROFILE} is active.")).to_be_visible()
                assert runtime._committed_inference_target().profile_id == profile_id
                assert second.probes == 2

                await submit(page, "Hold the fixture turn for the route switch check.")
                await asyncio.wait_for(second.started.wait(), 5)
                profiles = await profile_settings(page)
                await profiles.get_by_label("Saved profiles", exact=True).select_option(
                    label=PROFILE
                )
                await expect(
                    profiles.get_by_role("button", name="Activate profile", exact=True)
                ).to_be_disabled()
                await expect(
                    profiles.get_by_text("Finish the current response to switch profiles.")
                ).to_be_visible()
                await capture(page, target / "profile-switch-during-response.png")
                assert second.probes == 2
                second.release.set()
                await asyncio.wait_for(runtime._active_done.wait(), 8)

                rolled_forward = runtime.memory.get(runtime.memory.owner_id, record_id)
                assert rolled_forward.content == CORRECTION and rolled_forward.revision == 3
                await submit(page, RECALL)
                await wait_text(page, CORRECTION)
                await asyncio.wait_for(runtime._active_done.wait(), 8)
                s28 = os.environ.get("SAM_S28_OWNER_WORKSPACE") == "1"
                if s28:
                    saved = await open_s28_saved_history(page)
                    attribution = saved.get_by_text(
                        "Memory supplied to this response (1)", exact=True
                    )
                    await expect(attribution).to_have_count(1)
                    await attribution.click()
                    await expect(
                        saved.get_by_label("Available Memory references at last refresh")
                    ).to_contain_text(record_id)
                    await saved.get_by_role("button", name="Return to live conversation").click()
                memory = await show_memory(page)
                row = memory.locator("article")
                await expect(row).to_contain_text(CORRECTION)
                await row.get_by_role("button", name="Delete", exact=True).click()
                await expect(row).to_have_count(1)
                await row.get_by_role("button", name="Confirm permanent delete").click()
                await expect(memory.get_by_text("No saved memories in this view.")).to_be_visible()
                await memory.get_by_role("button", name="Close Sam Memory", exact=True).click()
                await submit(page, RECALL)
                await wait_text(page, ABSENT)
                await asyncio.wait_for(runtime._active_done.wait(), 8)
                assert not runtime.memory.list(runtime.memory.owner_id, review="reviewed")
                if s28:
                    saved = await open_s28_saved_history(page)
                    attribution = saved.get_by_text(
                        "Memory supplied to this response (1)", exact=True
                    )
                    await expect(attribution).to_have_count(1)
                    await attribution.click()
                    await expect(
                        saved.get_by_text("Some supplied revisions are no longer available.")
                    ).to_be_visible()
                    await expect(saved.get_by_text(record_id, exact=True)).to_have_count(0)
                    await saved.get_by_role("button", name="Return to live conversation").click()
                    await s28_inspection_plan(runtime, page)
                save_json(
                    target / "workspace.json",
                    {
                        "profile_id": profile_id,
                        "inventory_checks": second.probes,
                        "memory_id": record_id,
                        "corrected_revision_restarted": rolled_forward.revision,
                        "recall_after_delete": "no reviewed memory",
                    },
                )
                await quit_owner(runtime, page, observer)

    asyncio.run(scenario())


async def open_s28_saved_history(page):
    live = page.get_by_role("region", name="Conversation history", exact=True)
    if not await live.is_visible():
        await page.get_by_role("button", name="History", exact=True).click()
    await live.get_by_role("button", name=re.compile(r"Inspect (older )?saved history")).click()
    return page.get_by_role("region", name="Saved history inspection", exact=True)


async def s28_inspection_plan(runtime, page):
    note = runtime.config.workspace_root / "s28-fixture.txt"
    note.write_text("fixture marker\nnext line\n", encoding="utf-8")
    await page.get_by_role("button", name="Console", exact=True).click()
    panel = page.get_by_role("region", name="Sam Console", exact=True)
    await panel.get_by_label("Action").select_option("files.search")
    await panel.get_by_label("Text to find", exact=True).fill("fixture marker")
    await panel.get_by_role("button", name="Run action", exact=True).click()
    await panel.get_by_role("button", name="Review inspection plan").click()
    plan = panel.get_by_role("region", name="Workspace inspection plan", exact=True)
    await expect(plan.get_by_text("Pending review", exact=True)).to_have_count(2)
    await plan.get_by_role("button", name="Submit this step", exact=True).click()
    await expect(plan.get_by_text("Completed", exact=True)).to_have_count(1)
    await expect(plan.get_by_text("Pending review", exact=True)).to_have_count(1)
    replacement = note.with_suffix(".replacement")
    replacement.write_text("replacement\n", encoding="utf-8")
    replacement.replace(note)
    await plan.get_by_role("button", name="Submit this step", exact=True).click()
    await expect(plan.get_by_text("Failed", exact=True)).to_be_visible()
    await expect(plan.get_by_text("Plan stopped at an unresolved step.")).to_be_visible()
    await expect(plan.get_by_role("button", name="Submit this step", exact=True)).to_have_count(0)


async def console_reviews(runtime, page, observer, events, target):
    await page.get_by_role("button", name="Console", exact=True).click()
    panel = page.get_by_role("region", name="Sam Console", exact=True)
    await panel.get_by_label("Action").select_option("console.git_status_preview")
    review = panel.get_by_role("button", name="Review simulation", exact=True)
    before = panel.locator("article")
    for count, (decision, terminal) in enumerate(
        [
            ("Approve simulation", "Simulation complete"),
            ("Reject simulation", "Rejected or review expired"),
            ("Request cancellation", "Cancelled"),
        ],
        1,
    ):
        await review.click()
        await expect(before).to_have_count(count)
        row = before.first
        await expect(row).to_contain_text("Awaiting review")
        await expect(row.locator("p code")).to_have_text(str(runtime.config.workspace_root))
        await expect(row).to_contain_text("Git execution is disabled.")
        await expect(row.locator("pre")).to_contain_text("--untracked-files=no")
        await row.get_by_role("button", name=decision, exact=True).click()
        await expect(row.locator("output")).to_have_text(terminal)
    result = next(
        event.payload["result"]
        for event in events
        if event.type == "capability.state"
        and event.payload.get("capability") == "console.git_status_preview"
        and event.payload.get("state") == "completed"
    )
    assert result["mode"] == "simulation"
    assert result["process_started"] is result["workspace_inspected"] is False
    await review.click()
    pending = before.first
    await expect(pending).to_contain_text("Awaiting review")
    terminals_before = len([row for row in observer.records if row["type"] == "system.ready"])
    for peer in tuple(runtime.bridge._server.connections):
        await peer.close()
    await observer.wait(
        lambda _: sum(row["type"] == "system.ready" for row in observer.records) > terminals_before,
        deadline_s=10,
    )
    await expect(pending.locator("output")).to_have_text("Outcome not confirmed")
    await expect(pending.get_by_role("button", name="Approve simulation")).to_have_count(0)
    assert not runtime.approvals.pending and not runtime.owner_actions.active
    await capture(page, target / "console-results-and-reconnect.png")
    await panel.get_by_role("button", name="Close Sam Console", exact=True).click()
    await expect(page.get_by_role("button", name="Console", exact=True)).to_be_focused()
    save_json(
        target / "console-simulation.json",
        {
            "simulation": result,
            "rejected": True,
            "cancelled": True,
            "reconnected": observer.connections,
            "pending_retired": True,
        },
    )


async def window_geometry(window, target):
    page = window._page
    cdp = await window._context.new_cdp_session(page)
    app = await cdp.send("Browser.getWindowForTarget")
    window_id = app["windowId"]

    async def bounds():
        reply = await cdp.send("Browser.getWindowBounds", {"windowId": window_id})
        return reply["bounds"]

    async def resize(new_bounds):
        await cdp.send("Browser.setWindowBounds", {"windowId": window_id, "bounds": new_bounds})

    appearance = await controls(page, "Appearance")
    initial = await bounds()
    await resize({"windowState": "maximized"})
    maximized = await bounds()
    assert maximized["windowState"] == "maximized", maximized
    assert not await page.evaluate("Boolean(document.fullscreenElement)")
    await capture(page, target / "native-maximized.png")
    await resize({"windowState": "normal"})
    assert (await bounds())["windowState"] == "normal"

    fullscreen = appearance.get_by_role("button", name="Toggle fullscreen", exact=True)
    await fullscreen.focus()
    tooltip = page.get_by_role("tooltip").filter(has_text="Enter or leave fullscreen")
    await expect(tooltip).to_be_visible()
    await page.keyboard.press("Escape")
    await expect(tooltip).to_be_hidden()
    await expect(fullscreen).to_be_focused()
    await fullscreen.click()
    await page.wait_for_function("Boolean(document.fullscreenElement)", timeout=7000)
    await expect(
        appearance.get_by_role("button", name="Exit fullscreen", exact=True)
    ).to_have_attribute("aria-pressed", "true")
    native_while_fullscreen = await bounds()
    await capture(page, target / "document-fullscreen.png")
    await page.keyboard.press("Escape")
    await page.wait_for_function("!document.fullscreenElement", timeout=7000)
    await expect(fullscreen).to_have_attribute("aria-pressed", "false")

    layouts = []
    for width, height in [(560, 550), (820, 720)]:
        await resize({"width": width, "height": height})
        await page.wait_for_function("w => Math.abs(outerWidth - w) < 10", arg=width, timeout=7000)
        facts = await page.evaluate("""() => {
          const check = (selector) => {
            const node = document.querySelector(selector);
            const {left, top, right, bottom, width, height} = node.getBoundingClientRect();
            const hit = document.elementFromPoint(left + width / 2, top + height / 2);
            return {left, top, right, bottom, width, height, receivesPointer: node.contains(hit)};
          };
          return {width:innerWidth, height:innerHeight, controls:check('.controls'),
            composer:check('.controls__request input'), send:check('.controls__request button')};
        }""")
        for key in ("composer", "send"):
            control = facts[key]
            assert 0 <= control["top"] < control["bottom"] <= facts["height"], facts
            assert 0 <= control["left"] < control["right"] <= facts["width"], facts
            assert control["receivesPointer"], facts
        layouts.append(facts)
        await capture(page, target / f"layout-{width}-{height}.png")
        if width == 560:
            await submit(page, ES_QUESTION)
            await wait_text(page, ES_ANSWER)
            await capture(page, target / "compact-typed-history.png")
            await controls(page, "Appearance")
    save_json(
        target / "window-layout.json",
        {
            "initial": initial,
            "maximized": maximized,
            "native_during_document_fullscreen": native_while_fullscreen,
            "document_exit": "Escape",
            "layouts": layouts,
        },
    )


def test_s26_owner_console_fullscreen_and_layout(tmp_path):
    async def scenario():
        target = evidence_root(tmp_path, "console-layout")
        async with (
            asyncio.timeout(90),
            owner_window(tmp_path, target, "owner", preview=True) as (
                runtime,
                window,
                observer,
                events,
            ),
        ):
            page = window._page
            await console_reviews(runtime, page, observer, events, target)
            await window_geometry(window, target)
            conversation = await controls(page, "Conversation")
            gain = conversation.get_by_role("slider", name="Microphone gain")
            await expect(gain).to_be_enabled()
            geometry = await gain.bounding_box()
            assert geometry is not None
            await gain.scroll_into_view_if_needed()
            await gain.click(position={"x": geometry["width"] * 0.7, "y": geometry["height"] / 2})
            await observer.wait(
                lambda row: (
                    row["type"] == "control.acknowledged"
                    and row["payload"].get("command_type") == "control.audio_settings.set"
                ),
                deadline_s=8,
            )
            gain_value = runtime.state.audio_preferences()["input_gain"]
            assert 1.1 < gain_value < 1.9
            await expect(gain).to_have_value(str(round(gain_value * 100)))
            await capture(page, target / "real-pointer-microphone-gain.png")
            save_json(target / "pointer-audio.json", {"confirmed_input_gain": gain_value})
            await quit_owner(runtime, page, observer)

    asyncio.run(scenario())


def test_s37b_owner_ctrl_r_retains_preview_and_reauthenticates(tmp_path):
    async def scenario():
        target = evidence_root(tmp_path, "reload-preview")
        async with (
            asyncio.timeout(35),
            owner_window(tmp_path, target, "owner") as (runtime, window, observer, _),
        ):
            page = window._page
            appearance = await controls(page, "Appearance")
            cdp = await window._context.new_cdp_session(page)
            app = await cdp.send("Browser.getWindowForTarget")
            await cdp.send(
                "Browser.setWindowBounds",
                {"windowId": app["windowId"], "bounds": {"width": 560, "height": 550}},
            )
            await page.wait_for_function("Math.abs(outerWidth - 560) < 10", timeout=7000)
            fullscreen = appearance.get_by_role("button", name="Toggle fullscreen", exact=True)
            await page.keyboard.press("Tab")
            await fullscreen.focus()
            help_tip = page.get_by_role("tooltip").filter(has_text="Enter or leave fullscreen")
            await expect(help_tip).to_be_visible()
            await fullscreen.hover()
            await page.mouse.move(2, 2)
            await expect(help_tip).to_be_visible()
            assert await help_tip.evaluate("""node => {
                const {left, top, right, bottom} = node.getBoundingClientRect();
                return left >= 0 && top >= 0 && right <= innerWidth && bottom <= innerHeight;
            }""")
            await appearance.evaluate("node => node.closest('.controls').scrollTop = 10000")
            await expect(help_tip).to_be_hidden()
            await fullscreen.evaluate("button => button.blur()")
            await fullscreen.hover()
            await expect(help_tip).to_be_visible()
            await help_tip.hover()
            assert await help_tip.evaluate("tip => tip.matches(':hover')")
            await page.keyboard.press("Escape")
            await expect(help_tip).to_be_hidden()
            await expect(appearance).to_be_visible()
            await fullscreen.hover()
            await expect(help_tip).to_be_visible()
            await page.mouse.move(2, 2)
            await expect(help_tip).to_be_hidden()

            preview = appearance.get_by_label("Living Surface preview")
            await expect(preview).to_have_value("reference")
            await expect(preview).to_have_accessible_description(re.compile("survives reload"))
            await preview.select_option("thin-peels")
            await expect(appearance.get_by_role("slider", name="Atmosphere density")).to_have_count(
                0
            )
            await preview.select_option("rooted-films")
            await expect(preview).to_have_value("rooted-films")
            density = appearance.get_by_role("slider", name="Atmosphere density")
            await expect(density).to_have_accessible_description(re.compile("actually at High"))
            initial = await density.input_value()
            await density.focus()
            await density.press("Home")
            await expect(density).to_have_value("0")
            await appearance.get_by_role("button", name="Reset preview tuning").click()
            await expect(density).to_have_value(initial)
            await expect(preview).to_have_value("rooted-films")
            await capture(page, target / "compact-preview-controls.png")
            startup = page.get_by_role("complementary", name="Sam startup")
            await expect(startup).to_be_hidden()
            ready_count = sum(row["type"] == "system.ready" for row in observer.records)
            async with page.expect_navigation(wait_until="domcontentloaded"):
                await page.keyboard.press("Control+r")
            await observer.wait(
                lambda row: (
                    row["type"] == "system.ready"
                    and sum(entry["type"] == "system.ready" for entry in observer.records)
                    > ready_count
                ),
                deadline_s=12,
            )
            await expect(startup).to_be_hidden()
            appearance = await controls(page, "Appearance")
            await expect(appearance.get_by_label("Living Surface preview")).to_have_value(
                "rooted-films"
            )
            await capture(page, target / "preview-after-ctrl-r.png")
            await quit_owner(runtime, page, observer)

    asyncio.run(scenario())


def test_s39_owner_copy_memory_and_preview_comparison(tmp_path):
    async def scenario():
        target = evidence_root(tmp_path, "everyday")
        async with (
            asyncio.timeout(45),
            owner_window(tmp_path, target, "owner") as (runtime, window, observer, events),
        ):
            page = window._page
            await page.evaluate("document.activeElement?.blur()")
            await page.keyboard.press("Control+Alt+v")
            diagnostics = page.get_by_role("complementary", name="Sam status and diagnostics")
            await diagnostics.get_by_text("Renderer & motion", exact=True).click()
            q = diagnostics.get_by_test_id("orientation-q")
            await expect(q).to_be_visible()
            interaction = page.locator(".ambient-scene__interaction")
            hit = await interaction.evaluate("""node => {
              const {left, top, width, height} = node.getBoundingClientRect();
              const x = left + width * .30, y = top + height * .50;
              return document.elementFromPoint(x, y) === node ? {x, y} : null;
            }""")
            assert hit is not None
            await page.mouse.move(hit["x"], hit["y"])
            await page.mouse.down()
            await page.mouse.move(hit["x"] + 50, hit["y"], steps=5)
            await page.mouse.up()
            await expect(q).not_to_have_text("0.00 / 0.00 / 0.00 / 1.00")
            assert float((await q.inner_text()).split("/")[1]) > 0
            await expect(diagnostics.get_by_text("Inertia 0.00", exact=True)).to_be_visible(
                timeout=5000
            )
            save_json(
                target / "pointer.json",
                {
                    "positive_right_drag_yaw": True,
                    "settled": True,
                    "window": await page.evaluate(
                        "({width: innerWidth,height: innerHeight,dpr: devicePixelRatio})"
                    ),
                },
            )
            await diagnostics.get_by_role("button", name="Close diagnostics").click()
            await page.evaluate("""() => {
                window.samTestClipboard = { writes: [], rejected: false };
                Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
                    writeText: async text => {
                        if (window.samTestClipboard.rejected) throw new Error('test denied');
                        window.samTestClipboard.writes.push(text);
                    }
                }});
            }""")
            composer = page.get_by_role("textbox", name="Text request", exact=True)
            await composer.fill(ES_QUESTION)
            assert await composer.evaluate("""
              node => !node.dispatchEvent(new KeyboardEvent('keydown', {
                key: 'Enter', isComposing: true, cancelable: true, bubbles: true
              }))
            """)
            assert not saved_turns(runtime)
            await submit(page, ES_QUESTION)
            await wait_text(page, ES_ANSWER)
            await page.get_by_role("button", name="Copy response", exact=True).click()
            await expect(page.get_by_text("Copied.", exact=True)).to_be_visible()
            history = await open_s28_saved_history(page)
            copy = history.locator(".transcript__line--assistant").get_by_role(
                "button", name="Copy message", exact=True
            )
            await copy.click()
            assert await page.evaluate("window.samTestClipboard.writes") == [ES_ANSWER, ES_ANSWER]
            await page.evaluate("window.samTestClipboard.rejected = true")
            await copy.click()
            await expect(history.get_by_text("Copy failed.", exact=False)).to_be_visible()
            assert len(await page.evaluate("window.samTestClipboard.writes")) == 2
            await page.evaluate("window.samTestClipboard.rejected = false")

            nested = runtime.config.workspace_root / "guide"
            nested.mkdir()
            excerpt = "First line\nSegunda línea\n"
            (nested / "fixture.txt").write_bytes(excerpt.encode())
            await page.get_by_role("button", name="Console", exact=True).click()
            console = page.get_by_role("region", name="Sam Console", exact=True)
            await expect(page.get_by_role("complementary", name="Sam startup")).to_be_hidden()
            action = console.get_by_label("Action", exact=True)
            path = console.get_by_label("Workspace path", exact=True)
            run = console.get_by_role("button", name="Run action", exact=True)
            await action.select_option("files.read")
            await path.fill("guide/fixture.txt")
            await run.click()
            await console.get_by_role("button", name="Copy file excerpt", exact=True).click()
            assert (await page.evaluate("window.samTestClipboard.writes"))[-1] == excerpt
            await action.select_option("files.list")
            await path.fill("guide")
            await run.click()
            parent = console.get_by_role("button", name="Prepare parent listing", exact=True)
            await expect(parent).to_be_visible()
            before = len(events)
            await parent.click()
            await expect(path).to_have_value(".")
            await expect(path).to_be_focused()
            assert not any(event.type == "capability.state" for event in events[before:])
            await capture(page, target / "console-copy-and-parent.png")

            memory = await show_memory(page)
            await memory.get_by_text("Add a memory", exact=True).click()
            await memory.get_by_label("New memory", exact=True).fill("S39 synthetic lighthouse")
            await memory.get_by_role("button", name="Save memory", exact=True).click()
            await search_memory(memory, "lighthouse")
            await expect(memory.get_by_text("1 match on this page.", exact=True)).to_be_visible()
            await memory.get_by_text("Recall status", exact=True).click()
            await expect(
                memory.get_by_text("Keyword recall. Semantic recall is off.")
            ).to_be_visible()

            appearance = await controls(page, "Appearance")
            await expect(
                appearance.get_by_role("slider", name="Surface Flow")
            ).to_have_accessible_description(
                re.compile("Zero Surface Flow stops pigment transport")
            )
            preview = appearance.get_by_label("Living Surface preview")
            await preview.select_option("seamed-films")
            await expect(preview).to_have_accessible_description(re.compile("longer attachment"))
            density = appearance.get_by_role("slider", name="Atmosphere density")
            await density.focus()
            await density.press("Home")
            await preview.select_option("thin-peels")
            await preview.select_option("lifted-mist")
            await expect(density).to_have_value("0")
            await preview.select_option("seamed-films")
            await expect(density).to_have_value("0")
            await appearance.get_by_role("button", name="Reset preview tuning").click()
            await expect(density).not_to_have_value("0")
            await expect(preview).to_have_value("seamed-films")
            await capture(page, target / "appearance-comparison.png")
            preferences = await speech_preferences(page)
            await preferences.get_by_label("Assistant conversational name", exact=True).fill("Luna")
            await preferences.get_by_label("How Sam should address you", exact=True).fill("Lucía")
            await preferences.get_by_role("button", name="Save preferences", exact=True).click()
            await expect(preferences.get_by_text("Effective: Luna", exact=False)).to_be_visible()
            assert runtime._conversation_preferences().preferred_address == "Lucía"
            retained = page.get_by_label("Retained conversations", exact=True)
            await expect(retained).to_have_css("background-color", "rgb(16, 14, 12)")
            cdp = await window._context.new_cdp_session(page)
            app = await cdp.send("Browser.getWindowForTarget")
            await cdp.send(
                "Browser.setWindowBounds",
                {
                    "windowId": app["windowId"],
                    "bounds": {"width": 600, "height": 600},
                },
            )
            await page.wait_for_function("Math.abs(outerWidth - 600) < 10", timeout=7000)
            await retained.scroll_into_view_if_needed()
            await expect(retained).to_be_in_viewport()
            await capture(page, target / "personal-identity.png")
            assert [row[1] for row in saved_turns(runtime)] == [ES_QUESTION, ES_ANSWER]
            await quit_owner(runtime, page, observer)

    asyncio.run(scenario())


def test_s40_owner_instructions_and_attachment_recovery(tmp_path):
    class FixtureEmbedding:
        identity = EmbeddingIdentity("fixture-local", "synthetic-vector-model", "fixture-v1", 2)
        data_boundary = DataBoundary.LOCAL

        def __init__(self):
            self.batches = []

        async def embed_many(self, texts, *, cancellation, authorize=None):
            cancellation.raise_if_cancelled()
            if authorize:
                authorize()
            self.batches.append(texts)
            return [[1.0, 0.0] for _ in texts]

    async def scenario():
        target = evidence_root(tmp_path, "instructions-and-attachments")
        embedding = FixtureEmbedding()
        async with (
            asyncio.timeout(45),
            owner_window(
                tmp_path,
                target,
                "owner",
                workspace_proposals=True,
                memory_retrieval=HybridMemoryStrategy(embedding),
            ) as (
                runtime,
                window,
                observer,
                _events,
            ),
        ):
            page = window._page
            cdp = await window._context.new_cdp_session(page)
            app = await cdp.send("Browser.getWindowForTarget")
            await cdp.send(
                "Browser.setWindowBounds",
                {
                    "windowId": app["windowId"],
                    "bounds": {"width": 510, "height": 580},
                },
            )
            await page.wait_for_function("Math.abs(outerWidth - 510) < 10", timeout=7000)
            preferences = await speech_preferences(page)
            instructions = preferences.get_by_label("Personal instructions", exact=True)
            await expect(instructions).to_have_accessible_description(
                re.compile("cannot grant permissions")
            )
            await instructions.fill("Use my astronomy terminology.\nKeep examples practical.")
            await preferences.get_by_label("Conversational tone", exact=True).select_option("warm")
            save = preferences.get_by_role("button", name="Save preferences", exact=True)
            discard = preferences.get_by_role("button", name="Discard edits", exact=True)
            await expect(preferences.get_by_text("Unsaved edits.", exact=False)).to_be_visible()
            await save.scroll_into_view_if_needed()
            save_bounds = await save.bounding_box()
            discard_bounds = await discard.bounding_box()
            assert abs(save_bounds["y"] - discard_bounds["y"]) < 1
            await capture(page, target / "compact-pending-preference-actions.png")
            await save.click()
            reset = preferences.get_by_role("button", name="Reset personal instructions only")
            await expect(reset).to_be_enabled()
            assert runtime._conversation_preferences().persona.startswith("Use my astronomy")
            await expect(
                preferences.get_by_text("Saved for the next response.", exact=False)
            ).to_be_visible()
            original = await instructions.input_value()
            await instructions.fill("Disposable unsaved revision")
            await expect(preferences.get_by_text("Unsaved edits.", exact=False)).to_be_visible()
            await expect(reset).to_be_disabled()
            await instructions.fill(original)
            await expect(reset).to_be_enabled()
            await expect(save).to_be_disabled()
            await expect(discard).to_be_disabled()
            await capture(page, target / "compact-personal-instructions.png")
            await reset.click()
            await expect(instructions).to_have_value("")
            await expect(instructions).to_be_focused()
            await expect(preferences.get_by_label("Conversational tone", exact=True)).to_have_value(
                "warm"
            )

            assert runtime.memory is not None
            claim = "Disposable reviewed telescope memory"
            runtime.memory.create(
                runtime.memory.owner_id,
                kind="fact",
                scope="personal",
                content=claim,
                source_kind="owner",
                source_ref="fixture",
            )
            memory = await show_memory(page)
            await memory.get_by_text("Recall status", exact=True).click()
            await expect(
                memory.get_by_text("fixture-local / synthetic-vector-model")
            ).to_be_visible()
            await expect(
                memory.get_by_text("No local semantic snapshot", exact=False)
            ).to_be_visible()
            assert not embedding.batches
            await memory.get_by_role(
                "button", name="Refresh local semantic index", exact=True
            ).click()
            refreshed = memory.get_by_text("Local semantic snapshot refreshed.", exact=True)
            await expect(refreshed).to_be_visible()
            assert embedding.batches == [(claim,)]
            await capture(page, target / "explicit-local-refresh.png")

            for name in ("first", "second"):
                (runtime.config.workspace_root / f"{name}.txt").write_text(f"Disposable {name}")
            await page.get_by_role("button", name="Console", exact=True).click()
            console = page.get_by_role("region", name="Sam Console", exact=True)
            await console.get_by_label("Action", exact=True).select_option("files.read")
            for name in ("first", "second"):
                await console.get_by_label("Workspace path", exact=True).fill(f"{name}.txt")
                await console.get_by_role("button", name="Run action", exact=True).click()
                result = console.locator("article").filter(has_text=f"Disposable {name}")
                button = result.get_by_role("button", name="Select observed excerpt")
                await button.click()
                await expect(button).to_have_attribute("aria-pressed", "true")
            selected = page.get_by_role("list", name="Selected workspace observations")
            await expect(selected.get_by_role("listitem")).to_have_count(2)
            await expect(
                console.get_by_text("2 of 3 workspace excerpts selected", exact=False)
            ).to_be_visible()
            second = (
                console.locator("article")
                .filter(has_text="Disposable second")
                .get_by_role("button", name="Select observed excerpt")
            )
            await second.click()
            await expect(selected.get_by_role("listitem")).to_have_count(1)
            await second.click()
            await expect(selected.get_by_role("listitem")).to_have_count(2)

            # Simulate authority retiring the backing excerpts.
            runtime._workspace_attachments.clear()
            draft = page.get_by_role("textbox", name="Text request", exact=True)
            await draft.fill("Compare the two disposable observations")
            await page.get_by_role("button", name="Send", exact=True).click()
            await expect(
                page.get_by_text("Submission outcome not confirmed", exact=False)
            ).to_be_visible()
            await expect(draft).to_have_value("Compare the two disposable observations")
            await expect(selected.get_by_role("listitem")).to_have_count(2)
            assert not saved_turns(runtime)
            await page.get_by_role("button", name="Remove all workspace excerpts").click()
            await expect(draft).to_be_focused()
            await expect(selected).to_be_hidden()
            await quit_owner(runtime, page, observer)

    asyncio.run(scenario())
