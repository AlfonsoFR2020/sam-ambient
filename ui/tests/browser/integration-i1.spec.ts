import { expect, test } from "@playwright/test";

const output = "../docs/evidence/integration-i1";

test("desktop loading, console, memory and keyboard focus remain usable", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => {
    window.addEventListener("sam-control-command", (event) => {
      (window as Window & { i1Command?: { command_id: string } }).i1Command = (
        event as CustomEvent
      ).detail;
    });
  });
  await page.goto("/?transport=browser");
  await page.evaluate(() => {
    window.dispatchEvent(
      new CustomEvent("sam-protocol-event", {
        detail: {
          protocol: 1,
          type: "system.ready",
          monotonic_ms: 1,
          session_id: "browser-test",
          payload: {
            state: "IDLE",
            pending_provider: "lm-studio",
            pending_model: "test-model",
            provider_catalog: [
              {
                id: "lm-studio",
                running: false,
                models: [],
                installed_models: [],
                inventory_status: "timeout",
                inventory_retryable: true,
                detail: "inventory temporarily unavailable",
              },
            ],
            model_unavailable_reason: "inventory temporarily unavailable",
          },
        },
      }),
    );
    window.dispatchEvent(
      new CustomEvent("sam-protocol-event", {
        detail: {
          protocol: 1,
          type: "provider.discovery",
          monotonic_ms: 2,
          session_id: "browser-test",
          payload: {
            state: "scanning",
            provider: "lm-studio",
            model: "test-model",
            catalog: [
              {
                id: "lm-studio",
                running: false,
                models: [],
                installed_models: [],
                inventory_status: "timeout",
                inventory_retryable: true,
                detail: "inventory temporarily unavailable",
              },
            ],
            retry_attempt: 1,
            reason: "Waiting for model inventory",
          },
        },
      }),
    );
  });
  await page.getByRole("button", { name: "Controls", exact: true }).click();
  await page.getByRole("button", { name: "System", exact: true }).click();
  const primaryStatus = page.locator("header.status > span:nth-of-type(2)");
  await expect(primaryStatus).toHaveText("Checking local models");
  await page.screenshot({ path: `${output}/scanning-desktop.png` });
  await page.getByRole("button", { name: "Rescan providers/models" }).click();
  const request = await page.evaluate(
    () => (window as Window & { i1Command?: { command_id: string } }).i1Command?.command_id,
  );
  expect(request).toBeTruthy();
  await page.evaluate(() =>
    window.dispatchEvent(
      new CustomEvent("sam-protocol-event", {
        detail: {
          protocol: 1,
          type: "provider.discovery",
          monotonic_ms: 3,
          session_id: "browser-test",
          payload: {
            state: "ready",
            request_id: "stale",
            provider: "lm-studio",
            model: "wrong",
            catalog: [],
          },
        },
      }),
    ),
  );
  await expect(page.getByRole("region", { name: "Sam controls" })).not.toContainText("wrong");
  await page.evaluate(
    (request_id) =>
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: {
            protocol: 1,
            type: "provider.discovery",
            monotonic_ms: 4,
            session_id: "browser-test",
            payload: {
              state: "loading_model",
              request_id,
              provider: "lm-studio",
              model: "test-model",
              catalog: [
                {
                  id: "lm-studio",
                  running: true,
                  models: [],
                  installed_models: ["test-model"],
                  detail: "installed",
                },
              ],
            },
          },
        }),
      ),
    request,
  );
  await expect(primaryStatus).toHaveText("Loading model");
  await expect(page.locator(".runtime-status summary")).toHaveText("Loading test-model");
  await page.screenshot({ path: `${output}/loading-desktop.png` });
  await page.evaluate(
    (request_id) =>
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: {
            protocol: 1,
            type: "provider.discovery",
            monotonic_ms: 5,
            session_id: "browser-test",
            payload: {
              state: "ready",
              request_id,
              provider: "lm-studio",
              model: "test-model",
              catalog: [
                {
                  id: "lm-studio",
                  running: true,
                  models: ["test-model"],
                  installed_models: ["test-model"],
                },
              ],
            },
          },
        }),
      ),
    request,
  );
  await expect(primaryStatus).toHaveText("Ready");
  await page.screenshot({ path: `${output}/ready-desktop.png` });
  await page.getByRole("button", { name: "Close", exact: true }).click();
  const consoleButton = page.getByRole("button", { name: "Console", exact: true });
  await consoleButton.focus();
  await page.keyboard.press("Enter");
  const console = page.getByRole("region", { name: "Sam Console", exact: true });
  await expect(console).toBeVisible();
  await expect(console.getByRole("button", { name: "Run action" })).toBeVisible();
  await page.screenshot({ path: `${output}/console-desktop.png` });
  await console.getByRole("button", { name: "Close", exact: true }).click();
  await expect(console).toHaveCount(0);
  await expect(consoleButton).toBeFocused();
  const memoryButton = page.getByRole("button", { name: "Memory", exact: true });
  await memoryButton.click();
  const memory = page.getByRole("region", { name: "Sam Memory", exact: true });
  await expect(memory.getByLabel("New memory")).toBeVisible();
  await page.screenshot({ path: `${output}/memory-desktop.png` });
  await memory.getByRole("button", { name: "Close", exact: true }).click();
  await expect(memoryButton).toBeFocused();
});

test("narrow memory and controls remain inside the viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/?transport=browser");
  await page.getByRole("button", { name: "Memory", exact: true }).click();
  const memory = page.getByRole("region", { name: "Sam Memory", exact: true });
  await expect(memory).toBeVisible();
  const box = await memory.boundingBox();
  expect(box).not.toBeNull();
  if (!box) throw new Error("Memory panel missing");
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  await page.screenshot({ path: `${output}/memory-narrow-r.png` });
  await memory.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("button", { name: "Controls", exact: true }).click();
  await expect(page.getByRole("region", { name: "Sam controls" })).toBeVisible();
  await page.screenshot({ path: `${output}/controls-narrow-r.png` });
});

test("failed discovery remains visible and offers recovery", async ({ page }) => {
  await page.goto("/?transport=browser");
  await page.evaluate(() =>
    window.dispatchEvent(
      new CustomEvent("sam-protocol-event", {
        detail: {
          protocol: 1,
          type: "system.ready",
          monotonic_ms: 1,
          session_id: "browser-test",
          payload: {
            state: "IDLE",
            provider_discovery_state: "failed",
            model_unavailable_reason: "inventory could not be read",
          },
        },
      }),
    ),
  );
  await page.getByRole("button", { name: "Controls", exact: true }).click();
  await page.getByRole("button", { name: "System", exact: true }).click();
  const controls = page.getByRole("region", { name: "Sam controls" });
  await expect(controls).toContainText("Sam could not read LM Studio’s models");
  await expect(page.locator("header.status > span:nth-of-type(2)")).toHaveText(
    "Provider temporarily unavailable",
  );
  await expect(controls.getByRole("button", { name: "Rescan providers/models" })).toBeEnabled();
  await page.screenshot({ path: `${output}/failure-desktop.png` });
});
