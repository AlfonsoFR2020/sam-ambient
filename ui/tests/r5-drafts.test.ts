import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { ConversationControls } from "../src/ConversationControls";
import {
  composerNeedsReview,
  draftRecoveryNotice,
  isRepeatedPendingDraft,
} from "../src/state/draft";
import { reduceProtocolEvent, resetUiState } from "../src/state/reducer";
import { savedSession } from "./fixtures/r5-continuity";

it("R5-F mounted text requires deliberate review after an external session change", () => {
  expect(composerNeedsReview("two", "one", "Unsent text")).toBe(true);
  expect(composerNeedsReview("one", "one", "Unsent text")).toBe(false);
  expect(composerNeedsReview("two", "one", "")).toBe(false);
  expect(composerNeedsReview("two", undefined, "Before readiness")).toBe(true);
});

it("blocks a repeated pending draft but permits an edit or deliberate retry", () => {
  const ready = reduceProtocolEvent(resetUiState(), savedSession());
  const submitted = { commandId: "send", sessionId: ready.sessionId, raw: "Synthetic text" };
  const pending = { ...ready, pendingUserMessageId: "send" };
  expect(isRepeatedPendingDraft(pending, submitted, " Synthetic text ")).toBe(true);
  expect(isRepeatedPendingDraft(pending, submitted, "New text")).toBe(false);
  expect(isRepeatedPendingDraft(ready, submitted, submitted.raw)).toBe(false);
});

it("R5-E session-changing actions explain their unsent-text guard without blocking metadata inspection", () => {
  const state = reduceProtocolEvent(resetUiState(), savedSession());
  const html = renderToStaticMarkup(
    createElement(ConversationControls, { state, hasDraft: true, act: () => {} }),
  );
  expect(html).toContain("Send or clear your draft before changing conversations");
  expect(html).toMatch(/disabled="">New conversation/);
});

it("R5-F ACK and ambiguous restored text do not establish command commitment", () => {
  const state = reduceProtocolEvent(resetUiState(), savedSession());
  const submitted = { commandId: "send", sessionId: state.sessionId, raw: "Synthetic text" };
  expect(draftRecoveryNotice(state, submitted, submitted.raw)).toContain("not confirmed");
  expect(
    draftRecoveryNotice(
      {
        ...state,
        transcript: [
          { id: "saved", role: "user", text: submitted.raw, interrupted: false, monotonicMs: 1 },
        ],
      },
      submitted,
      submitted.raw,
    ),
  ).toContain("not confirmed");
  expect(
    draftRecoveryNotice(
      {
        ...state,
        transcript: [
          {
            id: "confirmed",
            commandId: "send",
            role: "user",
            text: submitted.raw,
            interrupted: false,
            monotonicMs: 1,
          },
        ],
      },
      submitted,
      submitted.raw,
    ),
  ).toBeUndefined();
});
