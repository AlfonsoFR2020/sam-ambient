export const PROTOCOL_VERSION = 1 as const;

export const CONVERSATIONAL_STATES = [
  "IDLE",
  "LISTENING",
  "USER_SPEAKING",
  "ENDPOINT_CANDIDATE",
  "COMMITTING",
  "THINKING",
  "SPEAKING",
  "INTERRUPTION_CANDIDATE",
  "INTERRUPTED",
  "RECOVERING",
  "ERROR",
  "OFFLINE",
] as const;

export type ConversationalState = (typeof CONVERSATIONAL_STATES)[number];
export type ConnectionState = "connecting" | "connected" | "offline";

export interface ProtocolEvent {
  protocol: typeof PROTOCOL_VERSION;
  type: string;
  monotonic_ms: number;
  payload: Record<string, unknown>;
  session_id?: string;
  turn_id?: string;
  generation_id?: string;
  cancellation_id?: string;
  tool_call_id?: string;
  update_tx_id?: string;
}

export const CONTROL_COMMAND_TYPES = [
  "control.microphone.set",
  "control.voice_input_mode.set",
  "control.interruption_policy.set",
  "control.push_to_talk",
  "control.conversation.history.read",
  "control.conversation.preferences.read",
  "control.conversation.preferences.set",
  "control.conversation.select",
  "control.conversation.launch_policy.set",
  "control.tts_output.set",
  "control.stop_speaking",
  "control.emergency_stop",
  "control.user_message.submit",
  "control.tool.approve",
  "control.tool.deny",
  "control.capabilities.revoke_all",
  "control.capability.execute",
  "control.capability.cancel",
  "control.capability.review",
  "control.providers.rescan",
  "control.connection_profiles",
  "control.model.select",
  "control.model.unload",
  "control.visual_settings.set",
  "control.audio_settings.set",
  "control.recognition_language.set",
  "control.lifecycle_settings.set",
  "control.application.restart",
  "control.application.quit",
] as const;

export type ControlCommandType = (typeof CONTROL_COMMAND_TYPES)[number];

export interface ControlCommand {
  protocol: typeof PROTOCOL_VERSION;
  type: ControlCommandType;
  command_id: string;
  monotonic_ms: number;
  payload: Record<string, unknown>;
  session_id?: string;
  turn_id?: string;
  generation_id?: string;
  cancellation_id?: string;
  tool_call_id?: string;
}

export const TOOL_EVENT_TYPES = [
  "tool.requested",
  "tool.authorizing",
  "tool.approval_requested",
  "tool.started",
  "tool.completed",
  "tool.failed",
  "tool.cancelled",
  "tool.denied",
] as const;

export type ToolEventType = (typeof TOOL_EVENT_TYPES)[number];

export interface ToolActivity {
  toolCallId: string;
  toolId: string;
  eventType: ToolEventType;
  riskClass?: string;
  detail?: string;
  monotonicMs: number;
}

export interface ToolApprovalRequest {
  toolCallId: string;
  toolId: string;
  description: string;
  details?: string;
  riskClass?: string;
  monotonicMs: number;
}

export interface UpdateActivity {
  transactionId: string;
  componentId: string;
  state: string;
  candidateVersion?: string;
  error?: string;
}

export interface TranscriptEntry {
  workspaceContextExcluded?: boolean;
  memorySupplied?: { count: number; currentIds: string[] };
  commandId?: string;
  id: string;
  role: "user" | "assistant";
  text: string;
  interrupted: boolean;
  deliveryStatus?: "stopped" | "failed" | "uncertain";
  monotonicMs: number;
  turnId?: string;
  generationId?: string;
  recovered?: boolean;
  uncommitted?: boolean;
  truncated?: boolean;
}

export interface ConversationState {
  historyReadable?: boolean;
  runtimeId: string;
  revision: number;
  persistent: boolean;
  launchPolicy: "resume" | "new";
  retained: readonly { id: string; messageCount: number; updatedAtMs?: number }[];
  incompleteTurns: number;
  historyLimited: boolean;
}

export interface VoiceMetrics {
  rms: number;
  peak: number;
  speechProbability: number;
  playbackEnvelope: number;
}

export type StartupLifecycle =
  | "starting"
  | "scanning"
  | "waiting_for_model_choice"
  | "loading_model"
  | "unloading_model"
  | "blocked"
  | "ready_transition"
  | "dismissed";

export interface ProviderCatalogEntry {
  id: string;
  running: boolean;
  models: readonly string[];
  installedModels: readonly string[];
  detail: string;
  inventoryStatus?: string;
  startedBySam?: boolean;
  selectedModelLoadedBySam?: boolean;
}

export interface ProviderDiscoveryState {
  /** Core-confirmed unloaded outcome; presentation must not parse reason text. */
  modelUnloaded?: boolean;
  status: "unavailable" | "idle" | "scanning" | "available" | "empty" | "failed" | "stale";
  requestId?: string;
  reason?: string;
  retrying?: boolean;
}

export interface VoiceInputStatus {
  mode: "ordinary" | "push_to_talk";
  state:
    | "disabled"
    | "ordinary"
    | "armed"
    | "starting"
    | "capturing"
    | "finalizing"
    | "submitted"
    | "cancelled"
    | "failed"
    | "unavailable";
  sequence: number;
  gestureId?: string;
  reason?: string;
}

export interface HistoryRead {
  requestId: string;
  targetSessionId: string;
  runtimeId: string;
  revision: number;
  status: "pending" | "loaded" | "failed" | "stale";
  trail: readonly (string | null)[];
  position: number;
  page?: { entries: readonly TranscriptEntry[]; nextCursor: string | null; hasMore: boolean };
}
export interface UiState {
  samVersion?: string;
  samName?: string;
  samAuthor?: string;
  applicationStopped?: boolean;
  pendingUserMessageId?: string;
  pendingShutdownId?: string;
  provider?: string;
  model?: string;
  modelUnloadSupported?: boolean;
  pendingProvider?: string;
  pendingModel?: string;
  desiredProvider?: string;
  desiredModel?: string;
  selectionReason?: string;
  lastLocalControl?: {
    kind: "switch_inference" | "unload_inference" | "stop_speaking";
    outcome: "started" | "success" | "unavailable" | "ambiguous" | "blocked" | "invalid" | "failed";
    provider?: string;
    model?: string;
  };
  sttStatus?: string;
  recognitionLanguage?: string;
  voiceInputHealth?: { status: "healthy" | "degraded"; reason?: string; retrying: boolean };
  sttHealth?: { status: "healthy" | "degraded"; reason?: string; retrying: boolean };
  synthesisHealth?: { status: "healthy" | "degraded"; reason?: string; retrying: boolean };
  playbackHealth?: { status: "healthy" | "degraded"; reason?: string; retrying: boolean };
  ttsBackend?: string;
  ttsSelection?: string;
  speechLanguage?: { requested: string; detected?: string };
  cloudAllowed?: boolean;
  connection: ConnectionState;
  recentLifecycle?: ReadonlyArray<{
    type: string;
    at: number;
    turn?: string;
    generation?: string;
    command?: string;
    outcome?: string;
  }>;
  conversationalState: ConversationalState;
  priorConversationalState: ConversationalState;
  metrics: VoiceMetrics;
  provisionalTranscript: Omit<TranscriptEntry, "id" | "interrupted"> | null;
  transcript: readonly TranscriptEntry[];
  sessionId?: string;
  conversation?: ConversationState;
  historyRead?: HistoryRead;
  conversationSnapshotMs?: number;
  turnId?: string;
  generationId?: string;
  candidateTurnId?: string;
  /** Delivery lifetime is independent of model completion and tentative input. */
  playbackGenerationId?: string;
  retiredPlaybackGenerationIds?: readonly string[];
  retiredTurnIds: readonly string[];
  retiredGenerationIds: readonly string[];
  lastMonotonicByType: Readonly<Record<string, number>>;
  droppedVisualizationEvents: number;
  microphoneEnabled: boolean;
  interruptionPolicy?: "standard" | "explicit_only";
  voiceInput?: VoiceInputStatus;
  ttsOutputEnabled: boolean;
  capabilityAuthorityActive: boolean;
  capabilityAuthorityEpoch: number;
  consoleGitStatusPreview?: boolean;
  workspaceProposal?: import("../agency/state").WorkspaceModelProposal;
  capabilityAuthorityReason?: string;
  pendingCommandIds: readonly string[];
  latestToolActivity: ToolActivity | null;
  pendingToolApproval: ToolApprovalRequest | null;
  updateActivity: UpdateActivity | null;
  protocolError?: string;
  diagnosticReason?: string;
  startupLifecycle: StartupLifecycle;
  providerCatalog: readonly ProviderCatalogEntry[];
  providerDiscovery: ProviderDiscoveryState;
  visualSettings?: {
    quality: "auto" | "low" | "medium" | "high";
    deviceProfile: "auto" | "mobile_2020" | "low_power" | "desktop" | "high_end";
    intensity: number;
    motionIntensity: number;
    surfaceFlow: number;
    audioReactivity: number;
    particleDensity: number;
    reducedMotion: "system" | "on" | "off";
  };
  audioSettings?: { inputGain: number; outputGain: number };
  lifecycleSettings?: {
    modelOnExit: "keep" | "unload_if_sam_loaded";
    providerOnExit: "keep" | "stop_if_sam_started";
  };
}

export const INITIAL_UI_STATE: UiState = {
  connection: "offline",
  conversationalState: "OFFLINE",
  priorConversationalState: "IDLE",
  metrics: { rms: 0, peak: 0, speechProbability: 0, playbackEnvelope: 0 },
  provisionalTranscript: null,
  transcript: [],
  retiredTurnIds: [],
  retiredGenerationIds: [],
  lastMonotonicByType: {},
  droppedVisualizationEvents: 0,
  microphoneEnabled: true,
  ttsOutputEnabled: true,
  capabilityAuthorityActive: true,
  capabilityAuthorityEpoch: 0,
  pendingCommandIds: [],
  latestToolActivity: null,
  pendingToolApproval: null,
  updateActivity: null,
  startupLifecycle: "starting",
  providerCatalog: [],
  providerDiscovery: { status: "unavailable" },
};

export const isConversationalState = (value: unknown): value is ConversationalState =>
  typeof value === "string" && (CONVERSATIONAL_STATES as readonly string[]).includes(value);

export const isVisualizationEvent = (type: string): boolean =>
  type === "voice.level" || type === "tts.level";
