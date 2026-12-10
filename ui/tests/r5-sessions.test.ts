import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { ConversationControls } from "../src/ConversationControls";
import { reduceProtocolEvent, resetUiState, withConnection } from "../src/state/reducer";
import { savedSession } from "./fixtures/r5-continuity";

it("R5-C session metadata survives projection and identity labels cannot collapse to eight characters", () => {
  const state = reduceProtocolEvent(resetUiState(), savedSession());
  expect(state.conversation?.retained[1]).toHaveProperty("updatedAtMs", 2000);
  const html = renderToStaticMarkup(createElement(ConversationControls, { state, act: () => {} }));
  expect(html).toContain("shared-prefix-one");
  expect(html).toContain("shared-prefix-two");
  expect(html).toContain("1970-01-01");
});

it("R5-C an empty retained list and a disconnected current session have truthful labels", () => {
  let state = reduceProtocolEvent(resetUiState(), savedSession());
  if (!state.conversation) throw new Error("Expected saved session fixture");
  state = { ...state, conversation: { ...state.conversation, retained: [] } };
  const html = renderToStaticMarkup(createElement(ConversationControls, { state, act: () => {} }));
  expect(html).toContain("No other retained conversations");
  const offline = renderToStaticMarkup(
    createElement(ConversationControls, { state: withConnection(state, "offline"), act: () => {} }),
  );
  expect(offline).toContain("Last confirmed conversation");
});
