"""Opt-in S31 Memory supersession through the authenticated owner window."""

import asyncio
import os

import pytest
from playwright.async_api import expect

from sam_ambient.core.memory.retrieval import LexicalMemoryRetriever
from tests.browser.test_s26_owner_workspace import evidence_root, owner_window, quit_owner

pytestmark = pytest.mark.skipif(
    os.name != "nt"
    or os.environ.get("SAM_S26_OWNER_WINDOW") != "1"
    or os.environ.get("SAM_S31_OWNER_WORKSPACE") != "1",
    reason="Explicit Windows S31 owner-window acceptance",
)


def test_same_scope_memory_supersession_in_owner_window(tmp_path):
    async def scenario():
        target = evidence_root(tmp_path, "s31-memory-supersession")
        async with (
            asyncio.timeout(40),
            owner_window(tmp_path, target, "owner") as (runtime, window, observer, _events),
        ):
            store = runtime.memory
            assert store is not None
            older, replacement = (
                store.create(
                    store.owner_id,
                    kind="fact",
                    scope="personal",
                    content=content,
                    source_kind="owner",
                    source_ref="fixture",
                )
                for content in (
                    "Observatorio Cenit abre los lunes.",
                    "Observatorio Cenit abre los martes.",
                )
            )
            page = window._page
            await page.get_by_role("button", name="Memory", exact=True).click()
            panel = page.get_by_role("region", name="Sam Memory", exact=True)
            current = panel.locator("article").filter(has_text=replacement.content)
            await current.get_by_role("button", name="Inspect / correct").click()
            await current.get_by_role("button", name="Select for claim comparison").click()
            previous = panel.locator("article").filter(has_text=older.content)
            await previous.get_by_role("button", name="Inspect / correct").click()
            await previous.get_by_text("Compare saved claims", exact=True).click()
            await previous.get_by_role("button", name="Mark comparison unresolved").click()
            await expect(previous).to_contain_text("1 unresolved comparison")
            await previous.get_by_role("button", name="Inspect / correct").click()
            await previous.get_by_role("button", name="Compare linked claim").click()
            await previous.get_by_text("Compare saved claims", exact=True).click()
            await expect(
                previous.get_by_role("button", name="Clear unresolved mark")
            ).to_be_visible()
            assert store.get(store.owner_id, older.id).superseded_by is None
            await previous.get_by_role("button", name="Mark superseded").click()
            assert store.get(store.owner_id, older.id).superseded_by is None
            await previous.get_by_role("button", name="Confirm supersession").click()
            await expect(previous).to_contain_text("Superseded · excluded from recall")
            assert store.get(store.owner_id, older.id).superseded_by == replacement.id
            inspect_replacement = previous.get_by_role("button", name="Inspect replacement")
            await inspect_replacement.click()
            linked = previous.get_by_role("region", name="Linked replacement")
            await expect(linked).to_be_focused()
            await expect(linked).to_contain_text(replacement.content)
            await linked.get_by_role("button", name="Close replacement").click()
            await expect(linked).to_be_hidden()
            await expect(inspect_replacement).to_be_focused()
            entries = LexicalMemoryRetriever(store).retrieve(
                "Observatorio Cenit", scopes=("personal",)
            )
            assert [entry.record.id for entry in entries] == [replacement.id]
            await quit_owner(runtime, page, observer)

    asyncio.run(scenario())
