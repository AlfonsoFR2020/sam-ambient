import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { StartupCard } from "../src/App";
import { ConversationControls } from "../src/ConversationControls";
import { resetUiState } from "../src/state/reducer";

it("offers the existing exact picker for an explicit change from an already ready model", () => {
  const state = {
    ...resetUiState(),
    connection: "connected" as const,
    sessionId: "session",
    provider: "lm-studio",
    model: "current",
    desiredProvider: "lm-studio",
    desiredModel: "current",
    startupLifecycle: "ready_transition" as const,
    providerCatalog: [
      {
        id: "lm-studio",
        running: true,
        models: ["current"],
        installedModels: ["current", "another"],
        detail: "synthetic inventory",
      },
    ],
  };
  const html = renderToStaticMarkup(createElement(StartupCard, { state, chooseModel: true }));
  expect(html).toContain("Conversational model");
  expect(html).toContain("another");
  expect(html).toContain("Load selected model");
});

it("puts the deliberate microphone prerequisite beside the policy selector", () => {
  const state = {
    ...resetUiState(),
    connection: "connected" as const,
    microphoneEnabled: true,
    interruptionPolicy: "standard" as const,
  };
  const html = renderToStaticMarkup(createElement(ConversationControls, { state, act: () => {} }));
  expect(html).toContain("Mute input to change policy");
  expect(html).toContain("Explicit controls only during responses");
});

it.each(["unavailable: model not ready", "failed after ready", "not configured", "unready"])(
  "does not advertise unavailable recognition as ready: %s",
  (sttStatus) => {
    const html = renderToStaticMarkup(
      createElement(StartupCard, { state: { ...resetUiState(), sttStatus }, embedded: true }),
    );
    expect(html).not.toContain("<dt>Speech input</dt><dd>Available</dd>");
  },
);

it("keeps an explicit picker visible until the owner closes it", () => {
  const state = { ...resetUiState(), startupLifecycle: "dismissed" as const };
  expect(
    renderToStaticMarkup(createElement(StartupCard, { state, dismissed: true, chooseModel: true })),
  ).toContain("Sam startup");
  expect(
    renderToStaticMarkup(
      createElement(StartupCard, { state, dismissed: true, chooseModel: false }),
    ),
  ).toBe("");
});
