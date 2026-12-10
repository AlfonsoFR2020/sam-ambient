import type { PresencePhase } from "../presence";
import type { ProviderVisualPhase } from "../provider-lifecycle";
export type VisualForeground =
  | "idle"
  | "listening"
  | "transcribing"
  | "thinking"
  | "speaking"
  | "interrupted"
  | "resuming";

export interface AudioFeatures {
  readonly receivedMs: number;
  readonly envelope: number;
  readonly peak?: number;
  readonly transient?: number;
  readonly bands?: readonly [number, number, number];
  readonly shape?: readonly [number, number, number, number];
  readonly activity?: number;
  readonly confidence?: number;
}

export interface VisualInteraction {
  readonly presence?: { readonly phase: PresencePhase; readonly key: string };
  readonly providerLifecycle?: { readonly phase: ProviderVisualPhase; readonly key: string };
  readonly foreground: VisualForeground;
  readonly listening: boolean;
  readonly speaking: boolean;
  readonly floor: "none" | "user" | "sam" | "shared" | "holding" | "yielding";
  readonly acknowledgement: boolean;
  readonly userPause: boolean;
  readonly reasoning: boolean;
  readonly delegatedWork: boolean;
  readonly responseReady: boolean;
  readonly interruptSerial: number;
  readonly availability: "starting" | "ready" | "degraded" | "reconnecting" | "stopped";
}

export interface ExpressionHint {
  readonly source: "synthesis" | "interaction" | "semantic" | "prosody";
  readonly confidence: number;
  readonly warmth?: number;
  readonly energy?: number;
  readonly coherence?: number;
  readonly receivedMs: number;
  readonly ttlMs: number;
}

export interface VisualInputV1 {
  readonly version: 1;
  readonly streamKey: string;
  readonly sequence: number;
  readonly receivedMs: number;
  readonly audio: { readonly input?: AudioFeatures; readonly output?: AudioFeatures };
  readonly interaction: VisualInteraction;
  readonly expression?: ExpressionHint;
}

export type VisualQuality = "auto" | "low" | "medium" | "high";
export type DeviceProfile = "auto" | "mobile_2020" | "low_power" | "desktop" | "high_end";
export type VisualRendererPreference = "auto" | "webgl2" | "canvas2d";
export type ReducedMotionPreference = "system" | "on" | "off";

export interface LivingPreviewTuning {
  readonly lift: number;
  readonly translucency: number;
  readonly bulges: number;
  readonly atmosphere: number;
  readonly diffusion: number;
}

export const DEFAULT_LIVING_PREVIEW_TUNING: LivingPreviewTuning = Object.freeze({
  lift: 0.5,
  translucency: 0.5,
  bulges: 0.5,
  atmosphere: 0.62,
  diffusion: 0.56,
});

export interface VisualEngineSettings {
  /** Window-local experimental controls, independent of persisted settings. */
  readonly previewTuning?: LivingPreviewTuning;
  readonly strongSurfaceFlow?: boolean;
  readonly strongerParticles?: boolean;
  readonly enabled: boolean;
  readonly renderer: VisualRendererPreference;
  readonly quality: VisualQuality;
  readonly deviceProfile: DeviceProfile;
  readonly intensity: number;
  readonly motionIntensity: number;
  readonly surfaceFlow: number;
  readonly audioReactivity: number;
  readonly particleDensity: number;
  readonly glowIntensity: number;
  readonly reducedMotion: ReducedMotionPreference;
}

export const DEFAULT_VISUAL_ENGINE_SETTINGS: VisualEngineSettings = Object.freeze({
  enabled: true,
  renderer: "auto",
  quality: "auto",
  deviceProfile: "auto",
  intensity: 0.82,
  motionIntensity: 0.6,
  surfaceFlow: 0.6,
  audioReactivity: 0.7,
  particleDensity: 0.6,
  glowIntensity: 0.5,
  reducedMotion: "system",
});
