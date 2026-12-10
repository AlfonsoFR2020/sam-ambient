import { createElement } from "react";
import { renderToStaticMarkup as render } from "react-dom/server";
import { expect, it } from "vitest";
import journey from "../../tests/fixtures/s7_protocol_journey.json";
import { Transcript } from "../src/App";
import { AgencyConsole } from "../src/agency/Console";
import { ConversationControls } from "../src/ConversationControls";
import { MemoryManager } from "../src/memory/Manager";
import type { ControlCommand, ProtocolEvent } from "../src/protocol/types";
import { SavedHistory } from "../src/SavedHistory";
import { ProtocolClient } from "../src/state/client";
import { FaultClock, FaultTransport } from "./fixtures/conversation-faults";
import { savedSession } from "./fixtures/r5-continuity";

function ready(...args: Parameters<typeof savedSession>) {
  const e = savedSession(...args);
  return {
    ...e,
    payload: {
      ...e.payload,
      conversation: { ...(e.payload.conversation as Record<string, unknown>), history_read: true },
    },
  };
}
async function setup() {
  const transport = new FaultTransport(),
    clock = new FaultClock(),
    client = new ProtocolClient(transport, clock);
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  transport.observers.at(-1)?.onEvent({
    ...savedSession(),
    payload: {
      ...savedSession().payload,
      conversation: {
        ...(savedSession().payload.conversation as Record<string, unknown>),
        history_read: true,
      },
    },
  });
  return { client, transport, clock };
}
function reply(command: ControlCommand, changes: Record<string, unknown> = {}): ProtocolEvent {
  return {
    protocol: 1,
    type: "control.acknowledged",
    session_id: command.session_id,
    monotonic_ms: 5,
    payload: {
      command_id: command.command_id,
      command_type: command.type,
      history_page: {
        request_id: command.command_id,
        target_session_id: command.payload.target_session_id,
        runtime_id: command.payload.runtime_id,
        revision: command.payload.expected_revision,
        messages: [
          {
            sequence: 1,
            turn_id: "saved",
            role: "user",
            text: "Synthetic <img src=x onerror=attack>",
            committed_at_ms: 1,
            truncated: false,
          },
        ],
        has_more: false,
        next_cursor: null,
        ...changes,
      },
    },
  };
}
it("read-only preview is correlated, inert, bounded and separate from active transcript", async () => {
  const { client, transport } = await setup();
  try {
    await client.sendControl({
      protocol: 1,
      type: "control.user_message.submit",
      command_id: "held-draft",
      monotonic_ms: 1,
      session_id: client.getSnapshot().sessionId,
      payload: { text: "Synthetic mounted draft" },
    });
    const before = client.getSnapshot().transcript;
    await client.inspectHistory("shared-prefix-two");
    const command = transport.sent.at(-1);
    if (!command) throw Error("missing command");
    expect(command.type).toBe("control.conversation.history.read");
    expect(client.getSnapshot().historyRead?.status).toBe("pending");
    transport.observers.at(-1)?.onEvent(reply(command));
    const state = client.getSnapshot();
    expect(state.sessionId).toBe("shared-prefix-one");
    expect(state.transcript).toBe(before);
    expect(state.pendingUserMessageId).toBe("held-draft");
    expect(state.historyRead?.status).toBe("loaded");
    const n = transport.sent.length;
    const html = render(
      createElement(SavedHistory, {
        state,
        read: () => {
          throw Error("inert");
        },
        close: () => {
          throw Error("inert");
        },
      }),
    );
    expect(html).toContain("active conversation and composer have not changed");
    expect(html).toContain("&lt;img");
    expect(html).not.toContain("<img");
    render(createElement(MemoryManager, { client, connected: true, open: true }));
    render(createElement(AgencyConsole, { client, connected: true, open: true }));
    expect(transport.sent).toHaveLength(n);
    transport.observers.at(-1)?.onEvent(reply(command));
    expect(client.getSnapshot()).toBe(state);
  } finally {
    client.stop();
  }
});
it("older/newer pages replace one bounded view and never append duplicate transcript", async () => {
  const { client, transport } = await setup();
  try {
    await client.inspectHistory("shared-prefix-one");
    let c = transport.sent.at(-1);
    if (!c) throw Error("read");
    transport.observers
      .at(-1)
      ?.onEvent(reply(c, { next_cursor: "signed-boundary", has_more: true }));
    await client.inspectHistory("shared-prefix-one", "older");
    c = transport.sent.at(-1);
    if (!c) throw Error("read");
    expect(c.payload.cursor).toBe("signed-boundary");
    transport.observers.at(-1)?.onEvent(
      reply(c, {
        messages: [
          {
            sequence: 2,
            turn_id: "older",
            role: "assistant",
            text: "Older",
            committed_at_ms: 1,
            truncated: false,
          },
        ],
      }),
    );
    expect(client.getSnapshot().historyRead?.page?.entries).toHaveLength(1);
    expect(client.getSnapshot().transcript).toHaveLength(0);
    await client.inspectHistory("shared-prefix-one", "newer");
    expect(transport.sent.at(-1)?.payload.cursor).toBeNull();
  } finally {
    client.stop();
  }
});
it.each(["request_id", "target_session_id", "runtime_id", "revision"])(
  "rejects a history reply with wrong %s",
  async (field) => {
    const { client, transport } = await setup();
    try {
      await client.inspectHistory("shared-prefix-two");
      const c = transport.sent.at(-1);
      if (!c) throw Error("read");
      const before = client.getSnapshot();
      transport.observers
        .at(-1)
        ?.onEvent(reply(c, { [field]: field === "revision" ? 99 : "foreign" }));
      expect(client.getSnapshot()).toBe(before);
    } finally {
      client.stop();
    }
  },
);
it("selection retirement and timeout never replay a read or admit a late page", async () => {
  const { client, transport, clock } = await setup();
  try {
    await client.inspectHistory("shared-prefix-two");
    const c = transport.sent.at(-1);
    if (!c) throw Error("read");
    client.closeHistory();
    await client.inspectHistory("shared-prefix-one");
    transport.observers.at(-1)?.onEvent(reply(c));
    expect(client.getSnapshot().historyRead?.targetSessionId).toBe("shared-prefix-one");
    expect(client.getSnapshot().historyRead?.status).toBe("pending");
    const n = transport.sent.length;
    clock.advance(30000);
    expect(client.getSnapshot().historyRead?.status).toBe("failed");
    expect(transport.sent).toHaveLength(n);
  } finally {
    client.stop();
  }
});
it("old socket replies cannot populate reconnect; pending Console is uncertain and no read replays", async () => {
  const { client, transport, clock } = await setup();
  try {
    await client.inspectHistory("shared-prefix-two");
    const c = transport.sent.at(-1);
    if (!c) throw Error("read");
    const old = transport.observers.at(-1);
    old?.onEvent(reply(c));
    await client.executeCapability("system.info", {});
    const n = transport.sent.length;
    old?.onDisconnect();
    expect(client.getSnapshot().historyRead?.status).toBe("stale");
    expect(client.getAgencySnapshot().at(-1)?.state).toBe("uncertain");
    clock.advance(601);
    await Promise.resolve();
    await Promise.resolve();
    await client.inspectHistory("shared-prefix-two");
    expect(transport.sent).toHaveLength(n);
    old?.onEvent(reply(c));
    transport.observers.at(-1)?.onEvent(ready("shared-prefix-one", 0, 20));
    expect(transport.sent).toHaveLength(n);
    expect(client.getSnapshot().historyRead?.status).toBe("stale");
  } finally {
    client.stop();
  }
});
it("a fresh revision retires pending reads; malformed or oversized records fail without disclosure", async () => {
  const { client, transport } = await setup();
  try {
    await client.inspectHistory("shared-prefix-two");
    const c = transport.sent.at(-1);
    if (!c) throw Error("read");
    transport.observers.at(-1)?.onEvent(ready("shared-prefix-one", 1, 20));
    expect(client.getSnapshot().historyRead).toBeUndefined();
    await client.inspectHistory("shared-prefix-two");
    const next = transport.sent.at(-1);
    if (!next) throw Error("read");
    transport.observers.at(-1)?.onEvent(reply(next, { messages: Array(26).fill({}) }));
    expect(client.getSnapshot().historyRead?.status).toBe("failed");
    expect(client.getSnapshot().historyRead?.page).toBeUndefined();
  } finally {
    client.stop();
  }
});
it("empty, long-ID, Unicode and disconnected preview components retain compact truthful semantics", async () => {
  const { client, transport } = await setup();
  try {
    await client.inspectHistory("shared-prefix-two");
    const c = transport.sent.at(-1);
    if (!c) throw Error("read");
    transport.observers.at(-1)?.onEvent(reply(c, { messages: [] }));
    const state = client.getSnapshot();
    const html = render(createElement(SavedHistory, { state, read: () => {}, close: () => {} }));
    expect(html).toContain("No committed messages");
    expect(html).not.toContain("Older saved messages");
    expect(html).toContain("Refresh saved history");
    const long = {
      ...state,
      connection: "offline" as const,
      historyRead: state.historyRead
        ? {
            ...state.historyRead,
            targetSessionId: "a".repeat(128),
            page: {
              entries: [
                {
                  id: "unicode",
                  turnId: "u",
                  role: "user" as const,
                  text: "🌋".repeat(16384),
                  monotonicMs: 1,
                  interrupted: false,
                },
              ],
              hasMore: false,
              nextCursor: null,
            },
          }
        : undefined,
    };
    expect(
      render(createElement(SavedHistory, { state: long, read: () => {}, close: () => {} })),
    ).toContain("Last received saved history");
    expect(
      render(
        createElement(ConversationControls, {
          state,
          act: () => {
            throw Error("navigation");
          },
          hasDraft: true,
        }),
      ),
    ).toContain("Send or clear your draft");
  } finally {
    client.stop();
  }
});
it("replays actual runtime/SQLite exploration across preview, append, Resume and tool revocation", async () => {
  const transport = new FaultTransport(),
    clock = new FaultClock(),
    client = new ProtocolClient(transport, clock);
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  const stage = (name: string) => {
    const s = journey.find((x) => x.name === name);
    if (!s) throw Error(name);
    return s;
  };
  const replay = (name: string) => {
    for (const event of stage(name).events)
      transport.observers.at(-1)?.onEvent(event as ProtocolEvent);
  };
  const admit = (name: string) => {
    const c = transport.sent.at(-1);
    if (!c) throw Error("read");
    const raw = structuredClone(
      stage(name).events.find((e) => "history_page" in e.payload),
    ) as unknown as ProtocolEvent;
    raw.payload.command_id = c.command_id;
    (raw.payload.history_page as Record<string, unknown>).request_id = c.command_id;
    transport.observers.at(-1)?.onEvent(raw);
  };
  try {
    for (const name of ["startup", "recovered", "answer", "revoked"]) replay(name);
    const active = client.getSnapshot().sessionId;
    expect(client.getSnapshot().capabilityAuthorityActive).toBe(false);
    expect(client.getSnapshot().transcript.map((x) => x.role)).toEqual(["user", "assistant"]);
    await client.inspectHistory("s7-retained");
    admit("preview");
    expect(client.getSnapshot().sessionId).toBe(active);
    expect(client.getSnapshot().historyRead?.page?.entries).toHaveLength(20);
    const html = render(
      createElement(Transcript, {
        state: client.getSnapshot(),
        onRead: () => {},
        onClose: () => {},
      }),
    );
    expect(html).toContain("Inspecting a retained conversation");
    await client.inspectHistory("s7-retained", "older");
    admit("older");
    expect(client.getSnapshot().historyRead?.page?.entries.at(-1)?.turnId).toBe("old-60");
    client.closeHistory();
    replay("resumed");
    expect(client.getSnapshot().sessionId).toBe("s7-retained");
    expect(client.getSnapshot().historyRead).toBeUndefined();
    expect(transport.sent.every((c) => c.type === "control.conversation.history.read")).toBe(true);
    const sent = transport.sent.length;
    render(createElement(MemoryManager, { client, connected: true, open: true }));
    render(createElement(AgencyConsole, { client, connected: true, open: true }));
    expect(transport.sent).toHaveLength(sent);
    const retired = transport.observers.at(-1);
    retired?.onDisconnect();
    clock.advance(601);
    await Promise.resolve();
    await Promise.resolve();
    const waiting = client.getSnapshot();
    retired?.onEvent(stage("resumed").events.at(-1) as ProtocolEvent);
    expect(client.getSnapshot()).toBe(waiting);
    expect(transport.sent).toHaveLength(sent);
    replay("resumed");
    expect(client.getSnapshot().sessionId).toBe("s7-retained");
    expect(client.getSnapshot().capabilityAuthorityActive).toBe(false);
    expect(transport.sent).toHaveLength(sent);
  } finally {
    client.stop();
  }
});

it("older cores without a read advertisement never receive a speculative history command", async () => {
  const transport = new FaultTransport(),
    clock = new FaultClock(),
    client = new ProtocolClient(transport, clock);
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  try {
    transport.observers.at(-1)?.onEvent(savedSession());
    await client.inspectHistory("shared-prefix-two");
    expect(transport.sent).toHaveLength(0);
  } finally {
    client.stop();
  }
});

it("paging never briefly publishes live view between two saved pages", async () => {
  const { client, transport } = await setup();
  try {
    await client.inspectHistory("shared-prefix-two");
    const c = transport.sent.at(-1);
    if (!c) throw Error("read");
    transport.observers.at(-1)?.onEvent(reply(c, { has_more: true, next_cursor: "next" }));
    const visible: boolean[] = [];
    const stop = client.subscribe(() => visible.push(Boolean(client.getSnapshot().historyRead)));
    await client.inspectHistory("shared-prefix-two", "older");
    stop();
    expect(visible.length).toBeGreaterThan(0);
    expect(visible.every(Boolean)).toBe(true);
  } finally {
    client.stop();
  }
});

it("history source preserves exact whitespace, bounded wrapping and explicit focus handoff", async () => {
  const mod = "node:fs",
    fs = await import(mod);
  const css = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
  expect(css).toMatch(/\.saved-history__text\s*\{[^}]*white-space: pre-wrap/);
  const app = fs.readFileSync(new URL("../src/App.tsx", import.meta.url), "utf8");
  const read = app.slice(
    app.indexOf("onRead={(id, direction)"),
    app.indexOf("onClose=", app.indexOf("onRead={(id, direction)")),
  );
  expect(read).toContain("setHistoryFocusRequest");
});
