import { describe, expect, it } from "vitest";
import { resetUiState } from "../src/state/reducer";
import { startupCardVisible, statusPresentation } from "../src/status";

describe("plain-language runtime status", () => {
  it("keeps a returning window quiet during reconnect but reopens actionable setup", () => {
    const connecting = { ...resetUiState(), connection: "connecting" as const };
    expect(startupCardVisible(connecting, false, false, false)).toBe(true);
    expect(startupCardVisible(connecting, true, false, false)).toBe(false);
    const ready = {
      ...connecting,
      connection: "connected" as const,
      sessionId: "session",
      provider: "ollama",
      model: "local-chat",
      startupLifecycle: "ready_transition" as const,
      providerDiscovery: { status: "available" as const },
    };
    expect(startupCardVisible(ready, true, false, false)).toBe(false);
    expect(startupCardVisible(ready, true, true, true)).toBe(true);
    const blocked = {
      ...ready,
      model: undefined,
      startupLifecycle: "blocked" as const,
      providerDiscovery: { status: "failed" as const },
    };
    expect(startupCardVisible(blocked, true, false, false)).toBe(true);
    expect(startupCardVisible(blocked, true, true, false)).toBe(false);
    expect(statusPresentation(blocked).notice).toMatch(/needed for replies/i);
  });

  it("describes truthful startup and reconnect states", () => {
    expect(statusPresentation({ ...resetUiState(), connection: "connecting" })).toMatchObject({
      label: "Starting Sam",
      notice: "Connecting to Sam’s local service…",
    });
    expect(
      statusPresentation({ ...resetUiState(), connection: "offline", sessionId: "prior" }),
    ).toMatchObject({ label: "Reconnecting" });
  });

  it("explains precisely what remains usable when local services degrade", () => {
    const status = statusPresentation({
      ...resetUiState(),
      connection: "connected",
      sessionId: "session",
      selectionReason: "LM Studio startup timed out",
      sttStatus: "missing whisper model",
      ttsBackend: "disabled/unavailable",
    });
    expect(status.limitations).toEqual([
      "Local model setup took too long. Retry or rescan.",
      "Voice input is unavailable; text input remains available.",
      "Spoken output is unavailable; responses remain readable.",
    ]);
    expect(status.notice).toBe(status.limitations[0]);
  });

  it.each([
    ["No supported local provider is installed", undefined, "ready", "windows-system-speech"],
    ["LM Studio startup failed", undefined, "ready", "windows-system-speech"],
    ["No conversational model is installed", undefined, "ready", "windows-system-speech"],
    ["local service startup timed out", undefined, "ready", "windows-system-speech"],
    ["local provider ready", "chat", "STT unavailable", "windows-system-speech"],
    ["local provider ready", "chat", "ready", "TTS unavailable"],
  ])("keeps a useful, actionable state for %s", (reason, model, sttStatus, ttsBackend) => {
    const status = statusPresentation({
      ...resetUiState(),
      connection: "connected",
      sessionId: "session",
      selectionReason: reason,
      model,
      sttStatus,
      ttsBackend,
    });
    expect(status.notice).toBeTruthy();
    expect(status.limitations.join(" ")).toMatch(/local|text|readable/i);
  });

  it("does not show degradation when all local conversation paths are ready", () => {
    expect(
      statusPresentation({
        ...resetUiState(),
        connection: "connected",
        sessionId: "session",
        model: "chat",
        sttStatus: "ready at localhost",
        ttsBackend: "windows-system-speech",
      }).limitations,
    ).toHaveLength(0);
  });

  it("explains a failed provider check despite retaining the previous selection", () => {
    expect(
      statusPresentation({
        ...resetUiState(),
        connection: "connected",
        sessionId: "session",
        model: "previous",
        providerDiscovery: { status: "failed" },
      }).notice,
    ).toMatch(/previous selection is retained/);
  });

  it("keeps protocol wording out of the primary startup notice", () => {
    const status = statusPresentation({
      ...resetUiState(),
      connection: "offline",
      protocolError: "Sam core WebSocket connection failed",
    });
    expect(status.notice).toBe("Sam cannot reach its local service. It will keep retrying.");
    expect(status.notice).not.toMatch(/WebSocket|Protocol/);
  });

  it("reports actual model loading without claiming unknown speech components failed", () => {
    const status = statusPresentation({
      ...resetUiState(),
      connection: "connected",
      sessionId: "session",
      startupLifecycle: "loading_model",
      pendingModel: "local-chat",
    });
    expect(status.notice).toBe("Loading local-chat…");
    expect(status.label).toBe("Loading local-chat");
    expect(status.limitations).toHaveLength(1);
  });
});
