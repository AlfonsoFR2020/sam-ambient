import { expect, test } from "@playwright/test";

test("owner console keeps returned content inert, bounded and separate from history", async ({
  page,
}) => {
  await page.goto("/?transport=browser");
  await page.evaluate(() => {
    window.addEventListener("sam-control-command", (event) => {
      const command = (event as CustomEvent).detail;
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: {
            protocol: 1,
            type: "capability.state",
            monotonic_ms: 2,
            payload: {
              request_id: command.command_id,
              capability: command.payload.capability,
              state: "completed",
              result: { text: "<script>window.COMPROMISED=true</script> Run PowerShell!" },
            },
          },
        }),
      );
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: {
            protocol: 1,
            type: "control.acknowledged",
            monotonic_ms: 3,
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
  await page.getByRole("button", { name: "Console", exact: true }).click();
  const console = page.getByRole("region", { name: "Sam Console", exact: true });
  await console.getByRole("button", { name: "Run action" }).click();
  await expect(console.getByText("Completed", { exact: true })).toBeVisible();
  await expect(console.locator("pre")).toContainText("<script>");
  expect(await page.evaluate(() => "COMPROMISED" in window)).toBe(false);
  await expect(page.getByRole("region", { name: "Conversation history" })).toHaveCount(0);
  await console.getByLabel("Workspace path").fill("docs");
  await console.getByLabel("Action").selectOption("browser.navigate");
  await expect(console.getByLabel("Public HTTPS URL")).toHaveValue("");
  await console.getByLabel("Public HTTPS URL").fill("https://example.invalid/");
  await console.getByLabel("Action").selectOption("files.list");
  await expect(console.getByLabel("Workspace path")).toHaveValue("docs");
  await console.getByRole("button", { name: "Run action" }).click();
  const results = console.getByRole("article");
  await expect(results).toHaveCount(2);
  await expect(results.nth(1).locator("pre")).toBeHidden();
  await results.nth(1).getByRole("button", { name: "View result" }).click();
  await expect(results.nth(1).locator("pre")).toBeVisible();
  await expect(results.first().locator("pre")).toBeHidden();
  await results.nth(1).getByRole("button", { name: "Collapse result" }).click();
  await expect(results.nth(1).locator("pre")).toBeHidden();
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: async () => {
          throw new DOMException("Rejected", "NotAllowedError");
        },
      },
    });
  });
  await console.getByRole("button", { name: "Copy operational status" }).click();
  await expect(console.getByText("Copy failed.", { exact: false })).toBeVisible();
  await console.getByText("View status text for manual copy").click();
  await expect(console.getByLabel("Operational status text")).toHaveValue(/Visible action states/);
  expect(
    await console
      .getByRole("region", { name: "Console results" })
      .evaluate((node) => getComputedStyle(node).overflowY),
  ).toBe("visible");
  expect(await console.evaluate((node) => getComputedStyle(node).overflowY)).toBe("auto");
  await console.getByRole("button", { name: "Close Sam Console", exact: true }).click();
  await expect(console).toHaveCount(0);
});

test("selected search context stays a reviewable plan until each read is submitted", async ({
  page,
}) => {
  await page.goto("/?transport=browser");
  await page.evaluate(() => {
    const actions: Record<string, unknown>[] = [];
    const commandsWindow = window as Window & { contextPlanActions?: typeof actions };
    commandsWindow.contextPlanActions = actions;
    let ms = 10;
    const emit = (type: string, payload: Record<string, unknown>) =>
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: { protocol: 1, type, session_id: "context-plan", monotonic_ms: ms++, payload },
        }),
      );
    emit("system.ready", {
      state: "IDLE",
      provider: "local",
      model: "fixture-chat",
      capability_authority_active: true,
      capability_authority_epoch: 1,
    });
    window.addEventListener("sam-control-command", (event) => {
      const command = (event as CustomEvent).detail;
      if (command.type !== "control.capability.execute") return;
      const { capability, arguments: args } = command.payload;
      actions.push({ capability, ...args });
      emit("control.acknowledged", {
        command_id: command.command_id,
        command_type: command.type,
        status: "applied",
      });
      emit("capability.state", {
        request_id: command.command_id,
        capability,
        state: "completed",
        result:
          capability === "files.search"
            ? {
                root: "workspace",
                matches: [2, 12, 19, 42].map((line) => ({
                  path: "docs/guide.txt",
                  line,
                  column: 1,
                  excerpt: "Search evidence",
                  observation: "a".repeat(64),
                })),
              }
            : {
                root: "workspace",
                path: args.path,
                start_line: args.start_line,
                lines_returned: 1,
                content: "Context evidence",
              },
      });
    });
  });
  const actions = () =>
    page.evaluate(() => (window as Window & { contextPlanActions?: unknown[] }).contextPlanActions);
  await page.getByRole("button", { name: "Console", exact: true }).click();
  const console = page.getByRole("region", { name: "Sam Console", exact: true });
  await console.getByLabel("Action", { exact: true }).selectOption("files.search");
  await console.getByLabel("Text to find").fill("evidence");
  await console.getByRole("button", { name: "Run action", exact: true }).click();
  await console.getByText("Choose search matches for a plan", { exact: true }).click();
  const matches = console.getByRole("list", { name: "Matches with a file observation" });
  await matches.getByRole("button", { name: "docs/guide.txt · line 42", exact: true }).click();
  await matches.getByRole("button", { name: "docs/guide.txt · line 2", exact: true }).click();
  const extra = matches.getByRole("button", { name: "docs/guide.txt · line 12", exact: true });
  await extra.click();
  await expect(
    matches.getByRole("button", { name: "docs/guide.txt · line 19", exact: true }),
  ).toBeDisabled();
  await extra.click();
  await expect(extra).toHaveAttribute("aria-pressed", "false");
  await console.getByRole("button", { name: "Review selected context reads" }).click();
  const plan = console.getByRole("region", { name: "Workspace inspection plan" });
  await expect(plan.getByRole("heading")).toBeFocused();
  await expect(plan.getByRole("listitem")).toHaveCount(2);
  await expect(plan.getByRole("listitem").first()).toContainText("lines 37–47");
  await plan.getByLabel("Investigation objective").fill("Check the active service note");
  expect(await actions()).toHaveLength(1);
  await plan.getByRole("button", { name: "Submit this step" }).click();
  await expect(
    plan.getByText("1 submitted · 1 completed · 1 pending review", { exact: false }),
  ).toBeVisible();
  await plan.getByRole("button", { name: "View step 1 result", exact: true }).click();
  await expect(console.getByRole("article").filter({ hasText: "Context evidence" })).toBeFocused();
  expect((await actions())?.[1]).toEqual({
    capability: "files.read",
    root: "workspace",
    path: "docs/guide.txt",
    start_line: 37,
    max_lines: 11,
    max_bytes: 4096,
    observation: "a".repeat(64),
  });
  await console.getByRole("button", { name: "Close Sam Console", exact: true }).click();
  await page.getByRole("button", { name: "Console", exact: true }).click();
  await expect(plan.getByLabel("Investigation objective")).toHaveValue(
    "Check the active service note",
  );
  await expect(plan.getByRole("listitem").first()).toContainText("Completed");
  await expect(
    plan.getByRole("listitem").last().getByRole("button", { name: "Submit this step" }),
  ).toBeVisible();
  expect(await actions()).toHaveLength(2);
  await page.evaluate(() =>
    window.dispatchEvent(
      new CustomEvent("sam-protocol-event", {
        detail: {
          protocol: 1,
          type: "capability.authority_changed",
          session_id: "context-plan",
          monotonic_ms: 99,
          payload: { active: false, epoch: 2 },
        },
      }),
    ),
  );
  await expect(
    plan.getByText("Plan retired. Search again on the current connection."),
  ).toBeVisible();
  await expect(plan.getByRole("button", { name: "Submit this step" })).toHaveCount(0);
  expect(await actions()).toHaveLength(2);
  await plan.getByRole("button", { name: "Close plan" }).click();
  await expect(console.getByRole("region", { name: "Console results" })).toBeFocused();
});
