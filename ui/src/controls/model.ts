import {
  type CommandRuntime,
  createControlCommand,
  EMERGENCY_STOP_TARGETS,
} from "../protocol/commands";
import type { ControlCommand, UiState } from "../protocol/types";
import { resolveRenderBudget } from "../visual-engine/quality";
import type { VisualEngineSettings } from "../visual-engine/types";

export function audioControlUnavailable(state: UiState): string | undefined {
  if (state.connection !== "connected")
    return "Reconnect and wait for current audio settings before changing gain.";
  if (!state.audioSettings) return "Waiting for the current audio-settings snapshot.";
  if (state.pendingCommandIds.length)
    return "A control request is awaiting confirmation. Gain changes are unavailable until it resolves.";
  return undefined;
}

export const isGainCommitKey = (key: string): boolean =>
  ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown"].includes(
    key,
  );

export function configuredVisualBudget(settings: VisualEngineSettings): string {
  const budget = resolveRenderBudget(settings);
  return `Requested quality: ${settings.quality}. Configured starting budget: ${budget.quality}, at most ${budget.particles} particles. Auto may adapt and Canvas has no particles.`;
}

export interface VisualPreferences {
  transcriptVisible: boolean;
  reducedMotion: boolean;
  brightness: number;
}

export const DEFAULT_VISUAL_PREFERENCES: VisualPreferences = {
  transcriptVisible: false,
  reducedMotion: false,
  brightness: 82,
};

export function shouldOfferSpeechInputRetry(state: UiState): boolean {
  return (
    (state.voiceInputHealth?.status === "degraded" && !state.voiceInputHealth.retrying) ||
    (state.sttHealth?.status === "degraded" && !state.sttHealth.retrying)
  );
}

export type ControlAction =
  | { type: "microphone.set"; enabled: boolean }
  | { type: "voice_input_mode.set"; mode: "ordinary" | "push_to_talk" }
  | { type: "conversation.new" }
  | { type: "conversation.resume"; sessionId: string }
  | { type: "conversation.launch_policy.set"; policy: "resume" | "new" }
  | { type: "tts_output.set"; enabled: boolean }
  | { type: "stop_speaking" }
  | { type: "interruption_policy.set"; policy: "standard" | "explicit_only" }
  | { type: "emergency_stop" }
  | { type: "application.quit" }
  | { type: "application.restart" }
  | { type: "providers.rescan" }
  | { type: "model.select"; provider: string; model: string; remember: boolean }
  | { type: "model.unload"; provider: string; model: string }
  | { type: "user_message.submit"; text: string; workspaceResultIds?: readonly string[] }
  | { type: "tool.approve"; toolCallId: string }
  | { type: "tool.deny"; toolCallId: string }
  | { type: "capabilities.revoke_all" }
  | { type: "transcript.set"; visible: boolean }
  | { type: "reduced_motion.set"; enabled: boolean }
  | { type: "brightness.set"; value: number }
  | { type: "visual_settings.set"; settings: VisualEngineSettings }
  | { type: "audio_settings.set"; inputGain: number; outputGain: number }
  | { type: "recognition_language.set"; language: "auto" | "en" | "es" }
  | {
      type: "lifecycle_settings.set";
      modelOnExit: "keep" | "unload_if_sam_loaded";
      providerOnExit: "keep" | "stop_if_sam_started";
    };

export function commandForAction(
  action: ControlAction,
  state: UiState,
  runtime?: CommandRuntime,
): ControlCommand | null {
  if (
    action.type === "conversation.new" ||
    action.type === "conversation.resume" ||
    action.type === "conversation.launch_policy.set"
  ) {
    if (!state.conversation?.persistent) return null;
    const revision = { expected_revision: state.conversation.revision };
    return action.type === "conversation.launch_policy.set"
      ? createControlCommand(
          "control.conversation.launch_policy.set",
          { ...revision, policy: action.policy },
          state,
          runtime,
        )
      : createControlCommand(
          "control.conversation.select",
          action.type === "conversation.new"
            ? { ...revision, action: "new" }
            : { ...revision, action: "resume", target_session_id: action.sessionId },
          state,
          runtime,
        );
  }
  if (action.type === "voice_input_mode.set") {
    return createControlCommand(
      "control.voice_input_mode.set",
      { mode: action.mode },
      state,
      runtime,
    );
  }
  if (action.type === "microphone.set") {
    return createControlCommand(
      "control.microphone.set",
      { enabled: action.enabled },
      state,
      runtime,
    );
  }
  if (action.type === "tts_output.set") {
    return createControlCommand(
      "control.tts_output.set",
      { enabled: action.enabled },
      state,
      runtime,
    );
  }
  if (action.type === "interruption_policy.set") {
    return createControlCommand(
      "control.interruption_policy.set",
      { policy: action.policy },
      state,
      runtime,
    );
  }
  if (action.type === "stop_speaking") {
    return createControlCommand("control.stop_speaking", {}, state, runtime);
  }
  if (action.type === "application.quit") {
    return createControlCommand("control.application.quit", {}, state, runtime);
  }
  if (action.type === "application.restart") {
    return createControlCommand("control.application.restart", {}, state, runtime);
  }
  if (action.type === "providers.rescan") {
    return createControlCommand("control.providers.rescan", {}, state, runtime);
  }
  if (action.type === "model.select") {
    return createControlCommand(
      "control.model.select",
      { provider: action.provider, model: action.model, remember: action.remember },
      state,
      runtime,
    );
  }
  if (action.type === "model.unload") {
    return createControlCommand(
      "control.model.unload",
      { provider: action.provider, model: action.model },
      state,
      runtime,
    );
  }
  if (action.type === "visual_settings.set") {
    const settings = action.settings;
    return createControlCommand(
      "control.visual_settings.set",
      {
        quality: settings.quality,
        device_profile: settings.deviceProfile,
        intensity: settings.intensity,
        motion_intensity: settings.motionIntensity,
        surface_flow: settings.surfaceFlow,
        audio_reactivity: settings.audioReactivity,
        particle_density: settings.particleDensity,
        reduced_motion: settings.reducedMotion,
      },
      state,
      runtime,
    );
  }
  if (action.type === "audio_settings.set") {
    return createControlCommand(
      "control.audio_settings.set",
      { input_gain: action.inputGain, output_gain: action.outputGain },
      state,
      runtime,
    );
  }
  if (action.type === "recognition_language.set") {
    return createControlCommand(
      "control.recognition_language.set",
      { language: action.language },
      state,
      runtime,
    );
  }
  if (action.type === "lifecycle_settings.set") {
    return createControlCommand(
      "control.lifecycle_settings.set",
      {
        model_on_exit: action.modelOnExit,
        provider_on_exit: action.providerOnExit,
      },
      state,
      runtime,
    );
  }
  if (action.type === "emergency_stop") {
    return createControlCommand(
      "control.emergency_stop",
      { targets: EMERGENCY_STOP_TARGETS },
      state,
      runtime,
    );
  }
  if (action.type === "user_message.submit") {
    return createControlCommand(
      "control.user_message.submit",
      {
        text: action.text,
        ...(action.workspaceResultIds?.length === 1
          ? { workspace_result_id: action.workspaceResultIds[0] }
          : action.workspaceResultIds?.length
            ? { workspace_result_ids: [...action.workspaceResultIds] }
            : {}),
      },
      state,
      runtime,
    );
  }
  if (action.type === "tool.approve" || action.type === "tool.deny") {
    return createControlCommand(
      action.type === "tool.approve" ? "control.tool.approve" : "control.tool.deny",
      {},
      state,
      runtime,
      action.toolCallId,
    );
  }
  if (action.type === "capabilities.revoke_all") {
    return createControlCommand("control.capabilities.revoke_all", {}, state, runtime);
  }
  return null;
}

export function applyLocalPreference(
  preferences: VisualPreferences,
  action: ControlAction,
): VisualPreferences {
  if (action.type === "transcript.set") {
    return { ...preferences, transcriptVisible: action.visible };
  }
  if (action.type === "reduced_motion.set") {
    return { ...preferences, reducedMotion: action.enabled };
  }
  if (action.type === "brightness.set") {
    return { ...preferences, brightness: Math.min(100, Math.max(25, action.value)) };
  }
  return preferences;
}
