import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import trace from "../../tests/fixtures/s2_integrity_journey.json";
import { Transcript } from "../src/App";
import type { ProtocolEvent } from "../src/protocol/types";
import { ProtocolClient } from "../src/state/client";
import { FaultClock, FaultTransport } from "./fixtures/conversation-faults";

it("replays actual cancelled generation, explicit typed recovery and recognized commitment", async () => {
  const clock = new FaultClock(),
    transport = new FaultTransport();
  const client = new ProtocolClient(transport, clock);
  const replay = (name: string) => {
    const stage = trace.find((s) => s.name === name);
    if (!stage) throw new Error("Missing runtime stage");
    for (const event of stage.events) transport.observers.at(-1)?.onEvent(event as ProtocolEvent);
    clock.advance(20);
  };
  const submit = (id: string) =>
    client.sendControl({
      protocol: 1,
      type: "control.user_message.submit",
      session_id: "s2-session",
      command_id: id,
      monotonic_ms: clock.now,
      payload: { text: `Synthetic ${id}` },
    });
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  try {
    replay("ready");
    replay("noise-rejected");
    expect(client.getSnapshot().transcript).toEqual([]);
    await submit("first");
    replay("cancelled");
    expect(client.getSnapshot().conversationalState).toBe("IDLE");
    expect(client.getSnapshot().pendingUserMessageId).toBeUndefined();
    expect(transport.sent).toHaveLength(1); // No automatic retry after cancellation.
    expect(
      renderToStaticMarkup(createElement(Transcript, { state: client.getSnapshot() })),
    ).not.toContain("Response in progress");
    await submit("recovery");
    replay("typed-recovery");
    expect(client.getSnapshot().conversationalState).toBe("IDLE");
    replay("recognized");
    expect(client.getSnapshot().transcript.map((m) => m.role)).toEqual([
      "user",
      "user",
      "assistant",
      "user",
      "assistant",
    ]);
    expect(
      client
        .getSnapshot()
        .transcript.filter((m) => m.role === "assistant")
        .map((m) => m.text),
    ).toEqual(["Synthetic durable answer.", "Synthetic durable answer."]);
    expect(transport.sent).toHaveLength(2);
  } finally {
    client.stop();
  }
});
