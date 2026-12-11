import { createElement } from "react";
import { renderToStaticMarkup as render } from "react-dom/server";
import { expect, it } from "vitest";
import admissionTrace from "../../tests/fixtures/s4_admission.json";
import { Transcript } from "../src/App";
import appSource from "../src/App.tsx?raw";
import { ConversationControls } from "../src/ConversationControls";
import type { ProtocolEvent } from "../src/protocol/types";
import { ProtocolClient } from "../src/state/client";
import { conversationBlockReason, typedRequestBlockReason } from "../src/state/conversations";
import { reduceProtocolEvent, resetUiState, withConnection } from "../src/state/reducer";
import { FaultClock, FaultTransport } from "./fixtures/conversation-faults";
import { savedSession } from "./fixtures/r5-continuity";

const ready = () => reduceProtocolEvent(resetUiState(), savedSession());
it("S4-B full identity stays available without dominating the primary label", () => {
  const state = ready();
  const html = render(createElement(ConversationControls, { state, act: () => {} }));
  expect(html).toContain("Current conversation</output>");
  expect(html).toContain("<summary>Conversation details</summary>");
  expect(html).toContain("shared-prefix-one");
  expect(html).toContain('value="shared-prefix-two"');
  expect(html).toMatch(/Saved conversation 1/);
  expect(html).not.toMatch(/<option[^>]*>shared-prefix/);
  expect(state.sessionId).toBe("shared-prefix-one");
});
it("S4-C empty committed history keeps its region without three disabled paging buttons", () => {
  const html = render(createElement(Transcript, { state: ready() }));
  expect(html).toContain('aria-label="Conversation history"');
  expect(html).toContain("No committed messages in this conversation");
  expect(html).not.toContain("Earlier messages");
  expect(html).not.toContain("Newer messages");
  expect(html).not.toContain("Latest messages");
});
it("S4-C disconnected missing history is unavailable, not an endless loading promise", () => {
  const html = render(createElement(Transcript, { state: resetUiState() }));
  expect(html).toContain("History is unavailable while disconnected");
});
it("S4-C uncommitted work and last-received history remain distinguishable", () => {
  const state = { ...ready(), generationId: "pending", conversationalState: "THINKING" as const };
  expect(render(createElement(Transcript, { state }))).toContain("not saved yet");
  expect(render(createElement(Transcript, { state: withConnection(state, "offline") }))).toContain(
    "Last received history",
  );
});

it("S4-E tool revocation is distinct from owner connection loss", () => {
  const state = { ...ready(), capabilityAuthorityActive: false };
  expect(conversationBlockReason(state)).toBeUndefined();
  expect(conversationBlockReason(withConnection(state, "offline"))).toContain("Reconnect");
});

it("S4-E Send explains readiness without coupling it to capture or spoken output", () => {
  const state = { ...ready(), model: "confirmed", provider: "local" };
  expect(
    typedRequestBlockReason({ ...state, microphoneEnabled: false, ttsOutputEnabled: false }),
  ).toBeUndefined();
  expect(typedRequestBlockReason({ ...state, model: undefined })).toContain("Choose and load");
  expect(typedRequestBlockReason({ ...state, startupLifecycle: "loading_model" })).toBeUndefined();
  expect(
    typedRequestBlockReason({ ...state, model: undefined, startupLifecycle: "loading_model" }),
  ).toContain("acknowledgment is not readiness");
  expect(typedRequestBlockReason({ ...state, capabilityAuthorityActive: false })).toBeUndefined();
  expect(typedRequestBlockReason(withConnection(state, "connecting"))).toContain("Reconnect");
  expect(
    typedRequestBlockReason(withConnection(withConnection(state, "offline"), "connected")),
  ).toContain("confirm the current conversation");
  expect(typedRequestBlockReason(state, true)).toContain("Review this draft");
  expect(typedRequestBlockReason({ ...state, pendingShutdownId: "quit" })).toContain("stopping");
  expect(
    typedRequestBlockReason({
      ...state,
      generationId: "old",
      pendingUserMessageId: "pending",
      providerDiscovery: { status: "scanning" },
    }),
  ).toBeUndefined();
});
it("S4-D the compact empty lane preserves S3 normal-flow ownership and bounded scrolling", async () => {
  const name = "node:fs";
  const fs = (await import(name)) as { readFileSync(path: URL, encoding: string): string };
  const css = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
  expect(css).toContain("grid-template: auto minmax(0, 1fr) auto auto");
  expect(css).toContain(".desktop-stage > [hidden]");
  expect(css).toContain("max-height: min(82%, 560px)");
  expect(css).toMatch(/\.transcript__content\s*\{[^}]*overflow-wrap: anywhere/);
  expect(css).toMatch(/\.controls__request > div\s*\{[^}]*minmax\(0, 1fr\) auto/);
  expect(css).toMatch(/\.controls__conversation-details dd\s*\{[^}]*overflow-wrap: anywhere/);
});

it("S4-G Latest keeps focus in history when the short-history toolbar retires", () => {
  const end = appSource.indexOf("Latest messages");
  const handler = appSource.slice(appSource.lastIndexOf("onClick=", end), end);
  expect(handler).toContain("region.current?.focus({ preventScroll: true })");
});

it("S4-F replays actual revoked-tool/loading/saved SQLite snapshots without replaying actions", async () => {
  const clock = new FaultClock(),
    transport = new FaultTransport(),
    client = new ProtocolClient(transport, clock);
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  try {
    for (const name of ["revoked-loading", "saved-answer"]) {
      const stage = admissionTrace.find((v) => v.name === name);
      if (!stage) throw new Error("Missing actual runtime snapshot");
      for (const event of stage.events) transport.observers.at(-1)?.onEvent(event as ProtocolEvent);
      const state = client.getSnapshot();
      expect(state.capabilityAuthorityActive).toBe(false);
      expect(state.model).toBe("confirmed-old");
      expect(typedRequestBlockReason(state)).toBeUndefined();
      expect(
        render(
          createElement(ConversationControls, {
            state,
            act: () => {
              throw new Error("navigation must be inert");
            },
          }),
        ),
      ).toContain("Current conversation");
    }
    expect(client.getSnapshot().transcript.map((m) => m.role)).toEqual(["user", "assistant"]);
    expect(transport.sent).toHaveLength(0);
  } finally {
    client.stop();
  }
});
