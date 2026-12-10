import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { StartupCard } from "../src/App";
import { type ControlAction, commandForAction } from "../src/controls/model";
import { ProtocolClient } from "../src/state/client";
import { committedDraftText } from "../src/state/draft";
import { FaultClock, FaultTransport } from "./fixtures/conversation-faults";

it("takes empty first run through exact selection, failed recovery and a retained first draft", async () => {
  const transport = new FaultTransport(),
    clock = new FaultClock();
  const client = new ProtocolClient(transport, clock);
  const html = () =>
    renderToStaticMarkup(
      createElement(StartupCard, {
        state: client.getSnapshot(),
        embedded: true,
        dismissed: true,
      }),
    );
  const action = async (intent: ControlAction, id: string) => {
    const command = commandForAction(intent, client.getSnapshot(), {
      nowMs: () => clock.now,
      nextId: () => id,
    });
    if (!command) throw new Error("Expected supported owner command");
    await client.sendControl(command);
    return command;
  };
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  try {
    transport.emit("system.ready", 1, {
      state: "IDLE",
      provider: null,
      model: null,
      provider_catalog: [],
      provider_discovery_state: "blocked",
    });
    expect(html()).toContain("Open your local model service");
    expect(client.getSnapshot().model).toBeUndefined();
    await action({ type: "providers.rescan" }, "discover");
    transport.emit("provider.discovery", 2, {
      state: "blocked",
      request_id: "discover",
      catalog: [
        {
          id: "lm-studio",
          running: true,
          models: [],
          installed_models: ["exact-chat"],
        },
      ],
    });
    expect(html()).toContain("Choose an available local model below");
    expect(html()).toContain("exact-chat");
    const selected = await action(
      { type: "model.select", provider: "lm-studio", model: "exact-chat", remember: false },
      "select",
    );
    expect(selected.payload).toEqual({
      provider: "lm-studio",
      model: "exact-chat",
      remember: false,
    });
    transport.emit("control.ack", 3, { command_id: "select" });
    expect(client.getSnapshot().model).toBeUndefined();
    transport.emit("provider.discovery", 4, {
      state: "loading_model",
      request_id: "select",
      provider: "lm-studio",
      model: "exact-chat",
    });
    expect(html()).toContain("Loading exact-chat");
    const loading = client.getSnapshot();
    transport.emit("provider.discovery", 5, {
      state: "ready",
      request_id: "discover",
      provider: "foreign",
      model: "wrong",
    });
    expect(client.getSnapshot()).toBe(loading);
    transport.emit("provider.discovery", 6, {
      state: "ready",
      request_id: "select",
      provider: "lm-studio",
      model: "exact-chat",
    });
    expect(client.getSnapshot().model).toBe("exact-chat");
    const held = { commandId: "first", sessionId: "session", raw: "Keep my first draft" };
    await action({ type: "user_message.submit", text: held.raw }, "first");
    transport.emit("control.rejected", 7, {
      command_id: "first",
      reason: "route became unavailable",
    });
    expect(committedDraftText(client.getSnapshot(), held, held.raw)).toBeUndefined();
    await action({ type: "providers.rescan" }, "recover");
    transport.emit("provider.discovery", 8, {
      state: "failed",
      request_id: "recover",
      reason: "local service unavailable",
    });
    expect(html()).toContain("Discovery could not confirm the requested change");
    expect(client.getSnapshot().model).toBeUndefined();
    const failed = client.getSnapshot();
    transport.emit("provider.discovery", 9, {
      state: "ready",
      request_id: "select",
      provider: "lm-studio",
      model: "exact-chat",
    });
    expect(client.getSnapshot()).toBe(failed);
    await action({ type: "providers.rescan" }, "retry");
    transport.emit("provider.discovery", 10, {
      state: "ready",
      request_id: "retry",
      provider: "lm-studio",
      model: "exact-chat",
    });
    const sentBefore = transport.sent.length;
    expect(committedDraftText(client.getSnapshot(), held, held.raw)).toBeUndefined();
    // Recovery never resubmits retained text; only this deliberate owner action does.
    expect(transport.sent).toHaveLength(sentBefore);
    await action({ type: "user_message.submit", text: held.raw }, "first-retry");
    const retried = { ...held, commandId: "first-retry" };
    transport.emit(
      "transcript.final",
      11,
      { role: "user", text: held.raw, command_id: "first-retry" },
      { turn_id: "turn", generation_id: "generation" },
    );
    transport.emit(
      "transcript.final",
      12,
      { role: "assistant", text: "Committed answer" },
      { turn_id: "turn", generation_id: "generation" },
    );
    expect(committedDraftText(client.getSnapshot(), retried, held.raw)).toBe("");
    expect(client.getSnapshot().transcript.map((entry) => entry.text)).toEqual([
      held.raw,
      "Committed answer",
    ]);
    expect(client.getSnapshot().sessionId).toBe("session");
  } finally {
    client.stop();
  }
});
