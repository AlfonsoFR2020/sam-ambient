import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import trace from "../../tests/fixtures/r5_protocol_journey.json";
import { Transcript } from "../src/App";
import { AgencyConsole } from "../src/agency/Console";
import { ConversationControls } from "../src/ConversationControls";
import { commandForAction } from "../src/controls/model";
import { MemoryManager } from "../src/memory/Manager";
import type { ProtocolEvent } from "../src/protocol/types";
import { ProtocolClient } from "../src/state/client";
import { committedDraftText, composerNeedsReview } from "../src/state/draft";
import { FaultClock, FaultTransport } from "./fixtures/conversation-faults";

it("R5-H/K replays SQLite owner selection, delayed ACK, committed answer, reconnect and return across real client and panels", async () => {
  const transport = new FaultTransport();
  const clock = new FaultClock();
  const client = new ProtocolClient(transport, clock);
  const stages = trace as unknown as { name: string; events: ProtocolEvent[] }[];
  const emit = (event: ProtocolEvent) => transport.observers.at(-1)?.onEvent(event);
  const replay = (name: string) => {
    const section = stages.find((item) => item.name === name);
    expect(section).toBeDefined();
    for (const event of section?.events ?? []) emit(event);
    clock.advance(20);
  };
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  try {
    replay("restored");
    expect(client.getSnapshot().transcript.map((item) => item.text)).toEqual([
      "Synthetic retained question",
      "Synthetic retained answer",
    ]);
    replay("denied-and-stale");
    expect(client.getSnapshot().sessionId).toBe("r5-original");
    const command = commandForAction(
      { type: "conversation.resume", sessionId: "r5-retained" },
      client.getSnapshot(),
      { nowMs: () => 1, nextId: () => "resume" },
    );
    if (!command) throw new Error("Expected stored conversation owner command");
    expect(command.payload).toEqual({
      action: "resume",
      target_session_id: "r5-retained",
      expected_revision: 0,
    });
    await client.sendControl(command);
    // A real ACK delayed ahead of its published snapshot cannot activate a session.
    const resumed = stages.find((section) => section.name === "resumed");
    const ack = resumed?.events.find((event) => event.type === "control.acknowledged");
    if (!ack) throw new Error("Missing backend ACK");
    emit({ ...ack, session_id: "r5-original" });
    expect(client.getSnapshot().sessionId).toBe("r5-original");
    replay("resumed");
    expect(client.getSnapshot().sessionId).toBe("r5-retained");
    expect(client.getSnapshot().conversation?.incompleteTurns).toBe(1);
    expect(
      composerNeedsReview(client.getSnapshot().sessionId, "r5-original", "Unsent mounted draft"),
    ).toBe(true);
    const typed = commandForAction(
      { type: "user_message.submit", text: "Synthetic next turn" },
      client.getSnapshot(),
      { nowMs: () => 10, nextId: () => "typed" },
    );
    if (!typed) throw new Error("Missing typed owner command");
    await client.sendControl(typed);
    replay("answered");
    expect(
      committedDraftText(
        client.getSnapshot(),
        { sessionId: "r5-retained", commandId: "typed", raw: "Synthetic next turn" },
        "Edited draft",
      ),
    ).toBe("Edited draft");
    expect(client.getSnapshot().transcript.map((item) => item.text)).toEqual([
      "Synthetic unfinished request",
      "Synthetic next turn",
      "Your color is green.",
    ]);
    const socket = transport.observers.at(-1);
    const sends = transport.sent.length;
    socket?.onDisconnect("synthetic disconnect");
    clock.advance(600);
    await Promise.resolve();
    await Promise.resolve();
    replay("fresh-snapshot");
    const current = client.getSnapshot();
    // History does not persist command IDs, so equal restored text cannot retire an ambiguous submission.
    expect(
      committedDraftText(
        current,
        { sessionId: "r5-retained", commandId: "typed", raw: "Synthetic next turn" },
        "Synthetic next turn",
      ),
    ).toBeUndefined();
    socket?.onEvent(stages[0].events[0]);
    expect(client.getSnapshot()).toBe(current);
    for (const element of [
      createElement(AgencyConsole, { client, connected: true, open: true }),
      createElement(MemoryManager, { client, connected: true, open: true }),
      createElement(ConversationControls, {
        state: current,
        act: () => {
          throw new Error("Navigation cannot send");
        },
      }),
      createElement(Transcript, { state: current }),
    ])
      renderToStaticMarkup(element);
    expect(transport.sent).toHaveLength(sends); // No replay, tool action or Memory mutation from navigation.
    const active = client.getSnapshot();
    emit({ ...stages[0].events[0], monotonic_ms: 10000 });
    expect(client.getSnapshot().sessionId).toBe(active.sessionId); // Same runtime, older session/revision.
    replay("returned");
    expect(client.getSnapshot().sessionId).toBe("r5-original");
    expect(client.getSnapshot().transcript.map((item) => item.text)).toEqual([
      "Synthetic retained question",
      "Synthetic retained answer",
    ]);
    expect(client.getSnapshot().model).toBe("r5-exact");
  } finally {
    client.stop();
  }
});
