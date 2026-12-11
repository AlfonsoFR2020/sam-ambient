import { expect, test } from "@playwright/test";

test("owner memory surface keeps provenance, edits and deletion outside chat", async ({ page }) => {
  await page.goto("/?transport=browser");
  await page.evaluate(() => {
    let time = 1;
    let rows: Record<string, unknown>[] = [];
    window.addEventListener("sam-control-command", (event) => {
      const command = (event as CustomEvent).detail;
      const { capability, arguments: args } = command.payload;
      if (typeof capability !== "string" || !capability.startsWith("memory.")) return;
      let result: Record<string, unknown> = {};
      if (capability === "memory.create") {
        const record = {
          id: "memory-1",
          content: args.content,
          kind: args.kind,
          scope: args.scope,
          source_kind: "owner",
          source_ref: command.command_id,
          review: "reviewed",
          revision: 1,
          created_at: "2026-11-28T08:23:15.000000+00:00",
          updated_at: "2026-11-28T08:23:15.000000+00:00",
        };
        rows.push(record);
        result = { record };
      } else if (capability === "memory.list") result = { records: rows, has_more: false };
      else if (capability === "memory.get") result = { record: rows[0] };
      else if (capability === "memory.correct") {
        rows[0] = {
          ...rows[0],
          content: args.content,
          revision: 2,
          update_ref: command.command_id,
        };
        result = { record: rows[0] };
      } else if (capability === "memory.delete") {
        rows = [];
        result = { deleted: args.id };
      }
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: {
            protocol: 1,
            type: "capability.state",
            monotonic_ms: ++time,
            payload: { request_id: command.command_id, capability, state: "completed", result },
          },
        }),
      );
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: {
            protocol: 1,
            type: "control.acknowledged",
            monotonic_ms: ++time,
            payload: {
              command_id: command.command_id,
              command_type: command.type,
              status: "applied",
            },
          },
        }),
      );
    });
  });
  await page.getByRole("button", { name: "Memory", exact: true }).click();
  const memory = page.getByRole("region", { name: "Sam Memory", exact: true });
  await expect(memory.getByText("No saved memories in this view.")).toBeVisible();
  await memory.getByText("Add a memory", { exact: true }).click();
  await memory
    .getByLabel("New memory")
    .fill("<script>window.COMPROMISED=true</script> I prefer Spanish");
  await memory.getByRole("button", { name: "Save memory" }).click();
  await expect(memory.locator("article")).toContainText("reviewed");
  await expect(
    memory
      .locator("article")
      .locator("dd")
      .filter({ hasText: /^Owner$/ }),
  ).toBeVisible();
  expect(await page.evaluate(() => "COMPROMISED" in window)).toBe(false);
  await memory.getByRole("button", { name: "Inspect / correct" }).click();
  await memory.getByLabel("Correct memory").fill("I prefer concise Spanish answers");
  await memory.getByRole("button", { name: "Save correction" }).click();
  await expect(memory.locator("article")).toContainText("I prefer concise Spanish answers");
  await memory.getByRole("button", { name: "Inspect / correct" }).click();
  await expect(memory.locator("article")).toContainText("Revision 2");
  await memory.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(memory.locator("article")).toHaveCount(1);
  await memory.getByRole("button", { name: "Confirm permanent delete" }).click();
  await expect(memory.locator("article")).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Conversation history" })).toHaveCount(0);
  expect(
    await memory
      .getByRole("region", { name: "Memory entries" })
      .evaluate((node) => getComputedStyle(node).overflowY),
  ).toBe("visible");

  expect(await memory.evaluate((node) => getComputedStyle(node).overflowY)).toBe("auto");
});

test("memory follows variable page offsets and restores previous pages", async ({ page }) => {
  await page.goto("/?transport=browser");
  await page.evaluate(() => {
    let time = 1;
    let rejectedFirstNext = false;
    window.addEventListener("sam-control-command", (event) => {
      const command = (event as CustomEvent).detail;
      if (command.payload.capability !== "memory.list") return;
      const offset = Number(command.payload.arguments.offset ?? 0);
      const reject = offset === 2 && !rejectedFirstNext;
      if (reject) rejectedFirstNext = true;
      const rows = Array.from({ length: 5 }, (_, i) => ({
        id: `memory-${i}`,
        content: `Claim number ${i}`,
        kind: "fact",
        scope: "personal",
        source_kind: "owner",
        source_ref: "owner",
        review: "reviewed",
        revision: 1,
      })).slice(offset, offset + 2);
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: {
            protocol: 1,
            type: "capability.state",
            monotonic_ms: ++time,
            payload: {
              request_id: command.command_id,
              capability: "memory.list",
              state: reject ? "failed" : "completed",
              ...(reject ? { error: "Page rejected" } : {}),
              result: reject
                ? undefined
                : {
                    records: rows,
                    next_offset: offset + rows.length,
                    has_more: offset + rows.length < 5,
                  },
            },
          },
        }),
      );
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: {
            protocol: 1,
            type: "control.acknowledged",
            monotonic_ms: ++time,
            payload: {
              command_id: command.command_id,
              command_type: command.type,
              status: "applied",
            },
          },
        }),
      );
    });
  });
  await page.getByRole("button", { name: "Memory", exact: true }).click();
  const memory = page.getByRole("region", { name: "Sam Memory", exact: true });
  await expect(memory.locator("article").first()).toContainText("Claim number 0");
  await expect(memory.getByText("2 records on this page. More available.")).toBeVisible();
  await memory.getByRole("button", { name: "Next", exact: true }).click();
  await expect(memory.getByText("Page rejected")).toBeVisible();
  await expect(memory.locator("article").first()).toContainText("Claim number 0");
  await expect(memory.getByRole("button", { name: "Previous", exact: true })).toBeDisabled();
  await memory.getByRole("button", { name: "Next", exact: true }).click();
  await expect(memory.locator("article").first()).toContainText("Claim number 2");
  await memory.getByRole("button", { name: "Next", exact: true }).click();
  await expect(memory.locator("article")).toHaveCount(1);
  await expect(memory.locator("article")).toContainText("Claim number 4");
  await expect(memory.getByText("1 record on this page.", { exact: true })).toBeVisible();
  await expect(memory.getByRole("button", { name: "Next", exact: true })).toBeDisabled();
  await memory.getByRole("button", { name: "Previous", exact: true }).click();
  await expect(memory.locator("article").first()).toContainText("Claim number 2");
  await memory.getByRole("button", { name: "Previous", exact: true }).click();
  await expect(memory.locator("article").first()).toContainText("Claim number 0");
});

test("owner approves a fully inspected proposal and rejects another without saving it", async ({
  page,
}) => {
  await page.goto("/?transport=browser");
  await page.evaluate(() => {
    let time = 1;
    let inspected = false;
    let rejected = false;
    let row = {
      id: "proposal-1",
      content: "The owner prefers written updates. Confirm use of Spanish before publishing.",
      kind: "preference",
      scope: "workspace:project-ref",
      source_kind: "conversation",
      source_ref: "turn-1",
      review: "proposed",
      revision: 1,
      created_at: "2026-11-28T08:23:15.000000+00:00",
      updated_at: "2026-11-28T08:23:15.000000+00:00",
    };
    const other = { ...row, id: "proposal-2", content: "A proposal to reject.", revision: 5 };
    window.addEventListener("sam-control-command", (event) => {
      const command = (event as CustomEvent).detail;
      const { capability, arguments: args } = command.payload;
      let result: Record<string, unknown>;
      if (capability === "memory.list") {
        const records =
          row.review !== args.review || args.scope === "personal"
            ? !rejected && args.review === "proposed" && args.scope !== "personal"
              ? [other]
              : []
            : [{ ...row, content: "The owner prefers written updates.", preview: true }];
        result = args.query === "malformed" ? {} : { records, has_more: false };
      } else if (capability === "memory.get" && args.id === row.id) {
        inspected = true;
        result = { record: row };
      } else if (
        capability === "memory.approve" &&
        inspected &&
        args.id === row.id &&
        args.revision === row.revision
      ) {
        row = { ...row, review: "reviewed", revision: 2 };
        result = { record: row };
      } else if (capability === "memory.delete" && args.id === other.id && args.revision === 5) {
        rejected = true;
        result = { deleted: other.id };
      } else return;
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: {
            protocol: 1,
            type: "capability.state",
            monotonic_ms: ++time,
            payload: { request_id: command.command_id, capability, state: "completed", result },
          },
        }),
      );
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: {
            protocol: 1,
            type: "control.acknowledged",
            monotonic_ms: ++time,
            payload: {
              command_id: command.command_id,
              command_type: command.type,
              status: "applied",
            },
          },
        }),
      );
    });
  });
  await page.getByRole("button", { name: "Memory", exact: true }).click();
  const memory = page.getByRole("region", { name: "Sam Memory", exact: true });
  await expect(memory.getByText("No saved memories in this view.")).toBeVisible();
  await memory.getByRole("button", { name: "Proposals to review" }).click();
  await expect(memory.locator("article")).toContainText("Pending review");
  await expect(memory.getByRole("button", { name: "Approve as written" })).toHaveCount(0);
  await memory.getByRole("button", { name: "Review proposal" }).click();
  const correction = memory.getByLabel("Correct memory");
  await expect(correction).toHaveValue(
    "The owner prefers written updates. Confirm use of Spanish before publishing.",
  );
  await expect(memory.getByText("turn-1", { exact: true })).toBeVisible();
  await expect(memory.locator("time").first()).toHaveAttribute(
    "datetime",
    "2026-11-28T08:23:15.000000+00:00",
  );
  const approve = memory.getByRole("button", { name: "Approve as written" });
  await correction.fill("Draft correction");
  await expect(approve).toBeDisabled();
  await correction.fill(
    "The owner prefers written updates. Confirm use of Spanish before publishing.",
  );
  await approve.click();
  await expect(memory.getByText("Proposal approved and saved.", { exact: true })).toBeVisible();
  await expect(memory.locator("article")).toContainText("A proposal to reject.");
  await memory.getByRole("button", { name: "Reject proposal", exact: true }).click();
  await memory.getByRole("button", { name: "Cancel rejection", exact: true }).click();
  await expect(memory.locator("article")).toContainText("A proposal to reject.");
  await memory.getByRole("button", { name: "Reject proposal", exact: true }).click();
  await memory.getByRole("button", { name: "Confirm rejection and remove", exact: true }).click();
  await expect(memory.getByText("Proposal rejected and removed.", { exact: true })).toBeVisible();
  await expect(memory.getByText("No proposals waiting for review.")).toBeVisible();
  await memory.getByRole("button", { name: "Saved memories" }).click();
  await expect(memory.locator("article")).toContainText("Saved · reviewed");
  await memory.getByLabel("Search memory").fill("malformed");
  await memory.getByRole("button", { name: "Search / refresh" }).click();
  await expect(memory.getByRole("alert")).toContainText("Showing the last loaded page.");
  await expect(memory.locator("article")).toContainText("Saved · reviewed");
  await memory.getByLabel("Search memory").fill("");
  await memory.getByLabel("Filter by scope").selectOption("personal");
  await expect(memory.getByText("No saved memories in this view.")).toBeVisible();
});
