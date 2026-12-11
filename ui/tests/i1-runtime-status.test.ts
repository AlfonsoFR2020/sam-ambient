import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { RuntimeStatus } from "../src/RuntimeStatus";
import { resetUiState } from "../src/state/reducer";

it("shows current loading in the summary while retaining prior diagnostic detail", () => {
  const html = renderToStaticMarkup(
    createElement(RuntimeStatus, {
      state: {
        ...resetUiState(),
        connection: "connected",
        sessionId: "session",
        startupLifecycle: "loading_model",
        pendingModel: "test-model",
        selectionReason: "inventory temporarily unavailable",
        providerDiscovery: { status: "scanning" },
      },
    }),
  );
  expect(html).toContain("<summary>Loading test-model</summary>");
  expect(html).toContain("inventory temporarily unavailable");
});

it("does not present a stale loading operation as current after disconnect", () => {
  const html = renderToStaticMarkup(
    createElement(RuntimeStatus, {
      state: {
        ...resetUiState(),
        connection: "offline",
        sessionId: "session",
        startupLifecycle: "loading_model",
        pendingModel: "test-model",
        providerDiscovery: { status: "stale" },
      },
    }),
  );
  expect(html).not.toContain("<summary>Loading test-model</summary>");
});

it("reports synthesis and playback failures independently and names the last selected voice", () => {
  const html = renderToStaticMarkup(
    createElement(RuntimeStatus, {
      state: {
        ...resetUiState(),
        connection: "connected",
        sessionId: "session",
        ttsSelection: "Fixture voice",
        synthesisHealth: { status: "degraded", reason: "Voice unavailable", retrying: false },
        playbackHealth: { status: "degraded", reason: "Device unavailable", retrying: false },
      },
    }),
  );
  expect(html).toContain("<dt>Speech synthesis</dt><dd>Voice unavailable</dd>");
  expect(html).toContain("<dt>Audio playback</dt><dd>Device unavailable</dd>");
  expect(html).toContain("<dt>Last selected voice</dt><dd>Fixture voice</dd>");
});
