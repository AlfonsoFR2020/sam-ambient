"""Real rendered owner panels, with disposable files/Memory and explicit barriers."""

import asyncio
import re

from playwright.async_api import expect

from tests.fixtures.r3_desktop import capture, controls, desktop, evidence_root, save_json


def test_r3_console_cancel_concurrency_and_unknown_reconnect(tmp_path):
    async def run():
        (tmp_path / "slow.txt").write_text("Slow synthetic text", encoding="utf-8")
        (tmp_path / "inert.txt").write_text(
            "<script>window.R3_PWNED=true</script>", encoding="utf-8"
        )
        target = evidence_root(tmp_path)
        entered, release = asyncio.Event(), asyncio.Event()
        try:
            async with asyncio.timeout(40), desktop(tmp_path) as (runtime, window, trace, errors):
                original = runtime.tool_executor.execute

                async def held(invocation, cancellation):
                    if (
                        invocation.tool_id == "files.read"
                        and invocation.arguments.get("path") == "slow.txt"
                    ):
                        entered.set()
                        await release.wait()
                    return await original(invocation, cancellation)

                runtime.tool_executor.execute = held
                page = window._page
                await page.get_by_role("button", name="Console", exact=True).click()
                panel = page.get_by_role("region", name="Sam Console", exact=True)
                await panel.get_by_label("Action").select_option("files.read")
                await panel.get_by_label("Workspace path").fill("slow.txt")
                await panel.get_by_role("button", name="Run action", exact=True).click()
                await asyncio.wait_for(entered.wait(), 3)
                await expect(panel.locator("article").first).to_contain_text("awaiting result")
                await panel.get_by_label("Workspace path").fill("inert.txt")
                await panel.get_by_role("button", name="Run action", exact=True).click()
                await expect(panel.locator("article").last).to_contain_text("Completed")
                assert not await page.evaluate("'R3_PWNED' in window")
                await panel.get_by_role("button", name="Request cancellation", exact=True).click()
                await trace.wait(
                    lambda row: (
                        row["type"] == "control.acknowledged"
                        and row.get("payload", {}).get("command_type")
                        == "control.capability.cancel"
                    ),
                    deadline_s=5,
                )
                release.set()
                await expect(panel.locator("article").filter(has_text="Cancelled")).to_have_count(1)
                await capture(page, target / "console-cancel-and-inert.png")
                entered.clear()
                release.clear()
                await panel.get_by_label("Workspace path").fill("slow.txt")
                await panel.get_by_role("button", name="Run action", exact=True).click()
                await asyncio.wait_for(entered.wait(), 3)
                prior = max(row["elapsed_ms"] for row in trace.records)
                for peer in tuple(runtime.bridge._server.connections):
                    await peer.close()
                release.set()
                await trace.wait(
                    lambda row: row["type"] == "system.ready" and row["elapsed_ms"] > prior,
                    deadline_s=5,
                )
                await expect(panel.locator("article").last).to_contain_text("Outcome not confirmed")
                assert sum(row["type"] == "control.capability.execute" for row in trace.trace) == 3
                await capture(page, target / "console-unknown-after-reconnect.png")
                await panel.get_by_role("button", name="Close Sam Console", exact=True).click()
                await expect(page.get_by_role("button", name="Console", exact=True)).to_be_focused()
                save_json(target / "console-wire.json", list(trace.trace))
                assert not errors
        finally:
            release.set()

    asyncio.run(run())


def test_r3_memory_pending_review_revision_and_revocation(tmp_path):
    async def run():
        target = evidence_root(tmp_path)
        entered, release = asyncio.Event(), asyncio.Event()
        try:
            async with asyncio.timeout(45), desktop(tmp_path) as (runtime, window, trace, errors):
                original = runtime.tool_executor.execute

                async def held(invocation, cancellation):
                    if invocation.tool_id == "memory.list" and not release.is_set():
                        entered.set()
                        await release.wait()
                    return await original(invocation, cancellation)

                runtime.tool_executor.execute = held
                page = window._page
                await page.get_by_role("button", name="Memory", exact=True).click()
                panel = page.get_by_role("region", name="Sam Memory", exact=True)
                await asyncio.wait_for(entered.wait(), 3)
                await expect(
                    panel.get_by_text("No saved memories in this view.", exact=True)
                ).to_have_count(0)
                await expect(panel.locator("output")).to_contain_text("awaiting result")
                await capture(page, target / "memory-pending.png")
                release.set()
                await expect(
                    panel.get_by_text("No saved memories in this view.", exact=True)
                ).to_be_visible()
                await panel.get_by_text("Add a memory", exact=True).click()
                await panel.get_by_label("New memory").fill(
                    "<img onerror=window.R3_PWNED=true> Synthetic preference"
                )
                assert not runtime.memory.list(runtime.memory.owner_id)
                await panel.get_by_role("button", name="Save memory", exact=True).click()
                await expect(panel.locator("article")).to_contain_text("reviewed")
                assert not await page.evaluate("'R3_PWNED' in window")
                row = runtime.memory.list(runtime.memory.owner_id)[0]
                await panel.get_by_role("button", name="Inspect / correct", exact=True).click()
                await expect(panel.get_by_label("Correct memory")).to_be_visible()
                await asyncio.to_thread(
                    runtime.memory.correct,
                    runtime.memory.owner_id,
                    row.id,
                    content="Concurrent owner correction",
                    expected_revision=row.revision,
                    action_ref="r3-concurrent-owner",
                )
                await panel.get_by_label("Correct memory").fill("Stale editor correction")
                await panel.get_by_role("button", name="Save correction", exact=True).click()
                await expect(
                    panel.locator("output").filter(has_text=re.compile("changed|refresh", re.I))
                ).to_be_visible()
                await capture(page, target / "memory-revision-conflict.png")
                await panel.get_by_role("button", name="Close entry", exact=True).click()
                proposed = await asyncio.to_thread(
                    runtime.memory.create,
                    runtime.memory.owner_id,
                    kind="fact",
                    scope="personal",
                    content="Proposed synthetic fact",
                    source_kind="model",
                    source_ref="r3-proposal",
                )
                await panel.get_by_role("button", name="Proposals to review", exact=True).click()
                proposal = panel.locator("article").filter(has_text="Proposed synthetic fact")
                await expect(proposal).to_contain_text("proposed")
                await proposal.get_by_role("button", name="Review proposal", exact=True).click()
                await panel.get_by_role("button", name="Approve as written", exact=True).click()
                await expect(proposal).to_have_count(0)
                await panel.get_by_role("button", name="Saved memories", exact=True).click()
                await expect(proposal).to_contain_text("reviewed")
                assert runtime.memory.get(runtime.memory.owner_id, proposed.id).review == "reviewed"
                await capture(page, target / "memory-reviewed.png")
                await panel.get_by_role("button", name="Close Sam Memory", exact=True).click()
                await expect(page.get_by_role("button", name="Memory", exact=True)).to_be_focused()
                system = await controls(page, "System")
                await system.get_by_role(
                    "button", name="Disable all capabilities", exact=True
                ).click()
                await page.get_by_role("button", name="Memory", exact=True).click()
                await expect(panel.locator("article")).to_have_count(0)
                await expect(
                    panel.get_by_role("button", name="Search / refresh", exact=True)
                ).to_be_disabled()
                await capture(page, target / "memory-authority-revoked.png")
                save_json(target / "memory-wire.json", list(trace.trace))
                assert not errors
        finally:
            release.set()

    asyncio.run(run())
