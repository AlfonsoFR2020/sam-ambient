import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { StartupCard } from "../src/App";
import { committedDraftText } from "../src/state/draft";
import { reduceProtocolEvent, resetUiState } from "../src/state/reducer";

const initial = () => ({
  ...resetUiState(),
  connection: "connected" as const,
  sessionId: "session",
  startupLifecycle: "blocked" as const,
  providerDiscovery: { status: "empty" as const },
});
it("offers inline model setup even after startup was dismissed", () => {
  const html = renderToStaticMarkup(
    createElement(StartupCard, { state: initial(), dismissed: true, embedded: true }),
  );
  expect(html).toContain("Local model setup and recovery");
  expect(html).toContain("Open your local model service");
  expect(html).toContain("Retry / Rescan");
  expect(html).not.toContain("Continue in available mode");
});
it("keeps an empty provider distinct from no service and exposes the existing picker", () => {
  const provider = {
    id: "lm-studio",
    running: true,
    models: [],
    installedModels: [],
    detail: "ready",
  };
  const empty = renderToStaticMarkup(
    createElement(StartupCard, {
      state: { ...initial(), providerCatalog: [provider] },
      embedded: true,
    }),
  );
  expect(empty).toContain("No conversational models were reported");
  const choice = renderToStaticMarkup(
    createElement(StartupCard, {
      state: {
        ...initial(),
        desiredProvider: "lm-studio",
        desiredModel: "chat",
        providerCatalog: [{ ...provider, installedModels: ["chat"] }],
      },
      embedded: true,
    }),
  );
  expect(choice).toContain("Load selected model");
  expect(choice).toContain("Conversational model");
});
it("retains commitment command identity for draft ownership", () => {
  const state = reduceProtocolEvent(initial(), {
    protocol: 1,
    type: "transcript.final",
    session_id: "session",
    turn_id: "turn",
    generation_id: "generation",
    monotonic_ms: 1,
    payload: { role: "user", text: "Keep draft", command_id: "typed" },
  });
  expect(state.transcript[0]).toMatchObject({ text: "Keep draft", commandId: "typed" });
});

it("clears only the unchanged draft after its exact session/command commits", () => {
  const submitted = { commandId: "typed", sessionId: "session", raw: "  Keep draft  " };
  const base = initial();
  expect(committedDraftText(base, submitted, submitted.raw)).toBeUndefined();
  const committed = reduceProtocolEvent(base, {
    protocol: 1,
    type: "transcript.final",
    session_id: "session",
    monotonic_ms: 1,
    turn_id: "turn",
    generation_id: "generation",
    payload: { role: "user", text: "Keep draft", command_id: "typed" },
  });
  expect(committedDraftText(committed, submitted, submitted.raw)).toBe("");
  expect(committedDraftText(committed, submitted, "New edited draft")).toBe("New edited draft");
  expect(
    committedDraftText(committed, { ...submitted, commandId: "other" }, submitted.raw),
  ).toBeUndefined();
  expect(
    committedDraftText({ ...committed, sessionId: "new-session" }, submitted, submitted.raw),
  ).toBeUndefined();
});

it("retains drafts through rejection, ACK and disconnection without resubmitting", () => {
  const submitted = { commandId: "typed", sessionId: "session", raw: "Recover this" };
  for (const type of ["control.ack", "control.rejected"]) {
    const state = reduceProtocolEvent(
      { ...initial(), pendingCommandIds: ["typed"] },
      {
        protocol: 1,
        type,
        session_id: "session",
        monotonic_ms: 1,
        payload: { command_id: "typed", reason: "model unavailable" },
      },
    );
    expect(committedDraftText(state, submitted, submitted.raw)).toBeUndefined();
  }
  expect(
    committedDraftText({ ...initial(), connection: "offline" }, submitted, submitted.raw),
  ).toBeUndefined();
});

it.each(["connecting", "offline"] as const)("disables recovery commands while %s", (connection) => {
  const html = renderToStaticMarkup(
    createElement(StartupCard, {
      state: { ...initial(), connection },
      embedded: true,
    }),
  );
  expect(html).toContain("Reconnect to Sam before checking local models");
  expect(html).toMatch(/<button[^>]*disabled=""[^>]*[\s\S]*?Retry \/ Rescan/);
});

it.each(["THINKING", "SPEAKING"] as const)(
  "does not rescan under active %s ownership",
  (conversationalState) => {
    const html = renderToStaticMarkup(
      createElement(StartupCard, {
        state: { ...initial(), conversationalState },
        embedded: true,
      }),
    );
    expect(html).toMatch(/<button[^>]*disabled=""/);
  },
);

it("labels loading as pending rather than inventing readiness", () => {
  const html = renderToStaticMarkup(
    createElement(StartupCard, {
      state: {
        ...initial(),
        startupLifecycle: "loading_model",
        pendingModel: "exact-chat",
        providerDiscovery: { status: "scanning" },
      },
      embedded: true,
    }),
  );
  expect(html).toContain("Loading exact-chat");
  expect(html).not.toContain("Load selected model");
  expect(html).toContain("Waiting for confirmed readiness");
});
