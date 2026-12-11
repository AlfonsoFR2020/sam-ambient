import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { Transcript } from "../src/App";
import { conversationSnapshot, historyPage } from "../src/state/conversations";
import { reduceProtocolEvent, resetUiState } from "../src/state/reducer";
import { savedSession } from "./fixtures/r5-continuity";

it("R5-D empty and limited history remain inspectable rather than disappearing", () => {
  const state = { ...resetUiState(), ...conversationSnapshot(savedSession()) };
  const html = renderToStaticMarkup(createElement(Transcript, { state }));
  expect(html).toContain("No committed messages in this conversation");
  expect(html).not.toContain("Latest messages"); // S4: no inert paging for empty history.
});

it("R5-G a later authoritative completion replaces an unsaved snapshot placeholder exactly once", () => {
  const ready = savedSession();
  ready.payload.state = "THINKING";
  ready.turn_id = "turn";
  ready.generation_id = "g";
  (ready.payload.conversation as Record<string, unknown>).draft = {
    turn_id: "turn",
    generation_id: "g",
    text: "Generated only",
    complete: true,
  };
  let state = reduceProtocolEvent(resetUiState(), ready);
  expect(renderToStaticMarkup(createElement(Transcript, { state }))).not.toContain("Copy response");
  const completion = {
    protocol: 1 as const,
    type: "model.completed",
    session_id: ready.session_id,
    monotonic_ms: 2,
    turn_id: "turn",
    generation_id: "g",
    payload: { text: "Confirmed answer" },
  };
  state = reduceProtocolEvent(state, completion);
  expect(state.transcript).toHaveLength(1);
  expect(state.transcript[0].text).toBe("Confirmed answer");
  expect(state.transcript[0].uncommitted).not.toBe(true);
  expect(renderToStaticMarkup(createElement(Transcript, { state }))).toContain("Copy response");
  const truncated = { ...state, transcript: [{ ...state.transcript[0], truncated: true }] };
  const markup = renderToStaticMarkup(createElement(Transcript, { state: truncated }));
  expect(markup).toContain("Copy excerpt");
  expect(markup).not.toContain("Copy response");
});

it("R5-G a generated draft is not a saved assistant message and cannot duplicate a stored turn", () => {
  const event = savedSession();
  const data = event.payload.conversation as Record<string, unknown>;
  data.draft = {
    turn_id: "turn",
    generation_id: "g",
    text: "Generated only",
    complete: true,
    interrupted: false,
  };
  const snapshot = conversationSnapshot(event);
  expect(snapshot?.transcript[0]).toHaveProperty("uncommitted", true);
  data.history = [{ turn_id: "turn", role: "assistant", text: "Saved answer" }];
  expect(conversationSnapshot(event)?.transcript.map((e) => e.text)).toEqual(["Saved answer"]);
});

it("R5-L live history stays intact while the rendered page has at most 50 messages", () => {
  let state = reduceProtocolEvent(resetUiState(), savedSession());
  for (let index = 0; index < 75; index++) {
    state = reduceProtocolEvent(state, {
      protocol: 1,
      type: "turn.committed",
      session_id: state.sessionId,
      monotonic_ms: index + 2,
      turn_id: `turn-${index}`,
      payload: { text: `Synthetic ${index}` },
    });
  }
  expect(state.transcript).toHaveLength(75);
  expect(state.transcript[0].text).toBe("Synthetic 0");
  expect(state.transcript.at(-1)?.text).toBe("Synthetic 74");
  const html = renderToStaticMarkup(createElement(Transcript, { state }));
  expect(html.match(/<article /g)).toHaveLength(50);
  expect(html).toContain("Earlier messages");
  expect(html).toContain("Showing 26–75 of 75 received messages");
  const latest = historyPage(state.transcript);
  const earlier = historyPage(state.transcript, latest.start);
  expect([...earlier.entries, ...latest.entries]).toEqual(state.transcript);
  expect(historyPage(state.transcript, earlier.end + 50)).toEqual(latest);
});

it("R5-L local paging does not truncate received Unicode text or mutate its source", () => {
  let state = reduceProtocolEvent(resetUiState(), savedSession());
  for (let index = 0; index < 4; index++) {
    state = reduceProtocolEvent(state, {
      protocol: 1,
      type: "turn.committed",
      session_id: state.sessionId,
      monotonic_ms: index + 2,
      turn_id: `turn-${index}`,
      payload: { text: "😀".repeat(16001) },
    });
  }
  expect(state.transcript.reduce((size, entry) => size + Array.from(entry.text).length, 0)).toBe(
    64004,
  );
  expect(historyPage(state.transcript).entries).toEqual(state.transcript);
  expect(historyPage(state.transcript, Number.NaN).entries).toEqual(state.transcript);
  expect(state.transcript.some((entry) => entry.text.includes("\uFFFD"))).toBe(false);
});
