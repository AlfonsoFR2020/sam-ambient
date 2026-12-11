import { AmbientReactivity, type AmbientReactivityFrame } from "./ambient-reactivity";
import { MEMBRANE_FLEX_RATE } from "./membrane";
import type { RenderBudget } from "./quality";
import type { AudioFeatures, VisualEngineSettings, VisualForeground, VisualInputV1 } from "./types";

const TWO_PI = Math.PI * 2;
export const MAX_FRAME_DELTA_SECONDS = 0.05;
/** Independent material clock, scaled only by the owner's Surface Flow setting. */
export const SURFACE_FLOW = Object.freeze({
  phaseA: 0.14,
  phaseB: -0.09,
  shearA: 0.31,
  shearB: -0.27,
  shearAmplitudeA: 1.05,
  shearAmplitudeB: -0.78,
  pointerRate: 0.12,
  pointerEaseSeconds: 0.14,
  releaseEaseSeconds: 0.8,
});
const STRONG_FLOW_TRAVEL_HEADROOM = 0.85;
const STRONG_FLOW_SHEAR_GAIN = 1.4;
const PALETTE_EVOLUTION_RATE = 0.027;
const PALETTE_CONTRAST_RATE = 0.016;
// Independent cycles, in seconds at unit motion rate.
const MORPHOLOGY_PERIODS = [10.2, 13.2, 16.2] as const;

export interface StateTarget {
  readonly radius: number;
  readonly glow: number;
  readonly opening: number;
  readonly spin: number;
  readonly lift: number;
  readonly width: number;
  readonly coherence: number;
  readonly rim: number;
  readonly drift: number;
}

export const STATE_TARGETS: Readonly<Record<VisualForeground, StateTarget>> = Object.freeze({
  idle: {
    radius: 1,
    glow: 0.24,
    opening: 0.1,
    spin: 0.045,
    lift: 0.002,
    width: 1,
    coherence: 0.82,
    rim: 0.2,
    drift: 1,
  },
  listening: {
    radius: 1.0,
    glow: 0.34,
    opening: 0.78,
    spin: 0.055,
    lift: 0.015,
    width: 1.14,
    coherence: 0.58,
    rim: 0.4,
    drift: 1.08,
  },
  transcribing: {
    radius: 0.97,
    glow: 0.34,
    opening: 0.14,
    spin: 0.03,
    lift: 0.004,
    width: 0.98,
    coherence: 0.96,
    rim: 0.24,
    drift: 0.55,
  },
  thinking: {
    radius: 0.975,
    glow: 0.36,
    opening: 0.055,
    spin: 0.025,
    lift: 0,
    width: 1.06,
    coherence: 0.96,
    rim: 0.3,
    drift: -0.55,
  },
  speaking: {
    radius: 1.025,
    glow: 0.44,
    opening: 0.5,
    spin: 0.065,
    lift: 0.014,
    width: 1.2,
    coherence: 0.62,
    rim: 0.32,
    drift: 1.2,
  },
  interrupted: {
    radius: 0.94,
    glow: 0.26,
    opening: 0.12,
    spin: 0.02,
    lift: 0,
    width: 0.9,
    coherence: 1,
    rim: 0.14,
    drift: 0.08,
  },
  resuming: {
    radius: 1,
    glow: 0.34,
    opening: 0.32,
    spin: 0.052,
    lift: 0.006,
    width: 1.05,
    coherence: 0.76,
    rim: 0.24,
    drift: 0.82,
  },
});

export interface MotionFrame {
  foreground: VisualForeground;
  radius: number;
  glow: number;
  opening: number;
  spin: number;
  precession: number;
  breathPhase: number;
  ripplePhase: number;
  lightPhase: number;
  particlePhase: number;
  particleDriftPhase: number;
  reactivity: Readonly<AmbientReactivityFrame>;
  fieldPhase1: number;
  fieldPhase2: number;
  fieldTwist1: number;
  fieldTwist2: number;
  surfaceFlowRate: number;
  palettePhase: number;
  paletteContrastPhase: number;
  paletteBalance: number;
  paletteContrast: number;
  peelTravel: number;
  morphologyPhases: readonly [number, number, number];
  peelLift: number;
  peelWidth: number;
  peelEmission: number;
  peelCoherence: number;
  peelRephase: number;
  surfaceDeformation: number;
  surfaceRipple: number;
  highlight: number;
  rim: number;
  particleExcitation: number;
  inputEnvelope: number;
  outputEnvelope: number;
  envelope: number;
  interruption: number;
  providerExplore: number;
  providerLoading: number;
  providerSettling: number;
  providerReady: number;
  reasoningCue: number;
  receptiveCue: number;
  delegatedCue: number;
  warmth: number;
  reducedMotion: boolean;
}

const clamp = (value: number, minimum: number, maximum: number): number =>
  Math.min(maximum, Math.max(minimum, Number.isFinite(value) ? value : minimum));
const unit = (value: number): number => clamp(value, 0, 1);
const signed = (value: number | undefined): number =>
  value !== undefined && Number.isFinite(value) ? clamp(value, -1, 1) : 0;
const ease = (value: number): number => {
  const bounded = unit(value);
  return bounded * bounded * (3 - 2 * bounded);
};
const blend = (current: number, target: number, dt: number, tau: number): number =>
  current + (target - current) * (1 - Math.exp(-dt / tau));
const wrap = (value: number): number => {
  const wrapped = value % TWO_PI;
  return wrapped < 0 ? wrapped + TWO_PI : wrapped;
};

/** Preserve the established 0.6 default while giving the upper control range useful headroom. */
export const motionRateScale = (setting: number, headroom = 1.2): number => {
  const value = clamp(setting, 0, 1);
  if (value <= 0.6) return value;
  const upper = (value - 0.6) / 0.4;
  return value + headroom * upper * upper;
};

const live = (
  feature: AudioFeatures | undefined,
  now: number,
  value: number | undefined,
): number => {
  if (!feature || value === undefined || !Number.isFinite(value)) return 0;
  const age = Math.max(0, now - feature.receivedMs);
  if (age >= 1000) return 0;
  // The input adapter has already aged accepted samples. Keep a safety TTL for
  // direct producers, then leave visual attack/release to AmbientReactivity.
  return unit(value);
};

/** One continuous, mutable evaluator. The returned frame is reused on every call. */
export class MotionEvaluator {
  private lastMs?: number;
  private streamKey?: string;
  private lastInterruptSerial = 0;
  private initialized = false;
  private readonly ambientReactivity = new AmbientReactivity();
  private radius = 1;
  private glow = 0.24;
  private renderedGlow = 0.24;
  private opening = 0.1;
  private spinSpeed = 0.045;
  private lift = 0.002;
  private width = 1;
  private coherence = 0.82;
  private rim = 0.2;
  private drift = 1;
  private reducedTarget?: string;
  private reducedTransitionMs = 0;
  private startRadius = 1;
  private startGlow = 0.24;
  private startOpening = 0.1;
  private startSpinSpeed = 0.045;
  private startLift = 0.002;
  private startWidth = 1;
  private startCoherence = 0.82;
  private startRim = 0.2;
  private startDrift = 1;
  private interruption = 0;
  private providerExplore = 0;
  private providerLoading = 0;
  private providerSettling = 0;
  private presenceInitialized = false;
  private formation = 1;
  private presenceScale = 1;
  private providerReady = 0;
  private providerPhase?: string;
  private working = 0;
  private receptive = 0;
  private spinPhase: number;
  private precessionPhase: number;
  private breathPhase: number;
  private ripplePhase: number;
  private lightPhase: number;
  private particlePhase: number;
  private particleDriftPhase: number;
  private peelTravel: number;
  private readonly morphologyPhases: [number, number, number];
  private fieldPhase1: number;
  private fieldPhase2: number;
  private fieldTwistPhase1: number;
  private fieldTwistPhase2: number;
  private palettePhase: number;
  private paletteContrastPhase: number;
  private surfaceFlowGate = 1;
  private pointerHolding = false;
  private readonly frame: MotionFrame;

  constructor(seed = 0x5a17) {
    const phase = ((seed >>> 0) / 0x1_0000_0000) * TWO_PI;
    this.spinPhase = wrap(phase * 0.73);
    this.precessionPhase = wrap(phase * 1.19);
    this.breathPhase = wrap(phase * 1.61);
    this.ripplePhase = wrap(phase * 2.17);
    this.lightPhase = wrap(phase * 2.71);
    this.particlePhase = wrap(phase * 3.13);
    this.particleDriftPhase = wrap(phase * 1.37 + 0.7);
    this.peelTravel = wrap(phase * 0.41);
    this.morphologyPhases = [
      wrap(phase * 0.61 + TWO_PI * 0.2),
      wrap(phase * 1.13 + TWO_PI * 0.47),
      wrap(phase * 1.67 + TWO_PI * 0.74),
    ];
    this.fieldPhase1 = wrap(phase * 0.83);
    this.fieldPhase2 = wrap(phase * 1.37);
    // The default seed is small; offsets keep shear active from the first frame.
    this.fieldTwistPhase1 = wrap(phase * 1.91 + 0.32);
    this.fieldTwistPhase2 = wrap(phase * 2.43 + 2.1);
    this.palettePhase = wrap(phase * 2.83 + 0.4);
    this.paletteContrastPhase = wrap(phase * 1.57 + 1.1);
    this.frame = {
      foreground: "idle",
      radius: 1,
      glow: 0.24,
      opening: 0.1,
      spin: this.spinPhase,
      precession: this.precessionPhase,
      breathPhase: this.breathPhase,
      ripplePhase: this.ripplePhase,
      lightPhase: this.lightPhase,
      particlePhase: this.particlePhase,
      particleDriftPhase: this.particleDriftPhase,
      reactivity: this.ambientReactivity.current,
      fieldPhase1: this.fieldPhase1,
      fieldPhase2: this.fieldPhase2,
      fieldTwist1: SURFACE_FLOW.shearAmplitudeA * Math.sin(this.fieldTwistPhase1),
      fieldTwist2: SURFACE_FLOW.shearAmplitudeB * Math.sin(this.fieldTwistPhase2),
      surfaceFlowRate: 0,
      palettePhase: this.palettePhase,
      paletteContrastPhase: this.paletteContrastPhase,
      paletteBalance: 0.68 + 0.07 * Math.sin(this.palettePhase),
      paletteContrast: 1 + 0.14 * Math.sin(this.paletteContrastPhase),
      peelTravel: this.peelTravel,
      morphologyPhases: this.morphologyPhases,
      peelLift: 0.002,
      peelWidth: 1,
      peelEmission: 0.45,
      peelCoherence: 0.82,
      peelRephase: 0,
      surfaceDeformation: 0.008,
      surfaceRipple: 0,
      highlight: 0,
      rim: 0.2,
      particleExcitation: 0.15,
      inputEnvelope: 0,
      outputEnvelope: 0,
      envelope: 0,
      interruption: 0,
      providerExplore: 0,
      providerLoading: 0,
      providerSettling: 0,
      providerReady: 0,
      reasoningCue: 0,
      receptiveCue: 0,
      delegatedCue: 0,
      warmth: 0,
      reducedMotion: false,
    };
  }

  /** Drop wall-clock time while no surface is visible; spatial phase is not caught up. */
  pauseClock(): void {
    this.lastMs = undefined;
    // Resume from current evidence, never from energy held while hidden.
    this.ambientReactivity.reset();
    this.providerReady = 0;
    this.providerLoading = 0;
    this.providerSettling = 0;
    this.providerExplore = 0;
    this.working = 0;
    this.receptive = 0;
  }

  /** Read-only diagnostic view; the renderer still owns the single reused frame. */
  get currentFrame(): Readonly<MotionFrame> {
    return this.frame;
  }

  private get envelope(): number {
    return this.ambientReactivity.current.sustained;
  }

  private get peak(): number {
    return this.ambientReactivity.current.onset;
  }

  /** Pointer ownership slows material transport without resetting or banking phase. */
  setPointerHolding(holding: boolean): void {
    this.pointerHolding = holding;
  }

  evaluate(
    input: VisualInputV1,
    now: number,
    settings: VisualEngineSettings,
    _budget: RenderBudget,
    reducedMotion = settings.reducedMotion === "on",
  ): MotionFrame {
    const safeNow = Number.isFinite(now) ? now : (this.lastMs ?? 0);
    const rawDt = this.lastMs === undefined ? 0 : Math.max(0, (safeNow - this.lastMs) / 1000);
    const dt = Math.min(MAX_FRAME_DELTA_SECONDS, rawDt);
    this.lastMs = safeNow;
    const reduced = reducedMotion;
    const presencePhase = input.interaction.presence?.phase;
    if (!this.presenceInitialized && presencePhase) {
      this.presenceInitialized = true;
      this.formation = !reduced && presencePhase === "starting" ? 0.48 : 1;
    }
    this.formation = reduced ? 1 : Math.min(1, this.formation + dt / 0.9);
    const presenceTarget =
      presencePhase === "departing" || presencePhase === "retiring"
        ? 0.5
        : presencePhase === "unloaded"
          ? 0.83
          : presencePhase === "loading" || presencePhase === "unloading"
            ? 0.92
            : presencePhase === "failed" || presencePhase === "reconnecting"
              ? 0.9
              : 1;
    // A posture transition, independent of audio gain and all material clocks.
    this.presenceScale = reduced
      ? presenceTarget
      : blend(this.presenceScale, presenceTarget, dt, 0.22);
    const stationary =
      input.interaction.availability === "starting" ||
      input.interaction.availability === "reconnecting" ||
      input.interaction.availability === "stopped";
    const spatiallyFrozen = reduced || stationary;
    const targetForeground = stationary ? "idle" : input.interaction.foreground;
    const providerPhase = input.interaction.providerLifecycle?.phase;
    const newStream = input.streamKey !== this.streamKey;
    if (newStream || stationary) this.providerReady = 0;
    else if (providerPhase === "ready" && this.providerPhase && this.providerPhase !== "ready")
      this.providerReady = reduced ? 0 : 1;
    else this.providerReady *= Math.exp(-dt / 0.65);
    this.providerPhase = providerPhase;
    if (reduced) this.providerReady = 0;
    this.providerExplore = stationary
      ? 0
      : blend(
          this.providerExplore,
          providerPhase === "discovering" || providerPhase === "connecting" ? 0.45 : 0,
          dt,
          0.35,
        );
    this.providerLoading = stationary
      ? 0
      : blend(
          this.providerLoading,
          providerPhase === "loading" || providerPhase === "switching"
            ? 1
            : presencePhase === "preparing_speech"
              ? 0.45
              : 0,
          dt,
          0.35,
        );
    this.providerSettling = stationary
      ? 0
      : blend(this.providerSettling, providerPhase === "unloading" ? 1 : 0, dt, 0.35);
    const baseTarget = STATE_TARGETS[targetForeground];
    const providerPose = targetForeground === "idle" || targetForeground === "listening";
    const target =
      providerPose && (providerPhase === "loading" || providerPhase === "switching")
        ? {
            ...baseTarget,
            radius: 0.995,
            glow: 0.34,
            opening: 0.11,
            lift: 0.006,
            coherence: 0.94,
            drift: 0.7,
          }
        : providerPose && providerPhase === "unloading"
          ? {
              ...baseTarget,
              radius: 0.985,
              glow: 0.25,
              opening: 0.04,
              lift: 0,
              coherence: 1,
              drift: 0.2,
            }
          : baseTarget;
    const targetKey = `${targetForeground}:${providerPhase ?? "none"}`;
    const stateTau =
      input.interaction.foreground === "interrupted"
        ? 0.07
        : input.interaction.foreground === "transcribing"
          ? 0.16
          : 0.25;

    if (!this.initialized || (stationary && !reduced)) {
      this.radius = target.radius;
      this.glow = target.glow;
      this.opening = target.opening;
      this.spinSpeed = target.spin;
      this.lift = target.lift;
      this.width = target.width;
      this.coherence = target.coherence;
      this.rim = target.rim;
      this.drift = target.drift;
      this.initialized = true;
      this.reducedTarget = reduced ? targetKey : undefined;
    } else if (reduced) {
      if (this.reducedTarget !== targetKey) {
        this.reducedTarget = targetKey;
        this.reducedTransitionMs = safeNow;
        this.startRadius = this.radius;
        this.startGlow = this.glow;
        this.startOpening = this.opening;
        this.startSpinSpeed = this.spinSpeed;
        this.startLift = this.lift;
        this.startWidth = this.width;
        this.startCoherence = this.coherence;
        this.startRim = this.rim;
        this.startDrift = this.drift;
      }
      const progress = ease((safeNow - this.reducedTransitionMs) / 200);
      this.radius = this.startRadius + (target.radius - this.startRadius) * progress;
      this.glow = this.startGlow + (target.glow - this.startGlow) * progress;
      this.opening = this.startOpening + (target.opening - this.startOpening) * progress;
      this.spinSpeed = this.startSpinSpeed + (target.spin - this.startSpinSpeed) * progress;
      this.lift = this.startLift + (target.lift - this.startLift) * progress;
      this.width = this.startWidth + (target.width - this.startWidth) * progress;
      this.coherence = this.startCoherence + (target.coherence - this.startCoherence) * progress;
      this.rim = this.startRim + (target.rim - this.startRim) * progress;
      this.drift = this.startDrift + (target.drift - this.startDrift) * progress;
    } else {
      this.reducedTarget = undefined;
      this.radius = blend(this.radius, target.radius, dt, stateTau);
      this.glow = blend(this.glow, target.glow, dt, stateTau);
      this.opening = blend(this.opening, target.opening, dt, stateTau);
      this.spinSpeed = blend(this.spinSpeed, target.spin, dt, 0.25);
      this.lift = blend(this.lift, target.lift, dt, stateTau);
      this.width = blend(this.width, target.width, dt, stateTau);
      this.coherence = blend(this.coherence, target.coherence, dt, stateTau);
      this.rim = blend(this.rim, target.rim, dt, stateTau);
      this.drift = blend(this.drift, target.drift, dt, 0.25);
    }

    if (input.streamKey !== this.streamKey) {
      this.streamKey = input.streamKey;
      this.working = input.interaction.foreground === "thinking" ? 1 : 0;
      this.receptive = 0;
      this.lastInterruptSerial = input.interaction.interruptSerial;
      this.interruption =
        input.interaction.foreground === "interrupted" && input.interaction.interruptSerial > 0
          ? 1
          : 0;
      this.ambientReactivity.reset();
    } else if (input.interaction.interruptSerial > this.lastInterruptSerial) {
      this.interruption = 1;
      this.lastInterruptSerial = input.interaction.interruptSerial;
    } else if (dt > 0) this.interruption *= Math.exp(-dt / 0.12);
    if (stationary) this.interruption = 0;

    const inputEnvelope =
      !stationary && input.interaction.listening
        ? live(input.audio.input, safeNow, input.audio.input?.envelope) *
          (input.interaction.userPause ? 0.35 : 1)
        : 0;
    const outputEnvelope =
      !stationary && input.interaction.speaking
        ? live(input.audio.output, safeNow, input.audio.output?.envelope)
        : 0;
    const activity = live(input.audio.input, safeNow, input.audio.input?.activity);
    const actualPeak = input.interaction.listening
      ? Math.max(
          live(input.audio.input, safeNow, input.audio.input?.peak),
          live(input.audio.input, safeNow, input.audio.input?.transient),
        )
      : 0;
    this.ambientReactivity.update(
      inputEnvelope,
      outputEnvelope,
      actualPeak,
      settings.audioReactivity,
      dt,
      this.interruption > 0,
      spatiallyFrozen,
    );
    const { outputPulse, inputPresence } = this.ambientReactivity.current;
    const inputResponse = inputPresence;

    const workTarget = stationary
      ? 0
      : input.interaction.foreground === "thinking"
        ? 1
        : presencePhase === "preparing_speech"
          ? 0.4
          : input.interaction.foreground === "transcribing"
            ? 0.6
            : input.interaction.reasoning
              ? 0.025
              : 0;
    this.working = stationary ? 0 : blend(this.working, workTarget, dt, 0.2);
    const receptiveTarget = !stationary && input.interaction.listening ? 1 : 0;
    this.receptive = spatiallyFrozen
      ? receptiveTarget
      : blend(this.receptive, receptiveTarget, dt, 0.18);
    const motion = spatiallyFrozen ? 0 : motionRateScale(settings.motionIntensity);
    // The opt-in profile increases transport and the relative speed of the
    // local folds. Keep phase accumulators continuous when switching profiles.
    const travelGain = settings.strongSurfaceFlow
      ? 1 + STRONG_FLOW_TRAVEL_HEADROOM * clamp(settings.surfaceFlow, 0, 1)
      : 1;
    const flow = spatiallyFrozen
      ? 0
      : motionRateScale(settings.surfaceFlow, 1.6) *
        travelGain *
        (1 + 0.3 * this.working + 0.15 * this.providerLoading);
    const flowTarget = this.pointerHolding ? SURFACE_FLOW.pointerRate : 1;
    const flowTau = this.pointerHolding
      ? SURFACE_FLOW.pointerEaseSeconds
      : SURFACE_FLOW.releaseEaseSeconds;
    const flowResponse = 1 - Math.exp(-dt / flowTau);
    const surfaceFlowDelta =
      flow * (flowTarget * dt + (this.surfaceFlowGate - flowTarget) * flowTau * flowResponse);
    this.surfaceFlowGate += (flowTarget - this.surfaceFlowGate) * flowResponse;
    const surfaceFlowRate = flow * this.surfaceFlowGate;
    if (dt > 0 && flow > 0) {
      const shearDelta =
        surfaceFlowDelta * (settings.strongSurfaceFlow ? STRONG_FLOW_SHEAR_GAIN : 1);
      this.fieldPhase1 = wrap(this.fieldPhase1 + SURFACE_FLOW.phaseA * surfaceFlowDelta);
      this.fieldPhase2 = wrap(this.fieldPhase2 + SURFACE_FLOW.phaseB * surfaceFlowDelta);
      this.fieldTwistPhase1 = wrap(this.fieldTwistPhase1 + SURFACE_FLOW.shearA * shearDelta);
      this.fieldTwistPhase2 = wrap(this.fieldTwistPhase2 + SURFACE_FLOW.shearB * shearDelta);
    }
    if (dt > 0 && motion > 0) {
      const speedInfluence = 1 + Math.min(0.35, this.envelope * 0.3);
      this.spinPhase = wrap(this.spinPhase + this.spinSpeed * motion * dt);
      this.precessionPhase = wrap(this.precessionPhase + 0.018 * motion * dt);
      this.breathPhase = wrap(this.breathPhase + (TWO_PI / 8.17) * motion * dt);
      this.ripplePhase = wrap(this.ripplePhase + (0.31 + this.envelope * 0.21) * motion * dt);
      this.lightPhase = wrap(this.lightPhase + 0.086 * speedInfluence * motion * dt);
      this.particlePhase = wrap(
        this.particlePhase +
          0.18 * (1 + this.ambientReactivity.current.particleDrift) * motion * dt,
      );
      this.particleDriftPhase = wrap(this.particleDriftPhase + 0.051 * motion * dt);
      this.palettePhase = wrap(this.palettePhase + PALETTE_EVOLUTION_RATE * motion * dt);
      this.paletteContrastPhase = wrap(
        this.paletteContrastPhase + PALETTE_CONTRAST_RATE * motion * dt,
      );
      const holding = input.interaction.floor === "holding" ? 0.86 : 1;
      this.peelTravel = wrap(
        this.peelTravel + MEMBRANE_FLEX_RATE * this.drift * holding * speedInfluence * motion * dt,
      );
      for (let i = 0; i < MORPHOLOGY_PERIODS.length; i++) {
        this.morphologyPhases[i] = wrap(
          this.morphologyPhases[i] + (TWO_PI * motion * dt) / MORPHOLOGY_PERIODS[i],
        );
      }
    }

    const listeningOpening = input.interaction.listening
      ? inputResponse * 0.26 * (0.45 + activity * 0.55)
      : 0;
    const speakingLift = input.interaction.speaking ? outputPulse * 0.055 : 0;
    const inputLift = input.interaction.listening ? inputResponse * 0.045 : 0;
    const acknowledgement = !stationary && input.interaction.acknowledgement ? 0.025 : 0;
    const yielding = !stationary && input.interaction.floor === "yielding" ? 0.08 : 0;
    const reasoningCue = this.working;
    const delegatedCue = !stationary && input.interaction.delegatedWork ? 0.04 : 0;
    const expressionAge = input.expression ? safeNow - input.expression.receivedMs : Infinity;
    const expressionWeight =
      !stationary &&
      input.expression &&
      Number.isFinite(expressionAge) &&
      expressionAge >= 0 &&
      expressionAge <= Math.min(2000, Math.max(0, input.expression.ttlMs))
        ? unit(input.expression.confidence)
        : 0;
    const expressionEnergy = expressionWeight * signed(input.expression?.energy);
    const expressionCoherence = expressionWeight * signed(input.expression?.coherence);
    const expressionWarmth = expressionWeight * signed(input.expression?.warmth);
    const breath = spatiallyFrozen ? 0 : 0.014 * Math.sin(this.breathPhase);
    const contraction = this.interruption * 0.018;

    this.frame.foreground = input.interaction.foreground;
    this.frame.radius =
      clamp(
        this.radius + breath + outputPulse * 0.14 - inputPresence * 0.035 - contraction,
        0.92,
        1.18,
      ) *
      this.formation *
      this.presenceScale;
    const availabilityScale =
      input.interaction.availability === "stopped" ? 0.45 : stationary ? 0.65 : 1;
    const desiredGlow = clamp(
      (this.glow +
        outputPulse * 0.36 +
        inputPresence * 0.055 +
        this.peak * 0.1 +
        reasoningCue * 0.08 +
        this.providerReady * 0.07 +
        delegatedCue +
        expressionEnergy * 0.025) *
        settings.intensity *
        availabilityScale,
      0.12,
      0.9,
    );
    if (rawDt === 0 || spatiallyFrozen) this.renderedGlow = desiredGlow;
    else
      this.renderedGlow = blend(
        this.renderedGlow,
        desiredGlow,
        dt,
        desiredGlow > this.renderedGlow ? 0.045 : 0.12,
      );
    this.frame.glow = this.renderedGlow;
    this.frame.opening = unit(this.opening + listeningOpening + yielding + acknowledgement);
    this.frame.spin = this.spinPhase;
    this.frame.precession = this.precessionPhase;
    this.frame.breathPhase = this.breathPhase;
    this.frame.ripplePhase = this.ripplePhase;
    this.frame.lightPhase = this.lightPhase;
    this.frame.particlePhase = this.particlePhase;
    this.frame.particleDriftPhase = this.particleDriftPhase;
    this.frame.fieldPhase1 = this.fieldPhase1;
    this.frame.fieldPhase2 = this.fieldPhase2;
    this.frame.fieldTwist1 = SURFACE_FLOW.shearAmplitudeA * Math.sin(this.fieldTwistPhase1);
    this.frame.fieldTwist2 = SURFACE_FLOW.shearAmplitudeB * Math.sin(this.fieldTwistPhase2);
    this.frame.surfaceFlowRate = surfaceFlowRate;
    this.frame.palettePhase = this.palettePhase;
    this.frame.paletteContrastPhase = this.paletteContrastPhase;
    this.frame.paletteBalance = 0.68 + 0.07 * Math.sin(this.palettePhase);
    this.frame.paletteContrast = 1 + 0.14 * Math.sin(this.paletteContrastPhase);
    this.frame.peelTravel = this.peelTravel;
    this.frame.peelLift = clamp(
      this.lift + speakingLift + inputLift - this.interruption * 0.006,
      0,
      0.075,
    );
    this.frame.peelWidth = clamp(this.width + this.envelope * 0.2, 0.86, 1.35);
    this.frame.peelEmission = clamp(
      0.34 + this.frame.glow * 0.62 + this.envelope * 0.16,
      0.3,
      0.82,
    );
    this.frame.peelCoherence = unit(
      this.coherence +
        (!stationary && input.interaction.responseReady ? 0.08 : 0) +
        this.interruption * 0.08 +
        expressionCoherence * 0.08,
    );
    this.frame.peelRephase = clamp(this.interruption * 0.12, 0, 0.12);
    this.frame.surfaceDeformation = spatiallyFrozen
      ? 0
      : clamp(0.008 + this.envelope * 0.014 + this.peak * 0.004, 0, 0.026);
    this.frame.surfaceRipple = spatiallyFrozen
      ? 0
      : clamp(this.envelope * 0.018 + this.peak * 0.004, 0, 0.022);
    this.frame.highlight = spatiallyFrozen
      ? 0
      : clamp(this.peak * 0.08 + outputPulse * 0.28, 0, 0.3);
    this.frame.rim = clamp(this.rim + inputResponse * 0.2, 0.12, 0.58);
    this.frame.particleExcitation = spatiallyFrozen
      ? 0
      : unit(0.15 + this.envelope * 0.6 + inputResponse * 0.12);
    this.frame.inputEnvelope = inputEnvelope;
    this.frame.outputEnvelope = outputEnvelope;
    this.frame.envelope = this.envelope;
    this.frame.interruption = this.interruption;
    this.frame.providerExplore = this.providerExplore;
    this.frame.providerLoading = this.providerLoading;
    this.frame.providerSettling = this.providerSettling;
    this.frame.providerReady = this.providerReady;
    this.frame.reasoningCue = reasoningCue;
    this.frame.receptiveCue = this.receptive;
    this.frame.delegatedCue = delegatedCue;
    this.frame.warmth = expressionWarmth;
    this.frame.reducedMotion = reduced;
    return this.frame;
  }
}
