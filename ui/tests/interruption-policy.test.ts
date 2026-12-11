import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { ConversationControls } from "../src/ConversationControls";
import { commandForAction } from "../src/controls/model";
import { faultClient } from "./fixtures/conversation-faults";

it("changes policy only after correlated ACK and restores it on reconnect snapshot", async () => {
  const { client, transport, clock } = await faultClient();
  try {
    transport.emit("system.ready", 1, {
      state: "IDLE",
      model: "exact-model",
      microphone_enabled: false,
      interruption_policy: "standard",
    });
    const command = commandForAction(
      { type: "interruption_policy.set", policy: "explicit_only" },
      client.getSnapshot(),
      { nowMs: () => 2, nextId: () => "policy" },
    );
    if (!command) throw new Error("Expected supported typed command");
    await client.sendControl(command);
    expect(client.getSnapshot().interruptionPolicy).toBe("standard");
    transport.emit("control.acknowledged", 3, {
      command_id: "foreign",
      interruption_policy: "explicit_only",
    });
    expect(client.getSnapshot().interruptionPolicy).toBe("standard");
    transport.emit("control.acknowledged", 4, {
      command_id: "policy",
      interruption_policy: "explicit_only",
    });
    expect(client.getSnapshot().interruptionPolicy).toBe("explicit_only");
    const old = transport.observers.at(-1);
    old?.onDisconnect();
    clock.advance(600);
    await Promise.resolve();
    await Promise.resolve();
    transport.emit("system.ready", 10, {
      state: "IDLE",
      model: "exact-model",
      interruption_policy: "standard",
    });
    old?.onEvent({
      protocol: 1,
      type: "control.acknowledged",
      monotonic_ms: 11,
      payload: { command_id: "policy", interruption_policy: "explicit_only" },
    });
    expect(client.getSnapshot().interruptionPolicy).toBe("standard");
    expect(transport.sent).toHaveLength(1);
  } finally {
    client.stop();
  }
});

it("requires mute and explains explicit controls without acoustic guarantees", async () => {
  const { client, transport } = await faultClient();
  try {
    transport.emit("system.ready", 1, {
      state: "IDLE",
      interruption_policy: "standard",
      microphone_enabled: true,
    });
    const html = renderToStaticMarkup(
      createElement(ConversationControls, {
        state: client.getSnapshot(),
        act: () => {
          throw new Error("render cannot command");
        },
      }),
    );
    expect(html).toContain("Explicit controls only during responses");
    expect(html).toContain("Mute input");
    expect(html).toMatch(/disabled=""/);
    expect(html).toContain("not proof of physical silence");
  } finally {
    client.stop();
  }
});

it("preserves Console acknowledgment with the actual backend event name", async () => {
  const { client, transport } = await faultClient();
  try {
    const id = await client.executeCapability("system.info", {});
    transport.emit("control.acknowledged", 1, { command_id: id });
    expect(client.getAgencySnapshot()[0].acknowledged).toBe(true);
  } finally {
    client.stop();
  }
});
