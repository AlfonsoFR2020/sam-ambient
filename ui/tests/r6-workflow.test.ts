import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import trace from "../../tests/fixtures/r6_protocol_journey.json";
import { StartupCard, Transcript } from "../src/App";
import { AgencyConsole } from "../src/agency/Console";
import { ConversationControls } from "../src/ConversationControls";
import { type ControlAction, commandForAction } from "../src/controls/model";
import { MemoryManager } from "../src/memory/Manager";
import type { ProtocolEvent } from "../src/protocol/types";
import { ProtocolClient } from "../src/state/client";
import { committedDraftText, composerNeedsReview } from "../src/state/draft";
import { statusPresentation } from "../src/status";
import { FaultClock, FaultTransport } from "./fixtures/conversation-faults";

it("R6-F traverses the actual runtime release workflow through production client, reducers and panels", async () => {
  const transport = new FaultTransport(),
    clock = new FaultClock();
  const client = new ProtocolClient(transport, clock);
  const sections = trace as unknown as { name: string; events: ProtocolEvent[] }[];
  const aliases = new Map<string, string>();
  const map = (value: unknown): unknown =>
    typeof value === "string"
      ? (aliases.get(value) ?? value)
      : Array.isArray(value)
        ? value.map(map)
        : value && typeof value === "object"
          ? Object.fromEntries(Object.entries(value).map(([key, item]) => [key, map(item)]))
          : value;
  const replay = (name: string) => {
    const section = sections.find((item) => item.name === name);
    if (!section) throw new Error(`Missing actual runtime stage ${name}`);
    for (const event of section.events) transport.observers.at(-1)?.onEvent(map(event));
    clock.advance(20);
    // S4 connects presentation to every real runtime stage without navigation effects.
    const before = transport.sent.length,
      state = client.getSnapshot();
    const sessions = renderToStaticMarkup(
      createElement(ConversationControls, {
        state,
        act: () => {
          throw new Error("inert navigation");
        },
      }),
    );
    const history = renderToStaticMarkup(createElement(Transcript, { state }));
    if (state.sessionId && state.connection === "connected")
      expect(sessions).toContain("Current conversation</output>");
    if (!state.transcript.length) expect(history).not.toContain("Earlier messages");
    expect(transport.sent).toHaveLength(before);
  };
  const act = async (action: ControlAction, identity: string) => {
    const command = commandForAction(action, client.getSnapshot(), {
      nowMs: () => clock.now,
      nextId: () => identity,
    });
    if (!command) throw new Error("Expected supported owner command");
    await client.sendControl(command);
  };
  const capability = async (identity: string, kind: string, args: Record<string, unknown>) => {
    const id = await client.executeCapability(kind, args);
    if (!id) throw new Error("Expected explicit owner capability request");
    aliases.set(identity, id);
    return id;
  };
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  try {
    replay("startup");
    expect(client.getSnapshot().model).toBeUndefined();
    expect(statusPresentation(client.getSnapshot()).label).not.toBe("Ready");
    const initialSends = transport.sent.length;
    renderToStaticMarkup(
      createElement(StartupCard, { state: client.getSnapshot(), embedded: true }),
    );
    renderToStaticMarkup(createElement(Transcript, { state: client.getSnapshot() }));
    expect(transport.sent).toHaveLength(initialSends);
    await act(
      { type: "model.select", provider: "fake", model: "r6-exact", remember: false },
      "load",
    );
    replay("recovered");
    expect(client.getSnapshot().model).toBe("r6-exact");
    await act({ type: "user_message.submit", text: "Synthetic first answer" }, "typed");
    transport.observers.at(-1)?.onEvent({
      protocol: 1,
      type: "control.acknowledged",
      session_id: "r6-original",
      monotonic_ms: 1,
      payload: { command_id: "unrelated", command_type: "control.user_message.submit" },
    });
    expect(client.getSnapshot().pendingUserMessageId).toBe("typed");
    replay("answer");
    expect(
      committedDraftText(
        client.getSnapshot(),
        { commandId: "typed", sessionId: "r6-original", raw: "Synthetic first answer" },
        "Synthetic first answer",
      ),
    ).toBe("");
    await act({ type: "audio_settings.set", inputGain: 99, outputGain: 1 }, "gain");
    replay("preference-rejected");
    expect(client.getSnapshot().audioSettings).toEqual({ inputGain: 1, outputGain: 1 });
    await act({ type: "conversation.resume", sessionId: "r6-retained" }, "resume");
    replay("resumed");
    expect(client.getSnapshot().sessionId).toBe("r6-retained");
    expect(client.getSnapshot().transcript[0].text).toBe("Synthetic retained question");
    const mountedDraft = { sessionId: "r6-retained", raw: "Synthetic unsent text" };
    const messages = client.getSnapshot().transcript;
    const beforePanels = transport.sent.length;
    renderToStaticMarkup(
      createElement(ConversationControls, {
        state: client.getSnapshot(),
        hasDraft: true,
        act: () => {
          throw new Error("Navigation cannot execute");
        },
      }),
    );
    renderToStaticMarkup(createElement(MemoryManager, { client, connected: true, open: true }));
    expect(transport.sent).toHaveLength(beforePanels);
    await capability("memory-create", "memory.create", {
      kind: "preference",
      scope: "personal",
      content: "Synthetic reviewed preference",
    });
    await capability("memory-list", "memory.list", {});
    replay("memory");
    expect(
      client.getAgencySnapshot().find((item) => item.id === aliases.get("memory-list"))?.result
        ?.records,
    ).toBeDefined();
    const consoleId = await capability("console", "files.read", {
      root: "workspace",
      path: "notes.txt",
    });
    replay("console-pending");
    expect(client.getAgencySnapshot().find((item) => item.id === consoleId)?.acknowledged).toBe(
      true,
    );
    expect(
      client.getAgencySnapshot().find((item) => item.id === consoleId)?.result,
    ).toBeUndefined();
    const oldSocket = transport.observers.at(-1);
    const sends = transport.sent.length;
    oldSocket?.onDisconnect();
    expect(client.getAgencySnapshot().find((item) => item.id === consoleId)?.state).toBe(
      "uncertain",
    );
    clock.advance(600);
    await Promise.resolve();
    await Promise.resolve();
    expect(client.getSnapshot().connection).toBe("connecting");
    expect(
      client
        .getAgencySnapshot()
        .filter((item) => item.capability.startsWith("memory."))
        .every((item) => item.result === undefined),
    ).toBe(true);
    replay("reattach");
    expect(client.getSnapshot().transcript.map((item) => item.text)).toEqual(
      messages.map((item) => item.text),
    );
    expect(
      composerNeedsReview(client.getSnapshot().sessionId, mountedDraft.sessionId, mountedDraft.raw),
    ).toBe(false);
    expect(transport.sent).toHaveLength(sends);
    const current = client.getSnapshot();
    oldSocket?.onEvent(sections[0].events[0]);
    expect(client.getSnapshot()).toBe(current);
    await act({ type: "capabilities.revoke_all" }, "revoke");
    replay("revoked");
    expect(client.getSnapshot().capabilityAuthorityActive).toBe(false);
    await capability("memory-revoked", "memory.list", {});
    replay("denied-after-revoke");
    expect(
      client.getAgencySnapshot().find((item) => item.id === aliases.get("memory-revoked"))?.state,
    ).toBe("denied");
    renderToStaticMarkup(createElement(AgencyConsole, { client, connected: true, open: true }));
    replay("final");
    expect(client.getSnapshot().model).toBe("r6-exact");
    expect(client.getSnapshot().pendingCommandIds).toEqual([]);
    expect(client.getSnapshot().capabilityAuthorityActive).toBe(false);
    expect(client.getSnapshot().transcript.map((item) => item.text)).toEqual([
      "Synthetic retained question",
    ]);
  } finally {
    client.stop();
  }
});
