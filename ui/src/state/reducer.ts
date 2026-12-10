import { parseWorkspaceProposal } from "../agency/state";
import { voiceInputProjection } from "../controls/push-to-talk";
import {
  type ConnectionState,
  INITIAL_UI_STATE,
  isConversationalState,
  type ProtocolEvent,
  type ProviderCatalogEntry,
  TOOL_EVENT_TYPES,
  type ToolActivity,
  type ToolApprovalRequest,
  type ToolEventType,
  type TranscriptEntry,
  type UiState,
  type UpdateActivity,
} from "../protocol/types";
import { acceptsConversationChange, conversationSnapshot } from "./conversations";
import { reduceHistoryReply } from "./history";

const clamp = (value: unknown): number =>
  typeof value === "number" && Number.isFinite(value) ? Math.min(1, Math.max(0, value)) : 0;

const transcriptRole = (value: unknown): TranscriptEntry["role"] | null =>
  value === "assistant" || value === "user" ? value : null;

const transcriptText = (event: ProtocolEvent): string | null => {
  const text = event.payload.text;
  return typeof text === "string" && text.trim() ? text.trim() : null;
};

const withCommittedTranscript = (
  state: UiState,
  event: ProtocolEvent,
  role: TranscriptEntry["role"],
  text: string,
  interrupted = false,
): UiState => {
  const entry: TranscriptEntry = {
    ...(role === "user" && typeof event.payload.command_id === "string"
      ? { commandId: event.payload.command_id }
      : {}),
    id: `${event.session_id ?? "session"}:${event.monotonic_ms}:${role}`,
    role,
    text,
    interrupted,
    monotonicMs: event.monotonic_ms,
    turnId: event.turn_id,
    generationId: event.generation_id,
  };
  const duplicateIndex = state.transcript.findIndex(
    (item) =>
      item.role === role &&
      ((entry.generationId && item.generationId === entry.generationId) ||
        (entry.turnId && item.turnId === entry.turnId)),
  );
  const transcript = [...state.transcript];
  if (duplicateIndex >= 0) {
    const committed = transcript[duplicateIndex];
    transcript[duplicateIndex] = committed.uncommitted
      ? entry
      : interrupted
        ? { ...committed, interrupted: true }
        : committed;
  } else transcript.push(entry);
  return {
    ...state,
    provisionalTranscript: null,
    transcript,
    ...(role === "user" && event.payload.command_id === state.pendingUserMessageId
      ? { pendingUserMessageId: undefined }
      : {}),
  };
};

// Delivery observations are live-only. They never amend persisted history.
const withDeliveryStatus = (
  transcript: UiState["transcript"],
  event: Pick<ProtocolEvent, "generation_id" | "turn_id">,
  status: NonNullable<TranscriptEntry["deliveryStatus"]>,
): UiState["transcript"] =>
  transcript.map((item) =>
    item.role === "assistant" &&
    (item.generationId && event.generation_id
      ? item.generationId === event.generation_id
      : event.turn_id !== undefined && item.turnId === event.turn_id)
      ? {
          ...item,
          deliveryStatus: item.uncommitted ? undefined : status,
          interrupted: status === "stopped" || item.interrupted,
        }
      : item,
  );

const LIFECYCLE_EVENTS = new Set([
  "turn.committed",
  "model.completed",
  "model.cancelled",
  "tts.started",
  "tts.completed",
  "tts.cancelled",
  "tts.failed",
  "stt.cancelled",
  "component.error",
  "control.acknowledged",
  "control.rejected",
]);

const RETIRED_ID_LIMIT = 32;

const retireId = (ids: readonly string[], id?: string): readonly string[] =>
  id && !ids.includes(id) ? [...ids, id].slice(-RETIRED_ID_LIMIT) : ids;

const isConversationEvent = (type: string): boolean =>
  type.startsWith("voice.") ||
  type.startsWith("transcript.") ||
  type.startsWith("stt.") ||
  type.startsWith("model.") ||
  type.startsWith("tts.") ||
  type.startsWith("tool.") ||
  type === "turn.committed" ||
  type === "component.error" ||
  type === "component.health";

const isCandidateEvent = (event: ProtocolEvent): boolean =>
  event.payload.candidate === true ||
  (event.type === "voice.state_changed" &&
    ["INTERRUPTION_CANDIDATE", "RECOVERING"].includes(String(event.payload.to)) &&
    !event.generation_id) ||
  (event.type === "stt.cancelled" && !event.generation_id);

const startsTurn = (event: ProtocolEvent): boolean =>
  (event.type === "voice.state_changed" &&
    ["LISTENING", "USER_SPEAKING", "COMMITTING", "THINKING"].includes(String(event.payload.to))) ||
  event.type === "turn.committed" ||
  (event.type === "transcript.final" &&
    (event.payload.role === "user" ||
      (event.payload.role === "assistant" && !event.generation_id)) &&
    event.payload.candidate !== true);

const isStaleConversationEvent = (state: UiState, event: ProtocolEvent): boolean => {
  if (!isConversationEvent(event.type)) return false;
  if (
    state.conversation &&
    event.generation_id &&
    (event.type.startsWith("model.") || event.type.startsWith("tts.")) &&
    event.generation_id !== state.generationId
  )
    return true;
  // Delivery telemetry cannot establish a generation. An old level remains
  // ineligible after its ID ages out of the bounded retired-ID cache.
  if (
    event.type.startsWith("tts.") &&
    event.generation_id &&
    event.generation_id !== state.generationId &&
    !(event.type === "tts.cancelled" && event.turn_id && event.turn_id === state.turnId)
  )
    return true;
  if (
    state.generationId &&
    (event.type.startsWith("model.") || event.type.startsWith("tts.")) &&
    !event.generation_id
  )
    return true;
  if (event.turn_id && state.retiredTurnIds.includes(event.turn_id)) return true;
  if (
    event.type.startsWith("tts.") &&
    event.generation_id &&
    state.retiredPlaybackGenerationIds?.includes(event.generation_id)
  )
    return true;
  if (
    event.generation_id &&
    state.retiredGenerationIds.includes(event.generation_id) &&
    !(event.type === "tts.cancelled" && event.turn_id === state.turnId)
  )
    return true;
  if (isCandidateEvent(event)) return false;
  if (event.turn_id && state.turnId && event.turn_id !== state.turnId) return !startsTurn(event);
  if (event.generation_id && state.generationId && event.generation_id !== state.generationId)
    return !startsTurn(event);
  return false;
};

const isToolEvent = (type: string): type is ToolEventType =>
  (TOOL_EVENT_TYPES as readonly string[]).includes(type);

const boundedText = (value: unknown, maximum = 240): string | undefined => {
  if (typeof value !== "string" || !value.trim()) return undefined;
  const normalized = value.trim();
  return normalized.length <= maximum ? normalized : `${normalized.slice(0, maximum - 1)}…`;
};

const stringList = (value: unknown): string[] =>
  Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string" && Boolean(item.trim()))
    : [];

const providerCatalog = (value: unknown): ProviderCatalogEntry[] =>
  Array.isArray(value)
    ? value.flatMap((item) => {
        if (!item || typeof item !== "object") return [];
        const row = item as Record<string, unknown>;
        const id = boundedText(row.id, 80);
        if (!id) return [];
        return [
          {
            id,
            running: row.running === true,
            models: stringList(row.models),
            installedModels: stringList(row.installed_models ?? row.available_models),
            detail: boundedText(row.detail, 500) ?? "unavailable",
            inventoryStatus: boundedText(row.inventory_status, 40),
            startedBySam: typeof row.started_by_sam === "boolean" ? row.started_by_sam : undefined,
            selectedModelLoadedBySam:
              typeof row.selected_model_loaded_by_sam === "boolean"
                ? row.selected_model_loaded_by_sam
                : undefined,
          },
        ];
      })
    : [];

const authorityEpoch = (value: unknown): number | null =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;

const visualSettings = (value: unknown): UiState["visualSettings"] => {
  if (!value || typeof value !== "object" || Array.isArray(value)) return undefined;
  const item = value as Record<string, unknown>;
  const quality = item.quality;
  const deviceProfile = item.device_profile;
  const reducedMotion = item.reduced_motion;
  const unit = (name: string) => {
    const result = item[name];
    return typeof result === "number" && Number.isFinite(result) && result >= 0 && result <= 1
      ? result
      : undefined;
  };
  const intensity = unit("intensity");
  const motionIntensity = unit("motion_intensity");
  const surfaceFlow = item.surface_flow === undefined ? motionIntensity : unit("surface_flow");
  const audioReactivity = unit("audio_reactivity");
  const particleDensity = unit("particle_density");
  if (
    !["auto", "low", "medium", "high"].includes(String(quality)) ||
    !["auto", "mobile_2020", "low_power", "desktop", "high_end"].includes(String(deviceProfile)) ||
    !["system", "on", "off"].includes(String(reducedMotion)) ||
    intensity === undefined ||
    motionIntensity === undefined ||
    surfaceFlow === undefined ||
    audioReactivity === undefined ||
    particleDensity === undefined
  )
    return undefined;
  return {
    quality: quality as NonNullable<UiState["visualSettings"]>["quality"],
    deviceProfile: deviceProfile as NonNullable<UiState["visualSettings"]>["deviceProfile"],
    intensity,
    motionIntensity,
    surfaceFlow,
    audioReactivity,
    particleDensity,
    reducedMotion: reducedMotion as NonNullable<UiState["visualSettings"]>["reducedMotion"],
  };
};

const audioSettings = (value: unknown): UiState["audioSettings"] => {
  if (!value || typeof value !== "object" || Array.isArray(value)) return undefined;
  const item = value as Record<string, unknown>;
  const inputGain = item.input_gain;
  const outputGain = item.output_gain;
  if (
    typeof inputGain !== "number" ||
    !Number.isFinite(inputGain) ||
    inputGain < 0 ||
    inputGain > 2 ||
    typeof outputGain !== "number" ||
    !Number.isFinite(outputGain) ||
    outputGain < 0 ||
    outputGain > 2
  )
    return undefined;
  return { inputGain, outputGain };
};

const lifecycleSettings = (value: unknown): UiState["lifecycleSettings"] => {
  if (!value || typeof value !== "object" || Array.isArray(value)) return undefined;
  const item = value as Record<string, unknown>;
  if (
    !["keep", "unload_if_sam_loaded"].includes(String(item.model_on_exit)) ||
    !["keep", "stop_if_sam_started"].includes(String(item.provider_on_exit))
  )
    return undefined;
  return {
    modelOnExit: item.model_on_exit as "keep" | "unload_if_sam_loaded",
    providerOnExit: item.provider_on_exit as "keep" | "stop_if_sam_started",
  };
};

function speechLanguage(value: unknown): UiState["speechLanguage"] {
  if (!value || typeof value !== "object" || !("requested" in value)) return undefined;
  const requested = boundedText(value.requested, 32);
  if (!requested) return undefined;
  return { requested, detected: "detected" in value ? boundedText(value.detected, 32) : undefined };
}

function speechSelection(value: unknown): string | undefined {
  if (!value || typeof value !== "object" || !("voice" in value)) return undefined;
  const voice = value.voice;
  if (!voice || typeof voice !== "object" || !("voice_id" in voice) || !("locale" in voice))
    return undefined;
  return (
    [
      boundedText(voice.voice_id, 120),
      boundedText(voice.locale, 32),
      "reason" in value ? boundedText(value.reason, 120) : undefined,
    ]
      .filter(Boolean)
      .join(" · ") || undefined
  );
}

const authoritativeCapabilityState = (
  active: boolean,
  epoch: number,
  incomingActive: unknown,
  incomingEpoch: number | null,
): { active: boolean; epoch: number } => {
  if (typeof incomingActive !== "boolean" || incomingEpoch === null || incomingEpoch < epoch) {
    return { active, epoch };
  }
  if (incomingEpoch === epoch) return { active: active && incomingActive, epoch };
  return { active: incomingActive, epoch: incomingEpoch };
};

const toolActivityFrom = (event: ProtocolEvent): ToolActivity => ({
  toolCallId: event.tool_call_id ?? "uncorrelated",
  toolId: boundedText(event.payload.tool_id, 80) ?? "unknown tool",
  eventType: event.type as ToolEventType,
  riskClass: boundedText(event.payload.risk_class, 40),
  detail: boundedText(event.payload.message) ?? boundedText(event.payload.error),
  monotonicMs: event.monotonic_ms,
});

const approvalDetails = (toolId: string, value: unknown): string | undefined => {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return undefined;
  const arguments_ = value as Record<string, unknown>;
  const root = typeof arguments_.root === "string" ? arguments_.root : "?";
  if (toolId === "process.run" && typeof arguments_.executable === "string") {
    const args = Array.isArray(arguments_.args)
      ? arguments_.args.filter((item): item is string => typeof item === "string")
      : [];
    const command = [arguments_.executable, ...args].map((item) => JSON.stringify(item)).join(" ");
    const cwd = typeof arguments_.cwd === "string" ? arguments_.cwd : ".";
    return boundedText(`Command: ${command}\nWorking directory: ${root}:${cwd}`, 30_000);
  }
  if (toolId === "files.write" && typeof arguments_.path === "string") {
    const mode = arguments_.overwrite === true ? "replace or create" : "create only";
    return boundedText(`Target: ${root}:${arguments_.path}\nMode: ${mode}`, 5_000);
  }
  if (toolId === "app.open" && typeof arguments_.path === "string") {
    return boundedText(`Target: ${root}:${arguments_.path}`, 5_000);
  }
  return undefined;
};

const approvalFrom = (event: ProtocolEvent): ToolApprovalRequest | null => {
  if (!event.tool_call_id) return null;
  const toolId = boundedText(event.payload.tool_id, 80) ?? "unknown tool";
  return {
    toolCallId: event.tool_call_id,
    toolId,
    description:
      boundedText(event.payload.summary) ??
      boundedText(event.payload.description) ??
      `Allow Sam to use ${toolId}?`,
    details: approvalDetails(toolId, event.payload.arguments),
    riskClass: boundedText(event.payload.risk_class, 40),
    monotonicMs: event.monotonic_ms,
  };
};

const updateFrom = (event: ProtocolEvent): UpdateActivity | null => {
  const componentId = boundedText(event.payload.component_id, 64);
  const state = boundedText(event.payload.state, 40);
  if (!event.update_tx_id || !componentId || !state) return null;
  return {
    transactionId: event.update_tx_id,
    componentId,
    state,
    candidateVersion: boundedText(event.payload.candidate_version, 128),
    error: boundedText(event.payload.error, 240),
  };
};

export function withConnection(state: UiState, connection: ConnectionState): UiState {
  if (
    connection === state.connection &&
    !(connection === "offline" && state.conversationalState !== "OFFLINE")
  ) {
    return state;
  }
  if (connection === "offline") {
    return {
      ...state,
      historyRead: state.historyRead ? { ...state.historyRead, status: "stale" } : undefined,
      workspaceProposal: undefined,
      interruptionPolicy: undefined,
      connection,
      providerDiscovery: {
        status:
          state.sessionId || state.providerCatalog.length || state.model ? "stale" : "unavailable",
        reason: "The local service disconnected.",
      },
      priorConversationalState:
        state.conversationalState === "OFFLINE"
          ? state.priorConversationalState
          : state.conversationalState,
      conversationalState: "OFFLINE",
      transcript: state.playbackGenerationId
        ? withDeliveryStatus(
            state.transcript,
            { generation_id: state.playbackGenerationId },
            "uncertain",
          )
        : state.transcript,
      voiceInputHealth: undefined,
      voiceInput: state.voiceInput
        ? { ...state.voiceInput, state: "unavailable", gestureId: undefined }
        : undefined,
      lastLocalControl: undefined,
      sttHealth: undefined,
      synthesisHealth: undefined,
      playbackHealth: undefined,
      provisionalTranscript: null,
      candidateTurnId: undefined,
      retiredTurnIds: retireId(state.retiredTurnIds, state.turnId),
      retiredGenerationIds: retireId(state.retiredGenerationIds, state.generationId),
      turnId: undefined,
      generationId: undefined,
      playbackGenerationId: undefined,
      pendingUserMessageId: undefined,
      pendingShutdownId: undefined,
      metrics: { rms: 0, peak: 0, speechProbability: 0, playbackEnvelope: 0 },
      pendingCommandIds: [],
      pendingToolApproval: null,
    };
  }
  return { ...state, connection };
}

export function reduceProtocolEvent(state: UiState, incoming: ProtocolEvent): UiState {
  if (
    (incoming.type === "control.acknowledged" || incoming.type === "control.rejected") &&
    incoming.payload.command_type === "control.conversation.history.read"
  )
    return reduceHistoryReply(state, incoming);
  if (incoming.type === "conversation.changed" && !acceptsConversationChange(state, incoming))
    return state;
  const event =
    incoming.type === "conversation.changed" ? { ...incoming, type: "system.ready" } : incoming;
  const saved = event.type === "system.ready" ? conversationSnapshot(event) : undefined;
  if (
    event.type === "system.ready" &&
    !saved &&
    (event.payload.conversation !== undefined || state.conversation !== undefined)
  )
    return state;
  const startsNewRuntime = Boolean(
    saved && state.conversation && saved.conversation.runtimeId !== state.conversation.runtimeId,
  );
  if (
    saved &&
    state.conversation &&
    !startsNewRuntime &&
    (saved.conversation.revision < state.conversation.revision ||
      (event.session_id !== state.sessionId &&
        saved.conversation.revision === state.conversation.revision))
  )
    return state;
  if (
    event.type !== "system.ready" &&
    isConversationEvent(event.type) &&
    state.conversationSnapshotMs !== undefined &&
    event.monotonic_ms <= state.conversationSnapshotMs
  )
    return state;
  const startsNewSession = Boolean(
    event.type === "system.ready" &&
      event.session_id &&
      state.sessionId &&
      event.session_id !== state.sessionId,
  );
  const previousMs = state.lastMonotonicByType[event.type];
  if (
    !startsNewRuntime &&
    !startsNewSession &&
    previousMs !== undefined &&
    event.monotonic_ms <= previousMs
  )
    return state;
  if (
    !startsNewSession &&
    state.sessionId &&
    event.session_id &&
    event.session_id !== state.sessionId
  ) {
    return state;
  }
  if (isStaleConversationEvent(state, event)) return state;
  if (event.type === "voice.state_changed" && !isConversationalState(event.payload.to))
    return state;
  if (
    (event.type === "control.acknowledged" || event.type === "control.rejected") &&
    event.payload.command_type === "control.user_message.submit" &&
    typeof event.payload.command_id === "string" &&
    !state.pendingCommandIds.includes(event.payload.command_id)
  )
    return state;
  if (
    event.type === "system.stopping" ||
    (event.type === "control.acknowledged" &&
      typeof event.payload.command_id === "string" &&
      state.pendingCommandIds.includes(event.payload.command_id) &&
      event.payload.application_stopping === true)
  ) {
    return { ...withConnection(state, "offline"), applicationStopped: true };
  }

  const conversationEvent = isConversationEvent(event.type);
  const candidateEvent = conversationEvent && isCandidateEvent(event);
  const newTurn = Boolean(
    conversationEvent &&
      !candidateEvent &&
      event.turn_id &&
      event.turn_id !== state.turnId &&
      startsTurn(event),
  );
  const newGeneration = Boolean(
    conversationEvent &&
      !candidateEvent &&
      event.generation_id &&
      event.generation_id !== state.generationId &&
      startsTurn(event),
  );
  const startsNewGeneration = newTurn || newGeneration;

  let next: UiState = {
    ...state,
    sessionId: event.session_id ?? state.sessionId,
    turnId: conversationEvent && !candidateEvent ? (event.turn_id ?? state.turnId) : state.turnId,
    generationId:
      conversationEvent && !candidateEvent
        ? newTurn
          ? event.generation_id
          : (event.generation_id ?? state.generationId)
        : state.generationId,
    candidateTurnId:
      event.type === "stt.cancelled" || newTurn
        ? undefined
        : candidateEvent
          ? (event.turn_id ?? state.candidateTurnId)
          : state.candidateTurnId,
    retiredTurnIds: newTurn ? retireId(state.retiredTurnIds, state.turnId) : state.retiredTurnIds,
    retiredGenerationIds: startsNewGeneration
      ? retireId(state.retiredGenerationIds, state.generationId)
      : state.retiredGenerationIds,
    ...(startsNewGeneration
      ? {
          playbackGenerationId: undefined,
          latestToolActivity: null,
          pendingToolApproval: null,
          provisionalTranscript:
            state.candidateTurnId === event.turn_id && state.provisionalTranscript?.role === "user"
              ? state.provisionalTranscript
              : null,
        }
      : {}),
    ...(LIFECYCLE_EVENTS.has(event.type)
      ? {
          recentLifecycle: [
            ...(state.recentLifecycle ?? []).slice(-23),
            {
              type: event.type,
              at: event.monotonic_ms,
              turn: boundedText(event.turn_id, 120),
              generation: boundedText(event.generation_id, 120),
              command: boundedText(event.payload.command_id, 120),
              outcome:
                event.type === "control.rejected"
                  ? "denied"
                  : event.type === "control.acknowledged"
                    ? "acknowledged"
                    : ["skipped", "completed", "cancelled", "failed", "superseded"].find(
                        (status) =>
                          status === event.payload.status || status === event.payload.outcome,
                      ),
            },
          ],
        }
      : {}),
    lastMonotonicByType: {
      ...state.lastMonotonicByType,
      [event.type]: event.monotonic_ms,
    },
  };

  if (event.type === "voice.input_state") {
    return { ...next, voiceInput: voiceInputProjection(event.payload, next.voiceInput) };
  }
  if (event.type === "system.ready") {
    const readyState = isConversationalState(event.payload.state) ? event.payload.state : "IDLE";
    next = {
      ...next,
      voiceInput: voiceInputProjection(
        event.payload.voice_input,
        startsNewSession || startsNewRuntime ? undefined : next.voiceInput,
      ),
    };
    const readyActive = !["IDLE", "ERROR", "OFFLINE"].includes(readyState);
    const readyTurnId = readyActive ? event.turn_id : undefined;
    const readyGenerationId = readyActive ? event.generation_id : undefined;
    const readyCatalog = providerCatalog(event.payload.provider_catalog);
    const readyModel = boundedText(event.payload.model);
    const readyPendingProvider = boundedText(event.payload.pending_provider);
    const readyPendingModel = boundedText(event.payload.pending_model);
    const readyScanning = event.payload.provider_scan_active === true;
    const readyRetrying = event.payload.provider_retrying === true;
    const readyDiscoveryFailed =
      event.payload.provider_discovery_state === "failed" ||
      readyCatalog.some(
        (item) =>
          !item.models.length &&
          !item.installedModels.length &&
          ["timeout", "cli_failed", "malformed"].includes(item.inventoryStatus ?? ""),
      );
    const readyRequestId = boundedText(event.payload.pending_provider_request_id, 120);
    const installedCount = readyCatalog.reduce(
      (count, provider) => count + provider.installedModels.length,
      0,
    );
    const readyAuthorityEpoch = authorityEpoch(event.payload.capability_authority_epoch);
    const readyAuthority =
      startsNewSession || startsNewRuntime
        ? {
            active:
              typeof event.payload.capability_authority_active === "boolean"
                ? event.payload.capability_authority_active
                : next.capabilityAuthorityActive,
            epoch: readyAuthorityEpoch ?? next.capabilityAuthorityEpoch,
          }
        : authoritativeCapabilityState(
            next.capabilityAuthorityActive,
            next.capabilityAuthorityEpoch,
            event.payload.capability_authority_active,
            readyAuthorityEpoch,
          );
    return {
      ...next,
      connection: "connected",
      applicationStopped: false,
      samVersion: boundedText(event.payload.sam_version, 32),
      samName: boundedText(event.payload.sam_name, 80) ?? "Sam",
      samAuthor: boundedText(event.payload.sam_author, 160),
      provider: boundedText(event.payload.provider),
      model: readyModel,
      modelUnloadSupported: event.payload.model_unload_supported === true,
      pendingProvider: readyPendingProvider,
      pendingModel: readyPendingModel,
      desiredProvider: boundedText(event.payload.desired_provider, 80),
      desiredModel: boundedText(event.payload.desired_model, 256),
      selectionReason: boundedText(event.payload.selection_reason, 500),
      sttStatus: boundedText(event.payload.stt_status, 500),
      recognitionLanguage: boundedText(event.payload.recognition_language, 12),
      voiceInputHealth: startsNewSession ? undefined : next.voiceInputHealth,
      lastLocalControl: startsNewSession ? undefined : next.lastLocalControl,
      sttHealth: startsNewSession ? undefined : next.sttHealth,
      synthesisHealth: startsNewSession ? undefined : next.synthesisHealth,
      playbackHealth: startsNewSession ? undefined : next.playbackHealth,
      ttsBackend: boundedText(event.payload.tts_backend, 80),
      ttsSelection: speechSelection(event.payload.tts_selection),
      speechLanguage: speechLanguage(event.payload.speech_language),
      providerCatalog: readyCatalog,
      providerDiscovery: {
        ...(event.payload.provider_discovery_state === "unloaded" ? { modelUnloaded: true } : {}),
        status: readyScanning
          ? "scanning"
          : readyDiscoveryFailed
            ? "failed"
            : readyModel ||
                readyCatalog.some((item) => item.models.length || item.installedModels.length)
              ? "available"
              : "empty",
        ...(readyScanning && readyRequestId ? { requestId: readyRequestId } : {}),
        retrying: readyRetrying,
        reason: boundedText(event.payload.provider_discovery_reason, 500),
      },
      startupLifecycle: readyScanning
        ? event.payload.provider_discovery_state === "unloading_model"
          ? "unloading_model"
          : readyPendingModel &&
              !readyRetrying &&
              event.payload.provider_discovery_state !== "scanning"
            ? "loading_model"
            : "scanning"
        : readyModel
          ? "ready_transition"
          : readyPendingModel
            ? "loading_model"
            : installedCount > 1
              ? "waiting_for_model_choice"
              : "blocked",
      diagnosticReason: boundedText(event.payload.model_unavailable_reason, 500),
      cloudAllowed:
        typeof event.payload.cloud_allowed === "boolean"
          ? event.payload.cloud_allowed
          : next.cloudAllowed,
      visualSettings: visualSettings(event.payload.visual_settings) ?? next.visualSettings,
      audioSettings: audioSettings(event.payload.audio_settings) ?? next.audioSettings,
      lifecycleSettings:
        lifecycleSettings(event.payload.lifecycle_settings) ?? next.lifecycleSettings,
      conversationalState: readyState,
      turnId: readyTurnId,
      generationId: readyGenerationId,
      playbackGenerationId: readyActive
        ? boundedText(event.payload.playback_generation_id, 120)
        : undefined,
      candidateTurnId: undefined,
      retiredTurnIds: (startsNewSession || startsNewRuntime
        ? []
        : retireId(
            state.retiredTurnIds,
            state.turnId && state.turnId !== readyTurnId ? state.turnId : undefined,
          )
      ).filter((id) => id !== readyTurnId),
      retiredGenerationIds: (startsNewSession || startsNewRuntime
        ? []
        : retireId(
            state.retiredGenerationIds,
            state.generationId && state.generationId !== readyGenerationId
              ? state.generationId
              : undefined,
          )
      ).filter((id) => id !== readyGenerationId),
      provisionalTranscript: null,
      interruptionPolicy:
        event.payload.interruption_policy === "standard" ||
        event.payload.interruption_policy === "explicit_only"
          ? event.payload.interruption_policy
          : undefined,
      microphoneEnabled:
        typeof event.payload.microphone_enabled === "boolean"
          ? event.payload.microphone_enabled
          : next.microphoneEnabled,
      ttsOutputEnabled:
        typeof event.payload.tts_output_enabled === "boolean"
          ? event.payload.tts_output_enabled
          : next.ttsOutputEnabled,
      capabilityAuthorityActive: readyAuthority.active,
      capabilityAuthorityEpoch: readyAuthority.epoch,
      consoleGitStatusPreview: event.payload.console_git_status_preview === true,
      workspaceProposal: undefined,
      latestToolActivity: readyAuthority.active ? next.latestToolActivity : null,
      pendingToolApproval: readyAuthority.active ? next.pendingToolApproval : null,
      ...(startsNewSession || startsNewRuntime
        ? {
            sessionId: event.session_id,
            lastMonotonicByType: { [event.type]: event.monotonic_ms },
            metrics: { rms: 0, peak: 0, speechProbability: 0, playbackEnvelope: 0 },
            pendingUserMessageId: undefined,
            pendingShutdownId: undefined,
            retiredPlaybackGenerationIds: [],
            recentLifecycle: [],
            latestToolActivity: null,
            pendingToolApproval: null,
            capabilityAuthorityReason: undefined,
            pendingCommandIds: [],
          }
        : {}),
      ...(saved ? { ...saved, conversationSnapshotMs: event.monotonic_ms } : {}),
    };
  }
  if (event.type === "local.control") {
    const kind = event.payload.kind;
    const outcome = event.payload.outcome;
    const requestId = boundedText(event.payload.request_id, 120);
    if (
      (kind === "switch_inference" || kind === "unload_inference") &&
      requestId &&
      next.providerDiscovery.requestId &&
      requestId !== next.providerDiscovery.requestId
    )
      return state;
    if (
      (kind !== "switch_inference" && kind !== "unload_inference" && kind !== "stop_speaking") ||
      !["started", "success", "unavailable", "ambiguous", "blocked", "invalid", "failed"].includes(
        String(outcome),
      )
    )
      return state;
    next = {
      ...next,
      lastLocalControl: {
        kind,
        outcome: outcome as NonNullable<UiState["lastLocalControl"]>["outcome"],
        provider: boundedText(event.payload.provider, 80),
        model: boundedText(event.payload.model, 256),
      },
    };
  } else if (event.type === "component.health") {
    const healthTargets = {
      voice_input: { key: "voiceInputHealth", label: "Microphone capture" },
      stt: { key: "sttHealth", label: "Speech recognition" },
      synthesis: { key: "synthesisHealth", label: "Speech synthesis" },
      playback: { key: "playbackHealth", label: "Audio output" },
    } as const;
    const component = event.payload.component;
    if (typeof component !== "string" || !(component in healthTargets)) return state;
    const target = healthTargets[component as keyof typeof healthTargets];
    const status = event.payload.state;
    if (status !== "healthy" && status !== "degraded") return state;
    const reason = boundedText(event.payload.reason, 500);
    const priorHealthReason = next[target.key]?.reason;
    const prefix = `${target.label}: `;
    next = {
      ...next,
      [target.key]: { status, reason, retrying: event.payload.retrying === true },
      speechLanguage: speechLanguage(event.payload.speech_language) ?? next.speechLanguage,
      ttsSelection:
        component === "synthesis" && status === "healthy"
          ? (speechSelection(event.payload.tts_selection) ?? next.ttsSelection)
          : next.ttsSelection,
      diagnosticReason:
        status === "degraded"
          ? `${prefix}${reason ?? "unavailable"}`
          : priorHealthReason && next.diagnosticReason === `${prefix}${priorHealthReason}`
            ? undefined
            : next.diagnosticReason,
    };
  } else if (event.type === "provider.discovery") {
    const phase = boundedText(event.payload.state, 40);
    const requestId = boundedText(event.payload.request_id, 120);
    const profileActivation =
      phase === "scanning" && event.payload.profile_activation === true && requestId;
    if (
      !profileActivation &&
      next.providerDiscovery.requestId &&
      requestId !== next.providerDiscovery.requestId
    )
      return state;
    if (
      ![
        "scanning",
        "loading_model",
        "unloading_model",
        "unloaded",
        "ready",
        "blocked",
        "failed",
      ].includes(phase ?? "") ||
      (event.payload.catalog !== undefined && !Array.isArray(event.payload.catalog))
    ) {
      return {
        ...next,
        providerDiscovery: {
          status: "failed",
          requestId,
          reason: "Invalid provider discovery result.",
        },
        protocolError: "Invalid provider discovery result from Sam core",
      };
    }
    const catalog = providerCatalog(event.payload.catalog);
    const provider = boundedText(event.payload.provider, 80);
    const model = boundedText(event.payload.model, 256);
    const reason = boundedText(event.payload.reason, 500);
    const inProgress =
      phase === "scanning" || phase === "loading_model" || phase === "unloading_model";
    const preserveCurrent =
      event.payload.preserve_current === true && !!next.provider && !!next.model;
    const discoveryStatus = inProgress
      ? "scanning"
      : phase === "failed"
        ? "failed"
        : catalog.some((item) => item.models.length || item.installedModels.length) ||
            (phase === "ready" && model)
          ? "available"
          : "empty";
    const startupLifecycle =
      preserveCurrent && !inProgress
        ? "ready_transition"
        : phase === "ready"
          ? "ready_transition"
          : phase === "loading_model" || phase === "unloading_model"
            ? phase
            : phase === "scanning"
              ? "scanning"
              : phase === "blocked" &&
                  catalog.reduce((count, item) => count + item.installedModels.length, 0) > 1
                ? "waiting_for_model_choice"
                : "blocked";
    next = {
      ...next,
      provider:
        preserveCurrent && phase !== "ready"
          ? next.provider
          : phase === "ready"
            ? provider
            : phase === "unloaded"
              ? provider
              : phase === "blocked" || phase === "failed"
                ? undefined
                : next.provider,
      model:
        preserveCurrent && phase !== "ready"
          ? next.model
          : phase === "ready"
            ? model
            : phase === "blocked" || phase === "failed" || phase === "unloaded"
              ? undefined
              : next.model,
      pendingProvider: inProgress ? provider : undefined,
      pendingModel: inProgress ? model : undefined,
      desiredProvider: boundedText(event.payload.desired_provider, 80) ?? next.desiredProvider,
      desiredModel: boundedText(event.payload.desired_model, 256) ?? next.desiredModel,
      modelUnloadSupported:
        typeof event.payload.model_unload_supported === "boolean"
          ? event.payload.model_unload_supported
          : next.modelUnloadSupported,
      selectionReason: preserveCurrent ? next.selectionReason : (reason ?? next.selectionReason),
      diagnosticReason: phase === "ready" ? undefined : (reason ?? next.diagnosticReason),
      providerCatalog: catalog.length
        ? catalog
        : inProgress || phase === "failed"
          ? next.providerCatalog
          : catalog,
      providerDiscovery: {
        ...(phase === "unloaded" ? { modelUnloaded: true } : {}),
        status: discoveryStatus,
        requestId,
        reason,
        retrying:
          phase === "scanning" &&
          typeof event.payload.retry_attempt === "number" &&
          event.payload.retry_attempt >= 1,
      },
      startupLifecycle,
    };
  } else if (event.type === "capability.authority_changed") {
    const changedEpoch = authorityEpoch(event.payload.epoch);
    const applies =
      changedEpoch !== null &&
      changedEpoch >= next.capabilityAuthorityEpoch &&
      typeof event.payload.active === "boolean";
    if (applies) {
      const authority = authoritativeCapabilityState(
        next.capabilityAuthorityActive,
        next.capabilityAuthorityEpoch,
        event.payload.active,
        changedEpoch,
      );
      next = {
        ...next,
        capabilityAuthorityActive: authority.active,
        capabilityAuthorityEpoch: authority.epoch,
        capabilityAuthorityReason: authority.active
          ? undefined
          : boundedText(event.payload.reason, 120),
        latestToolActivity: authority.active ? next.latestToolActivity : null,
        pendingToolApproval: authority.active ? next.pendingToolApproval : null,
      };
    }
  } else if (isToolEvent(event.type)) {
    const latestToolActivity = toolActivityFrom(event);
    const terminal = new Set<ToolEventType>([
      "tool.started",
      "tool.completed",
      "tool.failed",
      "tool.cancelled",
      "tool.denied",
    ]);
    next = {
      ...next,
      latestToolActivity,
      pendingToolApproval:
        event.type === "tool.approval_requested"
          ? approvalFrom(event)
          : terminal.has(event.type) &&
              next.pendingToolApproval?.toolCallId === latestToolActivity.toolCallId
            ? null
            : next.pendingToolApproval,
    };
  } else if (event.type === "update.state_changed") {
    next = { ...next, updateActivity: updateFrom(event) ?? next.updateActivity };
  } else if (event.type === "voice.state_changed" && isConversationalState(event.payload.to)) {
    const terminal = ["IDLE", "ERROR", "OFFLINE"].includes(event.payload.to);
    next = {
      ...next,
      priorConversationalState: next.conversationalState,
      conversationalState:
        event.payload.to === "ENDPOINT_CANDIDATE" && event.payload.reason === "stt_finalizing"
          ? "COMMITTING"
          : event.payload.to,
      diagnosticReason: event.payload.to === "LISTENING" ? undefined : next.diagnosticReason,
      turnId: terminal ? undefined : next.turnId,
      generationId: terminal ? undefined : next.generationId,
      playbackGenerationId: terminal ? undefined : next.playbackGenerationId,
      candidateTurnId: terminal ? undefined : next.candidateTurnId,
      retiredTurnIds: terminal ? retireId(next.retiredTurnIds, next.turnId) : next.retiredTurnIds,
      retiredGenerationIds: terminal
        ? retireId(next.retiredGenerationIds, next.generationId)
        : next.retiredGenerationIds,
      provisionalTranscript: terminal ? null : next.provisionalTranscript,
      metrics: terminal
        ? { rms: 0, peak: 0, speechProbability: 0, playbackEnvelope: 0 }
        : next.metrics,
      latestToolActivity: terminal ? null : next.latestToolActivity,
      pendingToolApproval: terminal ? null : next.pendingToolApproval,
    };
  } else if (event.type === "voice.level") {
    next = {
      ...next,
      metrics: {
        ...next.metrics,
        rms: clamp(event.payload.rms),
        peak: clamp(event.payload.peak),
        speechProbability: clamp(event.payload.speech_probability),
      },
    };
  } else if (event.type === "tts.started") {
    next = { ...next, playbackGenerationId: event.generation_id };
  } else if (event.type === "tts.completed") {
    next = {
      ...next,
      playbackGenerationId: undefined,
      retiredPlaybackGenerationIds: retireId(
        next.retiredPlaybackGenerationIds ?? [],
        event.generation_id,
      ),
      metrics: { ...next.metrics, playbackEnvelope: 0 },
    };
  } else if (event.type === "tts.level") {
    next = {
      ...next,
      playbackGenerationId: event.generation_id,
      metrics: { ...next.metrics, playbackEnvelope: clamp(event.payload.envelope) },
    };
  } else if (event.type === "transcript.partial") {
    const text = transcriptText(event);
    const role = transcriptRole(event.payload.role);
    if (text && role) {
      next = {
        ...next,
        provisionalTranscript: {
          role,
          text,
          monotonicMs: event.monotonic_ms,
        },
      };
    } else if (text) {
      next = { ...next, protocolError: "Transcript event is missing a valid user/assistant role." };
    }
  } else if (event.type === "transcript.final") {
    const text = transcriptText(event);
    const role = transcriptRole(event.payload.role);
    const provisionalVoiceText =
      role === "user" &&
      !event.generation_id &&
      event.payload.source !== "text" &&
      !event.payload.command_id;
    if (text && role && (event.payload.candidate === true || provisionalVoiceText)) {
      next = {
        ...next,
        provisionalTranscript: { role, text, monotonicMs: event.monotonic_ms },
      };
    } else if (text && role) {
      next = withCommittedTranscript(next, event, role, text, Boolean(event.payload.interrupted));
    } else if (text) {
      next = { ...next, protocolError: "Transcript event is missing a valid user/assistant role." };
    }
  } else if (event.type === "turn.committed") {
    const text = transcriptText(event);
    if (text) next = withCommittedTranscript(next, event, "user", text);
  } else if (event.type === "tts.failed") {
    next = {
      ...next,
      transcript: withDeliveryStatus(next.transcript, event, "failed"),
      priorConversationalState: next.conversationalState,
      conversationalState: "ERROR",
      playbackGenerationId: undefined,
      retiredPlaybackGenerationIds: retireId(
        next.retiredPlaybackGenerationIds ?? [],
        event.generation_id,
      ),
      provisionalTranscript: null,
      metrics: { ...next.metrics, playbackEnvelope: 0 },
      retiredTurnIds: retireId(next.retiredTurnIds, next.turnId),
      retiredGenerationIds: retireId(next.retiredGenerationIds, next.generationId),
      turnId: undefined,
      generationId: undefined,
      candidateTurnId: undefined,
      latestToolActivity: null,
      pendingToolApproval: null,
      diagnosticReason: `Speech output failed: ${boundedText(event.payload.reason, 500) ?? "playback unavailable"}`,
    };
  } else if (event.type === "tts.cancelled") {
    next = {
      ...next,
      transcript: withDeliveryStatus(next.transcript, event, "stopped"),
      retiredPlaybackGenerationIds: retireId(
        next.retiredPlaybackGenerationIds ?? [],
        event.generation_id,
      ),
      ...(event.generation_id === next.playbackGenerationId
        ? { playbackGenerationId: undefined, metrics: { ...next.metrics, playbackEnvelope: 0 } }
        : {}),
    };
  } else if (event.type === "stt.cancelled") {
    const reason = boundedText(event.payload.reason, 120);
    next = {
      ...next,
      provisionalTranscript:
        next.provisionalTranscript?.role === "user" ? null : next.provisionalTranscript,
      diagnosticReason:
        reason === "playback_echo"
          ? "Ignored speech that matched Sam's current playback."
          : reason === "candidate_not_credible"
            ? "The interruption was heard but could not be confirmed as a user turn."
            : next.diagnosticReason,
    };
  } else if (event.type === "model.delta" && typeof event.payload.text === "string") {
    const current = next.provisionalTranscript;
    next = {
      ...next,
      provisionalTranscript: {
        role: "assistant",
        text: `${current?.role === "assistant" ? current.text : ""}${event.payload.text}`,
        monotonicMs: event.monotonic_ms,
      },
    };
  } else if (event.type === "model.completed") {
    const text = transcriptText(event);
    next = text
      ? withCommittedTranscript(next, event, "assistant", text)
      : { ...next, provisionalTranscript: null };
    const proposal =
      text &&
      next.connection === "connected" &&
      next.capabilityAuthorityActive &&
      event.generation_id &&
      event.generation_id === state.generationId
        ? parseWorkspaceProposal(event.payload.workspace_proposal, event.generation_id)
        : undefined;
    next = {
      ...next,
      workspaceProposal:
        proposal?.authorityEpoch === next.capabilityAuthorityEpoch ? proposal : undefined,
    };
  } else if (event.type === "model.cancelled") {
    const superseded = event.payload.outcome === "superseded";
    const interrupted = next.conversationalState === "INTERRUPTED";
    next = {
      ...next,
      priorConversationalState: next.conversationalState,
      conversationalState: interrupted ? "INTERRUPTED" : "IDLE",
      playbackGenerationId: undefined,
      ...(next.pendingUserMessageId === event.payload.command_id
        ? { pendingUserMessageId: undefined }
        : {}),
      provisionalTranscript: null,
      retiredGenerationIds: retireId(next.retiredGenerationIds, event.generation_id),
      retiredTurnIds: interrupted
        ? next.retiredTurnIds
        : retireId(next.retiredTurnIds, next.turnId),
      turnId: interrupted ? next.turnId : undefined,
      generationId: interrupted ? next.generationId : undefined,
      latestToolActivity: null,
      pendingToolApproval: null,
      diagnosticReason: superseded
        ? "The previous response was superseded by a newer request."
        : (boundedText(event.payload.reason, 500) ?? "The model response was cancelled."),
    };
  } else if (event.type === "control.acknowledged" || event.type === "control.rejected") {
    const commandId = event.payload.command_id;
    const discoveryResponse =
      event.payload.command_type === "control.providers.rescan" ||
      event.payload.command_type === "control.model.select" ||
      event.payload.command_type === "control.model.unload";
    if (
      discoveryResponse &&
      next.providerDiscovery.requestId &&
      commandId !== next.providerDiscovery.requestId
    ) {
      return {
        ...next,
        pendingCommandIds: next.pendingCommandIds.filter((pending) => pending !== commandId),
      };
    }
    const rejectedDiscovery =
      event.type === "control.rejected" &&
      discoveryResponse &&
      commandId === next.providerDiscovery.requestId;
    const acknowledgedAuthorityEpoch = authorityEpoch(event.payload.capability_authority_epoch);
    const appliesSettings =
      event.type === "control.acknowledged" &&
      typeof commandId === "string" &&
      next.pendingCommandIds.includes(commandId);
    const updatesCapabilityAuthority =
      appliesSettings &&
      acknowledgedAuthorityEpoch !== null &&
      acknowledgedAuthorityEpoch >= next.capabilityAuthorityEpoch &&
      typeof event.payload.capability_authority_active === "boolean";
    const acknowledgedAuthority = updatesCapabilityAuthority
      ? authoritativeCapabilityState(
          next.capabilityAuthorityActive,
          next.capabilityAuthorityEpoch,
          event.payload.capability_authority_active,
          acknowledgedAuthorityEpoch,
        )
      : null;
    next = {
      ...next,
      pendingCommandIds:
        typeof commandId === "string"
          ? next.pendingCommandIds.filter((pending) => pending !== commandId)
          : next.pendingCommandIds,
      ...(event.type === "control.acknowledged" &&
      typeof commandId === "string" &&
      next.pendingCommandIds.includes(commandId) &&
      (event.payload.interruption_policy === "standard" ||
        event.payload.interruption_policy === "explicit_only")
        ? { interruptionPolicy: event.payload.interruption_policy }
        : {}),
      ...(event.type === "control.rejected" &&
      event.payload.command_id === next.pendingUserMessageId
        ? { pendingUserMessageId: undefined }
        : {}),
      ...(event.type === "control.rejected" && event.payload.command_id === next.pendingShutdownId
        ? { pendingShutdownId: undefined }
        : {}),
      microphoneEnabled:
        appliesSettings && typeof event.payload.microphone_enabled === "boolean"
          ? event.payload.microphone_enabled
          : next.microphoneEnabled,
      ttsOutputEnabled:
        appliesSettings && typeof event.payload.tts_output_enabled === "boolean"
          ? event.payload.tts_output_enabled
          : next.ttsOutputEnabled,
      capabilityAuthorityActive: acknowledgedAuthority?.active ?? next.capabilityAuthorityActive,
      capabilityAuthorityEpoch: acknowledgedAuthority?.epoch ?? next.capabilityAuthorityEpoch,
      latestToolActivity: acknowledgedAuthority?.active === false ? null : next.latestToolActivity,
      pendingToolApproval:
        acknowledgedAuthority?.active === false ? null : next.pendingToolApproval,
      protocolError:
        event.type === "control.rejected" && typeof event.payload.error === "string"
          ? event.payload.error
          : next.protocolError,
      ...(rejectedDiscovery
        ? {
            providerDiscovery: {
              status: "failed" as const,
              requestId: next.providerDiscovery.requestId,
              reason: boundedText(event.payload.error, 500) ?? "Provider discovery failed.",
            },
            startupLifecycle: next.model ? next.startupLifecycle : ("blocked" as const),
          }
        : {}),
      startupLifecycle:
        appliesSettings && event.payload.application_restarting === true
          ? "starting"
          : next.startupLifecycle,
      recognitionLanguage: appliesSettings
        ? (boundedText(event.payload.recognition_language, 12) ?? next.recognitionLanguage)
        : next.recognitionLanguage,
      visualSettings: appliesSettings
        ? (visualSettings(event.payload.visual_settings) ?? next.visualSettings)
        : next.visualSettings,
      audioSettings: appliesSettings
        ? (audioSettings(event.payload.audio_settings) ?? next.audioSettings)
        : next.audioSettings,
      lifecycleSettings: appliesSettings
        ? (lifecycleSettings(event.payload.lifecycle_settings) ?? next.lifecycleSettings)
        : next.lifecycleSettings,
    };
  } else if (event.type === "component.error") {
    const stage = boundedText(event.payload.component, 80);
    const stageLabel =
      stage === "model"
        ? event.payload.outcome === "timeout"
          ? "Response timed out"
          : "Response failed"
        : stage === "tts"
          ? "Speech output failed"
          : stage === "turn"
            ? "Request failed"
            : stage === "audio" || stage === "voice_input"
              ? "Speech input failed"
              : "A local component failed";
    const reason =
      boundedText(event.payload.reason, 500) ??
      boundedText(event.payload.error, 500) ??
      "Text controls may remain available.";
    if (state.turnId && !event.turn_id && !event.generation_id)
      return { ...next, diagnosticReason: `${stageLabel}: ${reason}` };
    next = {
      ...next,
      ...(next.pendingUserMessageId === event.payload.command_id
        ? { pendingUserMessageId: undefined }
        : {}),
      priorConversationalState: next.conversationalState,
      conversationalState: "ERROR",
      provisionalTranscript: null,
      playbackGenerationId: undefined,
      retiredTurnIds: retireId(next.retiredTurnIds, next.turnId),
      retiredGenerationIds: retireId(next.retiredGenerationIds, next.generationId),
      turnId: undefined,
      generationId: undefined,
      candidateTurnId: undefined,
      latestToolActivity: null,
      pendingToolApproval: null,
      diagnosticReason: `${stageLabel}: ${reason}`,
    };
  }
  return next;
}

export const resetUiState = (): UiState => ({
  ...INITIAL_UI_STATE,
  metrics: { ...INITIAL_UI_STATE.metrics },
  transcript: [],
  lastMonotonicByType: {},
});
