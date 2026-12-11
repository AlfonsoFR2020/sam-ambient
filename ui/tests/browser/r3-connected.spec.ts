import { expect, test } from "@playwright/test";
import recordedJourney from "../../../tests/fixtures/m1_protocol_journey.json" with {
  type: "json",
};
import { evidencePath } from "./r3-evidence";

const journey = recordedJourney as unknown as readonly {
  name: string;
  events: { payload: Record<string, unknown>; [key: string]: unknown }[];
}[];

test("R3 renders the authenticated-runtime journey with real controls and retired callbacks", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const store = window as Window & {
      r3Commands?: Record<string, unknown>[];
      r3Receivers?: EventListener[];
    };
    store.r3Commands = [];
    store.r3Receivers = [];
    window.addEventListener("sam-control-command", (event) =>
      store.r3Commands?.push((event as CustomEvent).detail),
    );
    const original = window.addEventListener.bind(window);
    window.addEventListener = ((
      type: string,
      listener: EventListener,
      options?: boolean | AddEventListenerOptions,
    ) => {
      if (type === "sam-protocol-event") store.r3Receivers?.push(listener);
      original(type, listener, options);
    }) as typeof window.addEventListener;
  });
  await page.goto("/?transport=browser");
  await page.waitForFunction(
    () => ((window as Window & { r3Receivers?: EventListener[] }).r3Receivers?.length ?? 0) >= 1,
  );
  const aliases = new Map<string, string>();
  const map = (value: unknown): unknown => {
    if (typeof value === "string") return aliases.get(value) ?? value;
    if (Array.isArray(value)) return value.map(map);
    if (value && typeof value === "object")
      return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, map(item)]));
    return value;
  };
  const command = async (identity: string) => {
    const id = await page.evaluate(
      () =>
        (window as Window & { r3Commands?: { command_id: string }[] }).r3Commands?.at(-1)
          ?.command_id,
    );
    expect(id).toBeTruthy();
    aliases.set(identity, id as string);
  };
  const emit = async (events: unknown[]) =>
    page.evaluate((events) => {
      for (const detail of events)
        window.dispatchEvent(new CustomEvent("sam-protocol-event", { detail }));
    }, map(events) as unknown[]);
  const steps = async (events: (typeof journey)[number]["events"]) => {
    for (const event of events) {
      await emit([event]);
      if (event.type === "voice.state_changed" && event.payload.to === "SPEAKING") {
        await expect(
          page.getByRole("button", { name: "Stop speaking", exact: true }),
        ).toBeEnabled();
        await expect(page.locator("header.status")).toContainText("Preparing spoken response");
      }
      if (event.type === "tts.level") {
        await expect(page.locator("header.status")).toContainText("Speaking");
      }
    }
  };
  const replay = async (name: string) => {
    const stage = journey.find((stage) => stage.name === name);
    if (!stage) throw new Error(`Missing actual runtime fixture stage ${name}`);
    await steps(stage.events);
  };
  const tab = async (name: string) => {
    const panel = page.getByRole("region", { name: "Sam controls", exact: true });
    if (!(await panel.isVisible()))
      await page.getByRole("button", { name: "Controls", exact: true }).click();
    await panel.getByRole("button", { name, exact: true }).click();
    return panel;
  };
  await replay("startup");
  const startup = page.getByLabel("Sam startup", { exact: true });
  await startup
    .getByLabel("Conversational model", { exact: true })
    .selectOption("lm-studio\tm1-chat");
  await startup.getByRole("button", { name: "Load selected model", exact: true }).click();
  await command("select");
  await replay("loading");
  await tab("System");
  await expect(page.locator(".runtime-status summary")).toHaveText("Loading m1-chat");
  await replay("selected");
  await expect(page.locator(".runtime-status summary")).toHaveText("lm-studio · m1-chat");
  const submit = async (text: string, identity: string) => {
    const conversation = page.getByRole("region", { name: "Conversation actions", exact: true });
    await conversation.getByRole("textbox", { name: "Text request", exact: true }).fill(text);
    await conversation.getByRole("button", { name: "Send", exact: true }).click();
    await command(identity);
  };
  await submit("First request", "first");
  await replay("first-answer");
  await expect(page.getByText("Committed answer.", { exact: true })).toBeVisible();
  let panel = await tab("System");
  await panel.getByRole("button", { name: "Rescan providers/models" }).click();
  await command("scan-race");
  await submit("Slow request", "slow");
  await replay("scan-during-turn");
  await submit("New request", "replacement");
  await replay("replacement-answer");
  await expect(page.getByText("Committed answer.", { exact: true })).toHaveCount(2);
  await page.getByRole("button", { name: "Console", exact: true }).click();
  const console = page.getByRole("region", { name: "Sam Console", exact: true });
  await console.getByLabel("Action").selectOption("files.read");
  await console.getByLabel("Workspace path").fill("notes.txt");
  await console.getByRole("button", { name: "Run action", exact: true }).click();
  await command("console");
  await replay("console");
  await expect(console.locator("pre")).toContainText("Synthetic owner file");
  await page.getByRole("button", { name: "Memory", exact: true }).click();
  const memory = page.getByRole("region", { name: "Sam Memory", exact: true });
  await command("memory-list");
  const memoryStage = journey.find((stage) => stage.name === "memory");
  if (!memoryStage) throw new Error("Missing Memory stage");
  await emit(
    memoryStage.events.filter(
      (event) =>
        event.payload.request_id === "memory-list" || event.payload.command_id === "memory-list",
    ),
  );
  await expect(memory.locator("article")).toContainText("Use concise replies");
  await memory.getByRole("button", { name: "Close Sam Memory", exact: true }).click();
  panel = await tab("System");
  await panel.getByRole("button", { name: "Rescan providers/models" }).click();
  await command("failure");
  await replay("unavailable");
  await expect(page.locator(".runtime-status summary")).not.toHaveText("lm-studio · m1-chat");
  await panel.getByRole("button", { name: "Rescan providers/models" }).click();
  await command("recover");
  const recovered = journey.find((stage) => stage.name === "recovered-answer");
  if (!recovered) throw new Error("Missing recovery stage");
  const submission = recovered.events.findIndex(
    (event) => event.payload.command_id === "after-recovery",
  );
  expect(submission).toBeGreaterThan(0);
  await steps(recovered.events.slice(0, submission));
  await expect(page.locator(".runtime-status summary")).toHaveText("lm-studio · m1-chat");
  await submit("Continue", "after-recovery");
  await steps(recovered.events.slice(submission));
  await expect(page.getByText("Committed answer.", { exact: true })).toHaveCount(3);
  const receivers = await page.evaluate(() => {
    const w = window as Window & { r3Receivers?: EventListener[]; r3OldReceiver?: EventListener };
    w.r3OldReceiver = w.r3Receivers?.at(-1);
    const count = w.r3Receivers?.length ?? 0;
    window.dispatchEvent(new Event("sam-protocol-disconnect"));
    return count;
  });
  await expect(page.locator("header.status")).toContainText("Reconnecting");
  await page.waitForFunction(
    (count) =>
      ((window as Window & { r3Receivers?: EventListener[] }).r3Receivers?.length ?? 0) > count,
    receivers,
  );
  await replay("reattach");
  await tab("System");
  await expect(page.locator(".runtime-status summary")).toHaveText("lm-studio · m1-chat");
  await page.evaluate(() => {
    const old = (window as Window & { r3OldReceiver?: EventListener }).r3OldReceiver;
    old?.(
      new CustomEvent("sam-protocol-event", {
        detail: {
          protocol: 1,
          type: "provider.discovery",
          session_id: "session",
          monotonic_ms: 9999,
          payload: { state: "failed", catalog: [] },
        },
      }),
    );
  });
  await expect(page.locator(".runtime-status summary")).toHaveText("lm-studio · m1-chat");
  await page.screenshot({ path: await evidencePath("reactivity/reconnected.png") });
  await tab("Conversation");
  await emit([
    {
      protocol: 1,
      type: "control.acknowledged",
      session_id: "session",
      monotonic_ms: 10000,
      payload: { command_id: "foreign", microphone_enabled: true, tts_output_enabled: false },
    },
  ]);
  await expect(page.getByRole("button", { name: "Microphone muted", exact: true })).toBeVisible();
  await emit([
    {
      protocol: 1,
      type: "capability.authority_changed",
      session_id: "session",
      monotonic_ms: 10001,
      payload: { epoch: 1, active: false, reason: "Synthetic revocation" },
    },
  ]);
  await expect(page.locator("header.status")).toContainText("capabilities disabled");
  await tab("System");
  await page.getByRole("button", { name: "Quit Sam", exact: true }).click();
  await page.getByRole("button", { name: "Confirm quit", exact: true }).click();
  await command("quit");
  await emit([
    {
      protocol: 1,
      type: "control.acknowledged",
      session_id: "session",
      monotonic_ms: 10002,
      payload: {
        command_id: "quit",
        command_type: "control.application.quit",
        application_stopping: true,
        status: "applied",
      },
    },
  ]);
  await expect(
    page.getByRole("heading", { name: "Shutdown requested", exact: true }),
  ).toBeVisible();
  await page.screenshot({ path: await evidencePath("reactivity/stopping.png") });
});
