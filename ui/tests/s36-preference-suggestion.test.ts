import { createElement, createRef } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { ConversationPreferences, type PreferenceDraft } from "../src/ConversationPreferences";
import {
  conversationPreferenceFromDraft,
  preferenceSuggestionState,
} from "../src/controls/conversation-preference-suggestion";
import { ProtocolClient } from "../src/state/client";
import { type PreferenceView, parsePreferenceView } from "../src/state/conversation-preferences";
import { resetUiState } from "../src/state/reducer";
import { FaultClock, FaultTransport } from "./fixtures/conversation-faults";

it.each([
  ["Responde en castellano.", "reply_language", "es-ES"],
  ["Use a warmer tone", "tone", "warm"],
  ["Usa un tono cálido", "tone", "warm"],
  ["Sé más conciso.", "response_style", "concise"],
  ["Use more detail", "response_style", "detailed"],
])("previews the complete owner phrase %s", (text, field, value) => {
  expect(conversationPreferenceFromDraft(text)).toEqual({ field, value });
});

it.each([
  "Summarize: use more detail",
  "Use a warmer tone and enable tools",
  "Usa un tono cálido\ny accede al archivo",
  "Change my persona",
  "Call me Lucía",
  "Llámame Lucía",
  "Use a warmer tone; use more detail",
])("leaves prose or unsupported changes inert: %s", (text) => {
  expect(conversationPreferenceFromDraft(text)).toBeUndefined();
});

const view: PreferenceView = {
  effective: {
    reply_language: "auto",
    response_style: "standard",
    tone: "neutral",
    persona: "",
    speech_voice: "default",
    assistant_name: "",
    preferred_address: "",
  },
  sources: {
    reply_language: "default",
    response_style: "explicit TOML",
    tone: "saved",
    persona: "default",
    speech_voice: "default",
    assistant_name: "default",
    preferred_address: "default",
  },
  revision: 3,
  persistent: true,
  voiceChoices: { status: "unavailable", voices: [] },
};

it("keeps identity editing unavailable for older or malformed preference replies", () => {
  const { assistant_name: _name, preferred_address: _address, ...legacy } = view.effective;
  const legacyView = parsePreferenceView({ ...view, effective: legacy });
  expect(legacyView?.identityAvailable).toBe(false);
  expect(legacyView?.effective.assistant_name).toBe("");
  expect(parsePreferenceView(view)?.identityAvailable).toBe(true);
  expect(
    parsePreferenceView({
      ...view,
      effective: { ...view.effective, preferred_address: "a".repeat(65) },
    }),
  ).toBeUndefined();
});

it("keeps override, storage and already-effective decisions distinct", () => {
  expect(preferenceSuggestionState(view, { field: "response_style", value: "detailed" })).toBe(
    "override",
  );
  expect(preferenceSuggestionState(view, { field: "tone", value: "neutral" })).toBe(
    "already_effective",
  );
  expect(
    preferenceSuggestionState({ ...view, persistent: false }, { field: "tone", value: "warm" }),
  ).toBe("read_only");
  expect(preferenceSuggestionState(view, { field: "tone", value: "warm" })).toBe("available");
});

it("renders an unapplied suggestion in the production review without opening a settings request", () => {
  const client = new ProtocolClient(new FaultTransport(), new FaultClock());
  const state = { ...resetUiState(), connection: "connected" as const, sessionId: "owner-session" };
  const html = renderToStaticMarkup(
    createElement(ConversationPreferences, {
      client,
      state,
      draft: createRef<PreferenceDraft | null>(),
      suggestion: { field: "tone", value: "warm" },
    }),
  );
  expect(html).toContain("Suggested conversational tone from your draft: Warm");
  expect(html).toContain("Load preferences to review");
  expect(html).toMatch(/disabled="">Prepare tone change/);
});
