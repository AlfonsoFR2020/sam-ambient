import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import trace from "../../tests/fixtures/s1_history_failure.json";
import { Transcript } from "../src/App";
import type { ProtocolEvent } from "../src/protocol/types";
import { ProtocolClient } from "../src/state/client";
import { committedDraftText } from "../src/state/draft";
import { FaultClock, FaultTransport } from "./fixtures/conversation-faults";

it("S1 keeps a failed saved-answer request truthful and admits the next durable completion", async () => {
  const transport = new FaultTransport(),
    clock = new FaultClock();
  const client = new ProtocolClient(transport, clock);
  const stages = trace as unknown as { name: string; events: ProtocolEvent[] }[];
  const replay = (name: string) => {
    const stage = stages.find((item) => item.name === name);
    if (!stage) throw new Error("Missing actual runtime stage");
    for (const event of stage.events) transport.observers.at(-1)?.onEvent(event);
    clock.advance(20);
  };
  const submit = (identity: string, text: string) =>
    client.sendControl({
      protocol: 1,
      type: "control.user_message.submit",
      session_id: "s1-session",
      command_id: identity,
      monotonic_ms: clock.now,
      payload: { text },
    });
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  try {
    replay("ready");
    await submit("first", "Synthetic first request");
    replay("failed");
    expect(client.getSnapshot().transcript.map((item) => item.role)).toEqual(["user"]);
    expect(client.getSnapshot().conversationalState).toBe("ERROR");
    expect(client.getSnapshot().pendingUserMessageId).toBeUndefined();
    expect(
      committedDraftText(
        client.getSnapshot(),
        { commandId: "first", sessionId: "s1-session", raw: "Synthetic first request" },
        "Synthetic first request",
      ),
    ).toBe("");
    expect(
      renderToStaticMarkup(createElement(Transcript, { state: client.getSnapshot() })),
    ).not.toContain("Synthetic saved answer");
    expect(transport.sent).toHaveLength(1);
    await submit("recovery", "Synthetic recovery");
    replay("recovered");
    expect(client.getSnapshot().transcript.map((item) => item.text)).toEqual([
      "Synthetic first request",
      "Synthetic recovery",
      "Synthetic saved answer.",
    ]);
    expect(client.getSnapshot().pendingCommandIds).toEqual([]);
    expect(transport.sent).toHaveLength(2); // Only the two deliberate requests.
  } finally {
    client.stop();
  }
});
