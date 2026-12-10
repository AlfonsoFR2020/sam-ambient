import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { StartupCard, showSeparateNotice } from "../src/App";
import { rescanOutcome } from "../src/provider-lifecycle";
import { SpeechStatusFields } from "../src/RuntimeStatus";
import { resetUiState, withConnection } from "../src/state/reducer";

it("R1-01 waits for fresh policy capability after a transport epoch ends", () => {
  const ready = {
    ...resetUiState(),
    connection: "connected" as const,
    interruptionPolicy: "explicit_only" as const,
  };
  const disconnected = withConnection(ready, "offline");
  const connecting = withConnection(disconnected, "connecting");
  expect(withConnection(connecting, "connected").interruptionPolicy).toBeUndefined();
});

it("R1-02 embeds a subordinate heading instead of another page heading", () => {
  const html = renderToStaticMarkup(
    createElement(StartupCard, { state: resetUiState(), embedded: true }),
  );
  expect(html).toContain("<h3>Sam</h3>");
  expect(html).not.toContain("<h1>");
});

it("R1-03 avoids telling the owner to retry a possibly applied command", () => {
  const html = renderToStaticMarkup(
    createElement(StartupCard, {
      state: resetUiState(),
      embedded: true,
      commandError: "transport failed",
    }),
  );
  expect(html).not.toContain("Try again.");
  expect(html).toContain("Check current status before repeating");
});

it.each([
  [true, false, false],
  [false, true, false],
  [false, false, true],
])("R1-04 suppresses duplicate notice when startup=%s inline=%s", (startup, inline, expected) =>
  expect(showSeparateNotice(startup, inline)).toBe(expected),
);

it("reports a scan outcome only for that explicit Rescan request", () => {
  expect(rescanOutcome({ status: "empty", requestId: "rescan" }, "rescan")).toContain(
    "No local models",
  );
  expect(rescanOutcome({ status: "scanning", requestId: "rescan" }, "rescan")).toBeUndefined();
  expect(rescanOutcome({ status: "failed", requestId: "unload" }, "rescan")).toBeUndefined();
  expect(rescanOutcome({ status: "empty" }, undefined)).toBeUndefined();
});

it("distinguishes a blocked beta speech path from an enabled capture preference", () => {
  const html = renderToStaticMarkup(
    createElement(SpeechStatusFields, {
      state: {
        ...resetUiState(),
        connection: "connected",
        sessionId: "disposable",
        microphoneEnabled: true,
        ttsOutputEnabled: false,
        ttsBackend: "disabled/unavailable",
        recognitionLanguage: "es",
        voiceInput: { mode: "ordinary", state: "unavailable", sequence: 0 },
      },
    }),
  );
  expect(html).toContain("Capture unavailable");
  expect(html).toContain("Spoken replies unavailable");
  expect(html).toContain("Spanish (configured)");
  expect(html).not.toContain("Capture preference enabled");
});
