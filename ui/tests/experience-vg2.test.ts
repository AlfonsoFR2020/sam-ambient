import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { shortcutIntent } from "../src/App";
import type { UiState } from "../src/protocol/types";
import { RuntimeStatus } from "../src/RuntimeStatus";
import { reduceProtocolEvent, resetUiState } from "../src/state/reducer";
import { statusPresentation } from "../src/status";

const connected = (): UiState => ({
  ...resetUiState(),
  connection: "connected",
  sessionId: "owner-session",
  providerDiscovery: { status: "available" },
});
const summary = (state: UiState) =>
  renderToStaticMarkup(createElement(RuntimeStatus, { state })).match(
    /<summary>(.*?)<\/summary>/,
  )?.[1];

describe("V-G2 cross-surface status", () => {
  it("projects admitted failure and subsequent readiness without selecting a route in the UI", () => {
    const failed = reduceProtocolEvent(connected(), {
      protocol: 1,
      type: "provider.discovery",
      session_id: "owner-session",
      monotonic_ms: 1,
      payload: { state: "failed", reason: "inventory could not be read", catalog: [] },
    });
    expect(summary(failed)).toBe("Provider temporarily unavailable");
    expect(failed.model).toBeUndefined();
    const ready = reduceProtocolEvent(failed, {
      protocol: 1,
      type: "provider.discovery",
      session_id: "owner-session",
      monotonic_ms: 2,
      payload: { state: "ready", provider: "lm-studio", model: "chosen", catalog: [] },
    });
    expect(ready.model).toBe("chosen");
    expect(summary(ready)).toBe("lm-studio · chosen");
  });
  it.each<Partial<UiState>>([
    { providerDiscovery: { status: "scanning" }, selectionReason: "waiting for model inventory" },
    {
      startupLifecycle: "loading_model",
      pendingModel: "chosen",
      selectionReason: "waiting for model inventory",
    },
    {
      startupLifecycle: "loading_model",
      pendingModel: "chosen",
      model: "old",
      provider: "lm-studio",
    },
    {
      startupLifecycle: "unloading_model",
      pendingModel: "old",
      model: "old",
      provider: "lm-studio",
    },
    { providerDiscovery: { status: "failed" }, selectionReason: "inventory could not be read" },
  ])("shows admitted activity instead of stale selection (%j)", (patch) => {
    const state = { ...connected(), ...patch };
    expect(summary(state)).toBe(statusPresentation(state).label);
    expect(summary(state)).not.toMatch(/Ready/);
  });

  it("retains exact ready route and marks disconnected facts as last known", () => {
    const ready = {
      ...connected(),
      startupLifecycle: "dismissed" as const,
      provider: "lm-studio",
      model: "chosen",
    };
    expect(summary(ready)).toBe("lm-studio · chosen");
    expect(summary({ ...ready, connection: "offline" })).toContain("(last known)");
  });
});

describe("V-G2 editing ownership", () => {
  const escapeKey = { key: "Escape", ctrlKey: false, shiftKey: false, metaKey: false };
  it.each([
    { isComposing: true },
    { defaultPrevented: true },
    { isComposing: true, defaultPrevented: true },
  ])("does not close Memory/Console for editor-owned Escape (%j)", (ownership) => {
    expect(shortcutIntent({ ...escapeKey, ...ownership }, true)).toBeNull();
  });
  it("keeps unhandled Escape available in fields and outside them", () => {
    expect(shortcutIntent(escapeKey, true)).toBe("close_surface");
    expect(shortcutIntent(escapeKey, false)).toBe("close_surface");
  });
  it("preserves the independent emergency-stop shortcut", () => {
    expect(shortcutIntent({ ...escapeKey, key: "x", ctrlKey: true, shiftKey: true }, true)).toBe(
      "emergency_stop",
    );
  });
});
