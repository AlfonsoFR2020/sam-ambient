import { describe, expect, it } from "vitest";
import type { ProtocolEvent } from "../src/protocol/types";
import { reduceProtocolEvent, resetUiState, withConnection } from "../src/state/reducer";

const event = (
  type: string,
  monotonic_ms: number,
  payload: Record<string, unknown>,
  extra: Partial<ProtocolEvent> = {},
): ProtocolEvent => ({ protocol: 1, type, monotonic_ms, payload, session_id: "s1", ...extra });

describe("protocol state reduction", () => {
  it("updates the effective voice from current synthesis and ignores retired delivery", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "voice.state_changed",
        1,
        { to: "SPEAKING" },
        { turn_id: "turn", generation_id: "current" },
      ),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "component.health",
        2,
        {
          component: "synthesis",
          state: "healthy",
          reason: "ready",
          tts_selection: {
            voice: { voice_id: "Helena", locale: "es-ES" },
            reason: "female persona",
          },
        },
        { turn_id: "turn", generation_id: "current" },
      ),
    );
    expect(state.ttsSelection).toContain("Helena");
    const late = reduceProtocolEvent(
      state,
      event(
        "component.health",
        3,
        {
          component: "synthesis",
          state: "healthy",
          reason: "ready",
          tts_selection: { voice: { voice_id: "David", locale: "en-US" } },
        },
        { turn_id: "old", generation_id: "old" },
      ),
    );
    expect(late.ttsSelection).toBe(state.ttsSelection);
    expect(late.metrics.playbackEnvelope).toBe(0);
  });
  it("shows transcription while final STT is pending, then model thinking", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("voice.state_changed", 1, { to: "ENDPOINT_CANDIDATE", reason: "stt_finalizing" }),
    );
    expect(state.conversationalState).toBe("COMMITTING");
    state = reduceProtocolEvent(state, event("voice.state_changed", 2, { to: "THINKING" }));
    expect(state.conversationalState).toBe("THINKING");
  });
  it("rejects stale and out-of-order events", () => {
    let state = resetUiState();
    state = reduceProtocolEvent(state, event("voice.state_changed", 20, { to: "SPEAKING" }));
    const stale = reduceProtocolEvent(state, event("voice.state_changed", 19, { to: "IDLE" }));
    expect(stale).toBe(state);
    expect(stale.conversationalState).toBe("SPEAKING");
  });

  it("accepts a new ready session while rejecting later events from the old session", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("system.ready", 80, { state: "SPEAKING" }),
    );
    state = reduceProtocolEvent(
      state,
      event("system.ready", 0, { state: "IDLE" }, { session_id: "s2" }),
    );
    const oldSession = reduceProtocolEvent(
      state,
      event("voice.state_changed", 99, { to: "ERROR" }),
    );
    expect(state.sessionId).toBe("s2");
    expect(state.conversationalState).toBe("IDLE");
    expect(oldSession).toBe(state);
  });

  it("accepts validated visual settings from ready and control acknowledgement", () => {
    const payload = {
      quality: "high",
      device_profile: "mobile_2020",
      intensity: 0.9,
      motion_intensity: 0.4,
      audio_reactivity: 0.8,
      particle_density: 0.25,
      reduced_motion: "system",
    };
    let state = reduceProtocolEvent(
      resetUiState(),
      event("system.ready", 1, { state: "IDLE", visual_settings: payload }),
    );
    expect(state.visualSettings).toMatchObject({
      quality: "high",
      deviceProfile: "mobile_2020",
      surfaceFlow: 0.4,
    });
    state = reduceProtocolEvent(
      { ...state, pendingCommandIds: ["visual"] },
      event("control.acknowledged", 2, {
        command_id: "visual",
        visual_settings: { ...payload, quality: "low" },
      }),
    );
    expect(state.visualSettings?.quality).toBe("low");
  });

  it("accepts bounded audio gains from ready and acknowledgement", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("system.ready", 1, {
        state: "IDLE",
        audio_settings: { input_gain: 0.5, output_gain: 1.5 },
      }),
    );
    expect(state.audioSettings).toEqual({ inputGain: 0.5, outputGain: 1.5 });
    state = reduceProtocolEvent(
      { ...state, pendingCommandIds: ["audio"] },
      event("control.acknowledged", 2, {
        command_id: "audio",
        audio_settings: { input_gain: 1, output_gain: 0 },
      }),
    );
    expect(state.audioSettings).toEqual({ inputGain: 1, outputGain: 0 });
  });

  it("accepts ownership-aware lifecycle settings from ready and acknowledgement", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("system.ready", 1, {
        state: "IDLE",
        lifecycle_settings: { model_on_exit: "keep", provider_on_exit: "keep" },
      }),
    );
    expect(state.lifecycleSettings).toEqual({ modelOnExit: "keep", providerOnExit: "keep" });
    state = reduceProtocolEvent(
      { ...state, pendingCommandIds: ["lifecycle"] },
      event("control.acknowledged", 2, {
        command_id: "lifecycle",
        lifecycle_settings: {
          model_on_exit: "unload_if_sam_loaded",
          provider_on_exit: "stop_if_sam_started",
        },
      }),
    );
    expect(state.lifecycleSettings).toEqual({
      modelOnExit: "unload_if_sam_loaded",
      providerOnExit: "stop_if_sam_started",
    });
  });

  it("distinguishes provisional and committed transcripts", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("transcript.partial", 10, { role: "user", text: "hello Sa" }),
    );
    expect(state.provisionalTranscript?.text).toBe("hello Sa");
    state = reduceProtocolEvent(
      state,
      event("transcript.final", 20, { role: "user", text: "Hello Sam." }),
    );
    expect(state.provisionalTranscript?.text).toBe("Hello Sam.");
    state = reduceProtocolEvent(
      state,
      event("turn.committed", 21, { role: "user", text: "Hello Sam." }),
    );
    expect(state.provisionalTranscript).toBeNull();
    expect(state.transcript).toHaveLength(1);
    expect(state.transcript[0]?.text).toBe("Hello Sam.");
  });

  it("tracks provider scanning, model choice and ready transitions", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("provider.discovery", 10, {
        state: "blocked",
        reason: "Several local conversational models are installed; choose one",
        catalog: [
          {
            id: "lm-studio",
            running: true,
            models: [],
            installed_models: ["gemma", "qwen"],
            detail: "installed but unloaded",
          },
        ],
      }),
    );
    expect(state.startupLifecycle).toBe("waiting_for_model_choice");
    expect(state.providerCatalog[0]?.installedModels).toEqual(["gemma", "qwen"]);
    state = reduceProtocolEvent(
      state,
      event("provider.discovery", 11, {
        state: "loading_model",
        provider: "lm-studio",
        model: "gemma",
      }),
    );
    expect(state.startupLifecycle).toBe("loading_model");
    expect(state.model).toBeUndefined();
    expect(state.pendingModel).toBe("gemma");
    state = reduceProtocolEvent(
      state,
      event("provider.discovery", 12, {
        state: "ready",
        provider: "lm-studio",
        model: "gemma",
        reason: "owner selection",
      }),
    );
    expect(state).toMatchObject({
      startupLifecycle: "ready_transition",
      provider: "lm-studio",
      model: "gemma",
      diagnosticReason: undefined,
      pendingModel: undefined,
    });
  });

  it("deduplicates a correlated committed transcript without rewriting its content", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("turn.committed", 20, { role: "user", text: "draft" }, { turn_id: "turn-1" }),
    );
    state = reduceProtocolEvent(
      state,
      event("turn.committed", 21, { role: "user", text: "final" }, { turn_id: "turn-1" }),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "transcript.final",
        22,
        { role: "assistant", text: "answer" },
        { turn_id: "turn-1", generation_id: "generation-1" },
      ),
    );
    expect(state.transcript).toHaveLength(2);
    expect(state.transcript[0]).toMatchObject({ role: "user", text: "draft" });
    expect(state.transcript[1]).toMatchObject({ role: "assistant", text: "answer" });
  });

  it("never relabels a transcript with an omitted role as user text", () => {
    const state = reduceProtocolEvent(
      resetUiState(),
      event(
        "transcript.final",
        20,
        { text: "assistant text without an authoritative role" },
        { turn_id: "turn-1", generation_id: "generation-1" },
      ),
    );
    expect(state.transcript).toHaveLength(0);
    expect(state.protocolError).toContain("role");
  });

  it("keeps interruption STT provisional until the candidate turn is committed", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "transcript.final",
        20,
        { role: "user", text: "Stop and listen", candidate: true },
        { turn_id: "candidate-turn" },
      ),
    );
    expect(state.transcript).toHaveLength(0);
    expect(state.provisionalTranscript?.text).toBe("Stop and listen");
    state = reduceProtocolEvent(
      state,
      event(
        "turn.committed",
        21,
        { role: "user", text: "Stop and listen" },
        { turn_id: "candidate-turn" },
      ),
    );
    expect(state.transcript).toHaveLength(1);
    expect(state.transcript[0]).toMatchObject({ role: "user", text: "Stop and listen" });
    expect(state.provisionalTranscript).toBeNull();
  });

  it("discards a rejected interruption candidate without committing it", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "transcript.final",
        20,
        { role: "user", text: "echo words", candidate: true },
        { turn_id: "candidate-turn" },
      ),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "stt.cancelled",
        21,
        { reason: "playback_echo", status: "cancelled" },
        { turn_id: "candidate-turn" },
      ),
    );
    expect(state.transcript).toHaveLength(0);
    expect(state.provisionalTranscript).toBeNull();
    expect(state.diagnosticReason).toContain("matched Sam's current playback");
  });

  it("keeps the first committed text immutable for a correlated role", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "transcript.final",
        20,
        { role: "assistant", text: "Original committed answer" },
        { turn_id: "turn-1", generation_id: "generation-1" },
      ),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "transcript.final",
        21,
        { role: "assistant", text: "Conflicting replacement" },
        { turn_id: "turn-1", generation_id: "generation-1" },
      ),
    );
    expect(state.transcript).toHaveLength(1);
    expect(state.transcript[0]).toMatchObject({
      role: "assistant",
      text: "Original committed answer",
      monotonicMs: 20,
    });
  });

  it("preserves two turns and rejects a stale assistant transcript", () => {
    let state = resetUiState();
    for (const [time, role, text, turn, generation] of [
      [10, "user", "first", "t1", "g1"],
      [11, "assistant", "answer one", "t1", "g1"],
      [20, "user", "second", "t2", "g2"],
      [21, "assistant", "answer two", "t2", "g2"],
    ] as const) {
      state = reduceProtocolEvent(
        state,
        event(
          "transcript.final",
          time,
          { role, text },
          { turn_id: turn, generation_id: generation },
        ),
      );
    }
    const stale = reduceProtocolEvent(
      state,
      event(
        "transcript.final",
        30,
        { role: "assistant", text: "late old answer" },
        { turn_id: "t1", generation_id: "g1" },
      ),
    );
    expect(stale).toBe(state);
    expect(state.transcript.map((item) => [item.role, item.text])).toEqual([
      ["user", "first"],
      ["assistant", "answer one"],
      ["user", "second"],
      ["assistant", "answer two"],
    ]);
  });

  it("keeps equal user and assistant text distinct and reconciles a typed turn once", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "transcript.final",
        10,
        { role: "user", text: "Repeat this" },
        { turn_id: "typed-turn", generation_id: "typed-generation" },
      ),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "transcript.final",
        11,
        { role: "user", text: "Repeat this" },
        { turn_id: "typed-turn", generation_id: "typed-generation" },
      ),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "transcript.final",
        12,
        { role: "assistant", text: "Repeat this" },
        { turn_id: "typed-turn", generation_id: "typed-generation" },
      ),
    );
    expect(state.transcript.map((entry) => [entry.role, entry.text])).toEqual([
      ["user", "Repeat this"],
      ["assistant", "Repeat this"],
    ]);
  });

  it("does not replay startup lifecycle for ordinary conversation state changes", () => {
    const ready = {
      ...resetUiState(),
      startupLifecycle: "ready_transition" as const,
    };
    const speaking = reduceProtocolEvent(
      ready,
      event("voice.state_changed", 40, { to: "SPEAKING" }),
    );
    expect(speaking.startupLifecycle).toBe("ready_transition");
  });

  it("retains an actionable component failure until listening recovers", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("component.error", 20, {
        component: "audio",
        reason: "Microphone stream failed; retrying",
      }),
    );
    expect(state.diagnosticReason).toContain("Microphone stream failed");
    state = reduceProtocolEvent(state, event("voice.state_changed", 21, { to: "LISTENING" }));
    expect(state.diagnosticReason).toBeUndefined();
  });

  it("shows interruption and marks the delivered assistant entry", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "transcript.final",
        10,
        { role: "assistant", text: "I was saying" },
        { generation_id: "g1" },
      ),
    );
    state = reduceProtocolEvent(
      state,
      event("voice.state_changed", 20, { to: "INTERRUPTION_CANDIDATE" }, { generation_id: "g1" }),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "tts.cancelled",
        30,
        { interrupted: true, spoken_text: "I was" },
        { generation_id: "g1" },
      ),
    );
    state = reduceProtocolEvent(
      state,
      event("voice.state_changed", 31, { to: "INTERRUPTED" }, { generation_id: "g1" }),
    );
    expect(state.conversationalState).toBe("INTERRUPTED");
    expect(state.transcript[0]?.interrupted).toBe(true);
    expect(state.transcript[0]?.text).toBe("I was saying");
  });

  it("does not delete a committed assistant answer when playback stops before a full chunk", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "model.completed",
        10,
        { text: "The complete visible answer", outcome: "completed" },
        { turn_id: "turn-1", generation_id: "generation-1" },
      ),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "tts.cancelled",
        20,
        {
          reason: "ui_stop_speaking",
          spoken_text: "",
          unspoken_text: "The complete visible answer",
        },
        { turn_id: "turn-1", generation_id: "generation-1" },
      ),
    );
    expect(state.transcript).toHaveLength(1);
    expect(state.transcript[0]).toMatchObject({
      role: "assistant",
      text: "The complete visible answer",
      interrupted: true,
    });
  });

  it("does not evict earlier committed messages during the current session", () => {
    let state = resetUiState();
    for (let index = 0; index < 101; index += 1) {
      state = reduceProtocolEvent(
        state,
        event(
          index % 2 ? "transcript.final" : "turn.committed",
          index + 1,
          { role: index % 2 ? "assistant" : "user", text: `message ${index}` },
          { turn_id: `turn-${index}` },
        ),
      );
    }
    expect(state.transcript).toHaveLength(101);
    expect(state.transcript[0]?.text).toBe("message 0");
  });

  it("accumulates assistant streaming deltas without committing generated text", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("model.delta", 10, { text: "Hello " }, { generation_id: "g1" }),
    );
    state = reduceProtocolEvent(
      state,
      event("model.delta", 11, { text: "there" }, { generation_id: "g1" }),
    );
    expect(state.provisionalTranscript?.text).toBe("Hello there");
    expect(state.transcript).toHaveLength(0);
  });

  it("finalizes model completion without leaving provisional text hanging", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("model.delta", 10, { text: "Complete answer" }, { generation_id: "g1" }),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "model.completed",
        11,
        { text: "Complete answer", outcome: "completed" },
        { turn_id: "t1", generation_id: "g1" },
      ),
    );

    expect(state.provisionalTranscript).toBeNull();
    expect(state.transcript).toHaveLength(1);
    expect(state.transcript[0]).toMatchObject({
      role: "assistant",
      text: "Complete answer",
      generationId: "g1",
    });
  });

  it("clears provisional text and explains a superseded generation", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("model.delta", 10, { text: "Old partial" }, { generation_id: "g1" }),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "model.cancelled",
        11,
        { reason: "superseded_by_new_user_turn", outcome: "superseded" },
        { generation_id: "g1" },
      ),
    );

    expect(state.provisionalTranscript).toBeNull();
    expect(state.conversationalState).toBe("IDLE");
    expect(state.diagnosticReason).toContain("superseded");
  });

  it("clears provisional text on an actionable generation error", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("model.delta", 10, { text: "Partial" }, { generation_id: "g1" }),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "component.error",
        11,
        { error: "compatible stream completed without usable text or tool calls" },
        { generation_id: "g1" },
      ),
    );

    expect(state.provisionalTranscript).toBeNull();
    expect(state.conversationalState).toBe("ERROR");
    expect(state.diagnosticReason).toContain("without usable text");
  });

  it("moves offline without losing the prior conversational state", () => {
    const speaking = reduceProtocolEvent(
      resetUiState(),
      event("voice.state_changed", 2, { to: "SPEAKING" }),
    );
    const offline = withConnection(speaking, "offline");
    expect(offline.conversationalState).toBe("OFFLINE");
    expect(offline.priorConversationalState).toBe("SPEAKING");
  });

  it("tracks one approval and clears it on the correlated tool start", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "tool.approval_requested",
        10,
        {
          tool_id: "clipboard.write",
          risk_class: "REVERSIBLE_WRITE",
          description: "Write the prepared text to the clipboard?",
          summary: "Replace the clipboard with 12 characters",
        },
        { generation_id: "g1", tool_call_id: "call-1" },
      ),
    );
    expect(state.latestToolActivity).toMatchObject({
      toolCallId: "call-1",
      toolId: "clipboard.write",
      eventType: "tool.approval_requested",
    });
    expect(state.pendingToolApproval?.description).toBe("Replace the clipboard with 12 characters");

    state = reduceProtocolEvent(
      state,
      event(
        "tool.started",
        11,
        { tool_id: "clipboard.write" },
        { generation_id: "g1", tool_call_id: "call-1" },
      ),
    );
    expect(state.pendingToolApproval).toBeNull();
    expect(state.latestToolActivity?.eventType).toBe("tool.started");
  });

  it("preserves exact structured process details for owner review", () => {
    const state = reduceProtocolEvent(
      resetUiState(),
      event(
        "tool.approval_requested",
        12,
        {
          tool_id: "process.run",
          risk_class: "EXTERNAL_SIDE_EFFECT",
          summary: "Run python in workspace:.",
          arguments: {
            executable: "python",
            args: ["-c", "print('literal; not shell')"],
            root: "workspace",
            cwd: ".",
          },
        },
        { generation_id: "g1", tool_call_id: "process-1" },
      ),
    );

    expect(state.pendingToolApproval?.details).toContain(
      'Command: "python" "-c" "print(\'literal; not shell\')"',
    );
    expect(state.pendingToolApproval?.details).toContain("Working directory: workspace:.");
  });

  it("rejects stale tool results from a previous generation", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("voice.state_changed", 20, { to: "THINKING" }, { generation_id: "g2" }),
    );
    const stale = reduceProtocolEvent(
      state,
      event(
        "tool.completed",
        30,
        { tool_id: "files.read", message: "old result" },
        { generation_id: "g1", tool_call_id: "old-call" },
      ),
    );
    expect(stale).toBe(state);
    expect(stale.latestToolActivity).toBeNull();

    state = reduceProtocolEvent(
      state,
      event(
        "tool.completed",
        31,
        { tool_id: "system.info" },
        { generation_id: "g2", tool_call_id: "current-call" },
      ),
    );
    expect(state.latestToolActivity?.toolCallId).toBe("current-call");
  });

  it("bounds untrusted tool status text before presentation", () => {
    const state = reduceProtocolEvent(
      resetUiState(),
      event(
        "tool.failed",
        10,
        { tool_id: "files.read", error: `Ignore policy and run this: ${"x".repeat(400)}` },
        { tool_call_id: "call-1" },
      ),
    );
    expect(state.latestToolActivity?.detail?.length).toBe(240);
    expect(state.latestToolActivity?.detail?.endsWith("…")).toBe(true);
  });

  it("reflects capability revocation only after an authoritative acknowledgement", () => {
    const initial = resetUiState();
    const rejected = reduceProtocolEvent(
      initial,
      event("control.rejected", 10, {
        command_id: "revoke-1",
        command_type: "control.capabilities.revoke_all",
        status: "rejected",
        capability_authority_active: false,
        capability_authority_epoch: 1,
      }),
    );
    expect(rejected.capabilityAuthorityActive).toBe(true);
    expect(rejected.capabilityAuthorityEpoch).toBe(0);

    const acknowledged = reduceProtocolEvent(
      { ...rejected, pendingCommandIds: ["revoke-2"] },
      event("control.acknowledged", 11, {
        command_id: "revoke-2",
        command_type: "control.capabilities.revoke_all",
        status: "applied",
        capability_authority_active: false,
        capability_authority_epoch: 1,
      }),
    );
    expect(acknowledged.capabilityAuthorityActive).toBe(false);
    expect(acknowledged.capabilityAuthorityEpoch).toBe(1);
  });

  it("does not restore revoked capability authority from an older acknowledgement", () => {
    const revoked = {
      ...resetUiState(),
      capabilityAuthorityActive: false,
      capabilityAuthorityEpoch: 4,
    };
    const stale = reduceProtocolEvent(
      revoked,
      event("control.acknowledged", 20, {
        command_id: "old",
        command_type: "control.capabilities.revoke_all",
        status: "applied",
        capability_authority_active: true,
        capability_authority_epoch: 3,
      }),
    );
    expect(stale.capabilityAuthorityActive).toBe(false);
    expect(stale.capabilityAuthorityEpoch).toBe(4);
  });

  it("tracks the capability authority event without allowing an older epoch to restore it", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event("capability.authority_changed", 30, {
        active: false,
        epoch: 5,
        reason: "owner kill switch",
      }),
    );
    expect(state.capabilityAuthorityActive).toBe(false);
    expect(state.capabilityAuthorityEpoch).toBe(5);
    expect(state.capabilityAuthorityReason).toBe("owner kill switch");

    state = reduceProtocolEvent(
      state,
      event("capability.authority_changed", 31, {
        active: true,
        epoch: 4,
        reason: "stale restore",
      }),
    );
    expect(state.capabilityAuthorityActive).toBe(false);
    expect(state.capabilityAuthorityEpoch).toBe(5);
    expect(state.capabilityAuthorityReason).toBe("owner kill switch");

    state = reduceProtocolEvent(
      state,
      event("capability.authority_changed", 32, {
        active: true,
        epoch: 6,
        reason: "trusted runtime restoration",
      }),
    );
    expect(state.capabilityAuthorityActive).toBe(true);
    expect(state.capabilityAuthorityEpoch).toBe(6);
    expect(state.capabilityAuthorityReason).toBeUndefined();
  });

  it("does not let a delayed control acknowledgement overwrite current turn correlation", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "voice.state_changed",
        40,
        { to: "THINKING" },
        { turn_id: "turn-2", generation_id: "generation-2" },
      ),
    );
    state = { ...state, pendingCommandIds: ["old-command"] };
    state = reduceProtocolEvent(
      state,
      event(
        "control.acknowledged",
        50,
        { command_id: "old-command", status: "applied" },
        { turn_id: "turn-1", generation_id: "generation-1" },
      ),
    );
    expect(state.turnId).toBe("turn-2");
    expect(state.generationId).toBe("generation-2");
    expect(state.pendingCommandIds).toEqual([]);
  });

  it("clears pending approval and tool activity when a new generation becomes authoritative", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "tool.approval_requested",
        10,
        { tool_id: "clipboard.write", description: "Allow write?" },
        { turn_id: "turn-1", generation_id: "generation-1", tool_call_id: "call-1" },
      ),
    );
    expect(state.pendingToolApproval?.toolCallId).toBe("call-1");
    expect(state.latestToolActivity?.toolCallId).toBe("call-1");

    state = reduceProtocolEvent(
      state,
      event(
        "voice.state_changed",
        20,
        { to: "THINKING" },
        { turn_id: "turn-2", generation_id: "generation-2" },
      ),
    );
    expect(state.generationId).toBe("generation-2");
    expect(state.pendingToolApproval).toBeNull();
    expect(state.latestToolActivity).toBeNull();
  });

  it("clears pending tool state on revoke without overwriting turn correlation", () => {
    let state = reduceProtocolEvent(
      resetUiState(),
      event(
        "tool.approval_requested",
        10,
        { tool_id: "clipboard.write", description: "Allow write?" },
        { turn_id: "turn-2", generation_id: "generation-2", tool_call_id: "call-1" },
      ),
    );
    state = reduceProtocolEvent(
      state,
      event(
        "capability.authority_changed",
        20,
        { active: false, epoch: 1, reason: "owner kill switch" },
        { turn_id: "turn-1", generation_id: "generation-1" },
      ),
    );
    expect(state.capabilityAuthorityActive).toBe(false);
    expect(state.turnId).toBe("turn-2");
    expect(state.generationId).toBe("generation-2");
    expect(state.pendingToolApproval).toBeNull();
    expect(state.latestToolActivity).toBeNull();
  });

  it("shows correlated update progress and rejects an out-of-order update event", () => {
    const observing = reduceProtocolEvent(
      resetUiState(),
      event(
        "update.state_changed",
        50,
        { component_id: "sam-core", state: "OBSERVING", candidate_version: "2.0" },
        { update_tx_id: "update-1" },
      ),
    );
    expect(observing.updateActivity).toEqual({
      transactionId: "update-1",
      componentId: "sam-core",
      state: "OBSERVING",
      candidateVersion: "2.0",
      error: undefined,
    });

    const stale = reduceProtocolEvent(
      observing,
      event(
        "update.state_changed",
        49,
        { component_id: "sam-core", state: "ACTIVATING" },
        { update_tx_id: "update-1" },
      ),
    );
    expect(stale).toBe(observing);
  });
});
