import { describe, expect, it } from "vitest";
import {
  MAX_FRAME_DELTA_SECONDS,
  MotionEvaluator,
  motionRateScale,
  STATE_TARGETS,
  SURFACE_FLOW,
} from "../src/visual-engine/motion";
import { RENDER_BUDGETS } from "../src/visual-engine/quality";
import {
  DEFAULT_VISUAL_ENGINE_SETTINGS,
  type VisualForeground,
  type VisualInputV1,
} from "../src/visual-engine/types";

const visualInput = (
  foreground: VisualForeground,
  overrides: Partial<VisualInputV1> = {},
): VisualInputV1 => ({
  version: 1,
  streamKey: "runtime",
  sequence: 1,
  receivedMs: 0,
  audio: {},
  interaction: {
    foreground,
    listening: foreground === "listening",
    speaking: foreground === "speaking" || foreground === "resuming",
    floor: foreground === "speaking" ? "sam" : foreground === "listening" ? "user" : "none",
    acknowledgement: false,
    userPause: false,
    reasoning: foreground === "thinking",
    delegatedWork: false,
    responseReady: false,
    interruptSerial: foreground === "interrupted" ? 1 : 0,
    availability: "ready",
  },
  ...overrides,
});

const evaluateTwice = (input: VisualInputV1, seed = 12) => {
  const evaluator = new MotionEvaluator(seed);
  evaluator.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
  return evaluator.evaluate(input, 80, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
};

describe("continuous Visual Engine motion", () => {
  it("Surface Flow pauses material transport independently from body motion and light", () => {
    const input = visualInput("idle");
    const frozen = new MotionEvaluator(42);
    const flowing = new MotionEvaluator(42);
    const slow = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, surfaceFlow: 0 };
    const fast = { ...slow, surfaceFlow: 1 };
    const first = { ...frozen.evaluate(input, 0, slow, RENDER_BUDGETS.high) };
    flowing.evaluate(input, 0, fast, RENDER_BUDGETS.high);
    for (let ms = 50; ms <= 500; ms += 50) {
      frozen.evaluate(input, ms, slow, RENDER_BUDGETS.high);
      flowing.evaluate(input, ms, fast, RENDER_BUDGETS.high);
    }
    const a = frozen.evaluate(input, 500, slow, RENDER_BUDGETS.high);
    const b = flowing.evaluate(input, 500, fast, RENDER_BUDGETS.high);
    expect(a.fieldPhase1).toBe(first.fieldPhase1);
    expect(b.fieldPhase1).not.toBe(first.fieldPhase1);
    expect(a.spin).toBe(b.spin);
    expect(a.spin).not.toBe(first.spin);
    expect(a.breathPhase).toBe(b.breathPhase);
    expect(a.lightPhase).toBe(b.lightPhase);
    expect(a.paletteBalance).toBe(b.paletteBalance);
    expect(a.paletteContrast).toBe(b.paletteContrast);
  });

  it("can strengthen only the material clocks without jumping when the profile changes", () => {
    const input = visualInput("idle");
    const budget = RENDER_BUDGETS.high;
    const settings = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, surfaceFlow: 0.6 };
    const strong = { ...settings, strongSurfaceFlow: true };
    const base = new MotionEvaluator(42);
    const experiment = new MotionEvaluator(42);
    const initial = { ...base.evaluate(input, 0, settings, budget) };
    expect(experiment.evaluate(input, 0, strong, budget)).toEqual({
      ...initial,
      surfaceFlowRate: expect.closeTo(initial.surfaceFlowRate * 1.51),
    });
    const normal = base.evaluate(input, 25, settings, budget);
    const boosted = { ...experiment.evaluate(input, 25, strong, budget) };
    expect(boosted.fieldPhase1 - initial.fieldPhase1).toBeCloseTo(
      (normal.fieldPhase1 - initial.fieldPhase1) * 1.51,
    );
    expect(boosted.fieldTwist1).not.toBe(normal.fieldTwist1);
    expect(boosted.spin).toBe(normal.spin);
    expect(boosted.breathPhase).toBe(normal.breathPhase);
    expect(boosted.paletteBalance).toBe(normal.paletteBalance);
    expect(boosted.paletteContrast).toBe(normal.paletteContrast);
    expect(boosted.particlePhase).toBe(normal.particlePhase);
    expect(experiment.evaluate(input, 25, settings, budget)).toEqual({
      ...boosted,
      surfaceFlowRate: normal.surfaceFlowRate,
    });
    const stopped = experiment.evaluate(input, 50, { ...strong, surfaceFlow: 0 }, budget);
    expect(stopped.fieldPhase1).toBe(boosted.fieldPhase1);
    expect(stopped.fieldTwist1).toBe(boosted.fieldTwist1);
    const reduced = experiment.evaluate(input, 75, { ...strong, reducedMotion: "on" }, budget);
    expect(reduced.fieldPhase1).toBe(boosted.fieldPhase1);
    expect(reduced.fieldTwist1).toBe(boosted.fieldTwist1);
  });

  it("defines distinct state targets without separate clips", () => {
    expect(STATE_TARGETS.listening.opening).toBeGreaterThan(STATE_TARGETS.idle.opening);
    expect(STATE_TARGETS.thinking.opening).toBeLessThan(STATE_TARGETS.idle.opening);
    expect(STATE_TARGETS.speaking.glow).toBeGreaterThan(STATE_TARGETS.listening.glow);
    expect(STATE_TARGETS.interrupted.radius).toBeLessThan(STATE_TARGETS.thinking.radius);
    expect(STATE_TARGETS.thinking.drift).toBeLessThan(0);
  });

  it("smooths target changes while oscillator phases continue", () => {
    const evaluator = new MotionEvaluator(30);
    const idle = visualInput("idle");
    evaluator.evaluate(idle, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    const initialSpin = evaluator.evaluate(
      idle,
      80,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    ).spin;
    const frame = evaluator.evaluate(
      visualInput("listening"),
      160,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    expect(frame.opening).toBeGreaterThan(STATE_TARGETS.idle.opening);
    expect(frame.opening).toBeLessThan(STATE_TARGETS.listening.opening);
    expect(frame.spin).toBeGreaterThan(initialSpin);
  });

  it("keeps zero-audio idle alive and deterministic", () => {
    const first = new MotionEvaluator(42);
    const second = new MotionEvaluator(42);
    const input = visualInput("idle");
    first.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    second.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    const a = first.evaluate(input, 80, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    const b = second.evaluate(input, 80, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    expect(a.spin).toBe(b.spin);
    expect(a.breathPhase).toBe(b.breathPhase);
    expect(a.envelope).toBe(0);
    expect(a.spin).not.toBe(0);
    expect(a.surfaceDeformation).toBeGreaterThan(0);
  });

  it("wires motion intensity to autonomous rotation speed", () => {
    const stopped = new MotionEvaluator(42);
    const moving = new MotionEvaluator(42);
    const input = visualInput("idle");
    const stoppedSettings = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, motionIntensity: 0 };
    const movingSettings = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, motionIntensity: 1 };
    const initialSpin = stopped.evaluate(input, 0, stoppedSettings, RENDER_BUDGETS.low).spin;
    moving.evaluate(input, 0, movingSettings, RENDER_BUDGETS.low);
    const stoppedFrame = stopped.evaluate(input, 80, stoppedSettings, RENDER_BUDGETS.low);
    const movingFrame = moving.evaluate(input, 80, movingSettings, RENDER_BUDGETS.low);
    expect(stoppedFrame.spin).toBe(initialSpin);
    expect(movingFrame.spin).toBeGreaterThan(initialSpin);
  });

  it("keeps the established default speed and expands the upper range smoothly", () => {
    expect(motionRateScale(0)).toBe(0);
    expect(motionRateScale(0.6)).toBeCloseTo(0.6);
    expect(motionRateScale(0.8)).toBeGreaterThan(0.8);
    expect(motionRateScale(1)).toBeCloseTo(2.2);
    expect(motionRateScale(0.59)).toBeLessThan(motionRateScale(0.61));
  });

  it("audio reactivity changes live response but not silent idle motion", () => {
    const quiet = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, audioReactivity: 0 };
    const reactive = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, audioReactivity: 1 };
    const input = {
      ...visualInput("speaking"),
      audio: { output: { receivedMs: 0, envelope: 0.9 } },
    };
    const a = new MotionEvaluator(42);
    const b = new MotionEvaluator(42);
    a.evaluate(input, 0, quiet, RENDER_BUDGETS.low);
    b.evaluate(input, 0, reactive, RENDER_BUDGETS.low);
    expect(a.evaluate(input, 50, quiet, RENDER_BUDGETS.low).envelope).toBe(0);
    expect(b.evaluate(input, 50, reactive, RENDER_BUDGETS.low).envelope).toBeGreaterThan(0);
  });

  it("perturbs particles without coupling surface, palette, or orientation clocks", () => {
    const silent = new MotionEvaluator(42);
    const stimulated = new MotionEvaluator(42);
    const baseline = visualInput("speaking");
    const active = visualInput("speaking", {
      audio: { output: { receivedMs: 0, envelope: 0.8 } },
    });
    silent.evaluate(baseline, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    stimulated.evaluate(active, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    for (let time = 50; time <= 500; time += 50) {
      silent.evaluate(baseline, time, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
      stimulated.evaluate(active, time, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    }
    expect(silent.currentFrame.reactivity.particleSpread).toBe(0);
    expect(stimulated.currentFrame.reactivity.particleSpread).toBeGreaterThan(0);
    expect(stimulated.currentFrame.particlePhase).toBeGreaterThan(
      silent.currentFrame.particlePhase,
    );
    expect(stimulated.currentFrame.fieldPhase1).toBe(silent.currentFrame.fieldPhase1);
    expect(stimulated.currentFrame.paletteBalance).toBe(silent.currentFrame.paletteBalance);
    expect(stimulated.currentFrame.paletteContrast).toBe(silent.currentFrame.paletteContrast);
    expect(stimulated.currentFrame.spin).toBe(silent.currentFrame.spin);
    expect(stimulated.currentFrame.particleDriftPhase).toBe(silent.currentFrame.particleDriftPhase);
  });

  it("drops stale visual energy across suspension without advancing autonomous phases", () => {
    const evaluator = new MotionEvaluator(42);
    const active = visualInput("speaking", {
      audio: { output: { receivedMs: 0, envelope: 1 } },
    });
    evaluator.evaluate(active, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    evaluator.evaluate(active, 50, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    expect(evaluator.currentFrame.reactivity.sustained).toBeGreaterThan(0);
    const before = evaluator.currentFrame.particlePhase;
    evaluator.pauseClock();
    const resumed = evaluator.evaluate(
      active,
      5_000,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    expect(resumed.reactivity.sustained).toBe(0);
    expect(resumed.reactivity.particleSpread).toBe(0);
    expect(resumed.particlePhase).toBe(before);
  });

  it("advects broad field phases visibly over ten seconds without requiring audio", () => {
    const evaluator = new MotionEvaluator(42);
    const input = visualInput("idle");
    const initial = evaluator.evaluate(
      input,
      0,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    const start = initial.fieldPhase1;
    const start2 = initial.fieldPhase2;
    let frame = initial;
    for (let time = 50; time <= 10_000; time += 50)
      frame = evaluator.evaluate(input, time, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    expect(frame.fieldPhase1 - start).toBeGreaterThan(0.7);
    expect(frame.fieldPhase1 - start).toBeLessThan(1);
    expect(frame.fieldPhase2).not.toBe(start2);
  });

  it("slows material transport under a pointer and eases back without a phase jump", () => {
    const input = visualInput("idle");
    const held = new MotionEvaluator(0x5a17);
    const free = new MotionEvaluator(0x5a17);
    held.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    free.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    const start = held.currentFrame.fieldPhase1;
    const initialSpin = held.currentFrame.spin;
    held.setPointerHolding(true);
    expect(held.currentFrame.fieldPhase1).toBe(start);
    for (let time = 50; time <= 2_000; time += 50) {
      held.evaluate(input, time, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
      free.evaluate(input, time, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    }
    const heldPhase = held.currentFrame.fieldPhase1;
    expect(heldPhase - start).toBeGreaterThan(0);
    expect(heldPhase - start).toBeLessThan((free.currentFrame.fieldPhase1 - start) * 0.4);
    expect(held.currentFrame.spin).toBeCloseTo(free.currentFrame.spin);
    expect(held.currentFrame.spin).toBeGreaterThan(initialSpin);
    expect(held.currentFrame.surfaceFlowRate).toBeCloseTo(0.6 * SURFACE_FLOW.pointerRate, 3);
    held.setPointerHolding(false);
    expect(held.currentFrame.fieldPhase1).toBe(heldPhase);
    for (let time = 2_050; time <= 4_000; time += 50)
      held.evaluate(input, time, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    expect(held.currentFrame.fieldPhase1).toBeGreaterThan(heldPhase);
    expect(held.currentFrame.surfaceFlowRate).toBeGreaterThan(0.5);
    expect(held.currentFrame.surfaceFlowRate).toBeLessThanOrEqual(0.6);
  });

  it("integrates pointer flow by elapsed time across 20 and 60 FPS schedules", () => {
    const input = visualInput("idle");
    const slow = new MotionEvaluator(0x5a17);
    const fast = new MotionEvaluator(0x5a17);
    slow.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    fast.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    slow.setPointerHolding(true);
    fast.setPointerHolding(true);
    for (let frame = 1; frame <= 60; frame++)
      slow.evaluate(input, frame * 50, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    for (let frame = 1; frame <= 180; frame++)
      fast.evaluate(input, frame * (1000 / 60), DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    expect(slow.currentFrame.fieldPhase1).toBeCloseTo(fast.currentFrame.fieldPhase1, 6);
    expect(slow.currentFrame.fieldPhase2).toBeCloseTo(fast.currentFrame.fieldPhase2, 6);
    expect(slow.currentFrame.fieldTwist1).toBeCloseTo(fast.currentFrame.fieldTwist1, 6);
    expect(slow.currentFrame.particlePhase).toBeCloseTo(fast.currentFrame.particlePhase, 6);
    expect(slow.currentFrame.particleDriftPhase).toBeCloseTo(
      fast.currentFrame.particleDriftPhase,
      6,
    );
    expect(slow.currentFrame.paletteBalance).toBeCloseTo(fast.currentFrame.paletteBalance, 6);
    expect(slow.currentFrame.paletteContrast).toBeCloseTo(fast.currentFrame.paletteContrast, 6);
  });

  it("evolves palette balance on its own slow clock while keeping it bounded", () => {
    const evaluator = new MotionEvaluator(0x5a17);
    const input = visualInput("idle");
    evaluator.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    const start = evaluator.currentFrame.paletteBalance;
    const initialContrast = evaluator.currentFrame.paletteContrast;
    evaluator.setPointerHolding(true);
    for (let time = 50; time <= 60_000; time += 50)
      evaluator.evaluate(input, time, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    expect(evaluator.currentFrame.paletteBalance).not.toBeCloseTo(start, 3);
    expect(evaluator.currentFrame.paletteBalance).toBeGreaterThanOrEqual(0.61);
    expect(evaluator.currentFrame.paletteBalance).toBeLessThanOrEqual(0.75);
    expect(evaluator.currentFrame.paletteContrast).not.toBeCloseTo(initialContrast, 3);
    expect(evaluator.currentFrame.paletteContrast).toBeGreaterThanOrEqual(0.86);
    expect(evaluator.currentFrame.paletteContrast).toBeLessThanOrEqual(1.14);
    expect(evaluator.currentFrame.surfaceFlowRate).toBeLessThan(0.1);
  });

  it("caps integration at 50 ms after a stall", () => {
    const input = visualInput("idle");
    const capped = new MotionEvaluator(42);
    const stalled = new MotionEvaluator(42);
    capped.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    stalled.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    const expected = capped.evaluate(
      input,
      MAX_FRAME_DELTA_SECONDS * 1000,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    const actual = stalled.evaluate(
      input,
      5_000,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    expect(actual.spin).toBeCloseTo(expected.spin, 8);
    expect(actual.peelTravel).toBeCloseTo(expected.peelTravel, 8);
    expect(actual.fieldPhase1).toBeCloseTo(expected.fieldPhase1, 8);
    expect(actual.fieldTwist2).toBeCloseTo(expected.fieldTwist2, 8);
  });

  it("keeps seeded field phases bounded and deterministic across long running wraps", () => {
    const input = visualInput("idle");
    const moving = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, motionIntensity: 1 };
    const first = new MotionEvaluator(42);
    const second = new MotionEvaluator(42);
    let wrapped = false;
    let previous = first.evaluate(input, 0, moving, RENDER_BUDGETS.low).fieldPhase1;
    second.evaluate(input, 0, moving, RENDER_BUDGETS.low);
    for (let step = 1; step <= 5_000; step++) {
      const now = step * 50;
      const a = first.evaluate(input, now, moving, RENDER_BUDGETS.low);
      const b = second.evaluate(input, now, moving, RENDER_BUDGETS.low);
      wrapped ||= a.fieldPhase1 < previous;
      previous = a.fieldPhase1;
      expect(a.fieldPhase1).toBe(b.fieldPhase1);
      expect(a.fieldPhase2).toBe(b.fieldPhase2);
      expect(a.fieldTwist1).toBe(b.fieldTwist1);
      expect(a.fieldTwist2).toBe(b.fieldTwist2);
      expect(a.paletteBalance).toBe(b.paletteBalance);
      expect(a.paletteContrast).toBe(b.paletteContrast);
      expect(a.surfaceFlowRate).toBe(b.surfaceFlowRate);
    }
    const frame = first.evaluate(input, 250_050, moving, RENDER_BUDGETS.low);
    expect(wrapped).toBe(true);
    expect(frame.fieldPhase1).toBeGreaterThanOrEqual(0);
    expect(frame.fieldPhase1).toBeLessThan(2 * Math.PI);
    expect(frame.fieldPhase2).toBeGreaterThanOrEqual(0);
    expect(frame.fieldPhase2).toBeLessThan(2 * Math.PI);
    expect(Math.abs(frame.fieldTwist1)).toBeLessThanOrEqual(SURFACE_FLOW.shearAmplitudeA);
    expect(Math.abs(frame.fieldTwist2)).toBeLessThanOrEqual(-SURFACE_FLOW.shearAmplitudeB);
  });

  it("freezes field phase during hidden and reduced-motion intervals", () => {
    const input = visualInput("idle");
    const evaluator = new MotionEvaluator(17);
    evaluator.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    const before = evaluator.evaluate(
      input,
      50,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    const phase = [before.fieldPhase1, before.fieldPhase2, before.fieldTwist1, before.fieldTwist2];
    evaluator.pauseClock();
    const resumed = evaluator.evaluate(
      input,
      50_000,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    expect([
      resumed.fieldPhase1,
      resumed.fieldPhase2,
      resumed.fieldTwist1,
      resumed.fieldTwist2,
    ]).toEqual(phase);
    const reduced = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, reducedMotion: "on" as const };
    const still = evaluator.evaluate(input, 100_000, reduced, RENDER_BUDGETS.low);
    expect([still.fieldPhase1, still.fieldPhase2, still.fieldTwist1, still.fieldTwist2]).toEqual(
      phase,
    );
  });

  it("holds startup, reconnecting, and stopped inputs as dim stationary idle forms", () => {
    const evaluator = new MotionEvaluator(42);
    const unavailable = (availability: "starting" | "reconnecting" | "stopped") => {
      const speaking = visualInput("speaking");
      return {
        ...speaking,
        audio: { output: { receivedMs: 0, envelope: 1 } },
        interaction: { ...speaking.interaction, availability },
      };
    };
    const starting = evaluator.evaluate(
      unavailable("starting"),
      0,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    const spin = starting.spin;
    expect(starting.opening).toBe(STATE_TARGETS.idle.opening);
    expect(starting.outputEnvelope).toBe(0);
    expect(starting.glow).toBeLessThan(STATE_TARGETS.idle.glow);
    const reconnecting = evaluator.evaluate(
      unavailable("reconnecting"),
      1_000,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    const reconnectingGlow = reconnecting.glow;
    expect(reconnecting.spin).toBe(spin);
    const stopped = evaluator.evaluate(
      unavailable("stopped"),
      2_000,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    expect(stopped.spin).toBe(spin);
    expect(stopped.glow).toBeLessThan(reconnectingGlow);
    expect(stopped.particleExcitation).toBe(0);
  });

  it("bounds maximum audio response and uses output as the strongest channel", () => {
    const frame = evaluateTwice({
      ...visualInput("speaking"),
      audio: { output: { receivedMs: 0, envelope: 1 } },
    });
    expect(frame.radius).toBeGreaterThan(STATE_TARGETS.speaking.radius);
    expect(frame.radius).toBeLessThanOrEqual(1.18);
    expect(frame.glow).toBeLessThanOrEqual(0.9);
    expect(frame.surfaceDeformation).toBeLessThanOrEqual(0.026);
    expect(frame.surfaceRipple).toBeLessThanOrEqual(0.022);
    expect(frame.highlight).toBeLessThanOrEqual(0.3);
    expect(frame.peelLift).toBeLessThanOrEqual(0.075);
    expect(frame.peelWidth).toBeLessThanOrEqual(1.35);
  });

  it("makes measured output pulse the strong expansion and input a receptive tension", () => {
    const settings = DEFAULT_VISUAL_ENGINE_SETTINGS;
    const render = (output: number, input: number, amount = settings.audioReactivity) => {
      const evaluator = new MotionEvaluator(12);
      const interaction = visualInput("speaking").interaction;
      for (let time = 0; time <= 300; time += 20)
        evaluator.evaluate(
          visualInput("speaking", {
            audio: {
              output: { receivedMs: time, envelope: output },
              input: { receivedMs: time, envelope: input, peak: input },
            },
            interaction: { ...interaction, listening: input > 0 },
          }),
          time,
          { ...settings, audioReactivity: amount },
          RENDER_BUDGETS.high,
        );
      const frame = evaluator.currentFrame;
      return {
        radius: frame.radius,
        glow: frame.glow,
        highlight: frame.highlight,
        outputPulse: frame.reactivity.outputPulse,
        inputPresence: frame.reactivity.inputPresence,
        spin: frame.spin,
      };
    };
    const silent = render(0, 0);
    const speaking = render(0.35, 0);
    const emphasized = render(0.8, 0);
    const listening = render(0, 0.35);
    const muted = render(0.8, 0.35, 0);
    expect(speaking.radius - silent.radius).toBeGreaterThan(0.025);
    expect(speaking.glow - silent.glow).toBeGreaterThan(0.08);
    expect(emphasized.radius).toBeGreaterThan(speaking.radius);
    expect(emphasized.highlight).toBeGreaterThan(speaking.highlight);
    expect(listening.radius).toBeLessThan(silent.radius);
    expect(listening.inputPresence).toBeGreaterThan(0);
    expect(listening.outputPulse).toBe(0);
    expect(muted.radius).toBeCloseTo(silent.radius, 8);
    expect(muted.glow).toBeCloseTo(silent.glow, 8);
    expect(speaking.spin).toBe(silent.spin);
  });

  it("combines simultaneous input/output by maximum rather than summing", () => {
    const outputOnly = evaluateTwice({
      ...visualInput("speaking"),
      audio: { output: { receivedMs: 0, envelope: 0.6 } },
    }).envelope;
    const duplex = evaluateTwice({
      ...visualInput("speaking"),
      audio: {
        input: { receivedMs: 0, envelope: 1, activity: 1 },
        output: { receivedMs: 0, envelope: 0.6 },
      },
      interaction: {
        ...visualInput("speaking").interaction,
        listening: true,
        speaking: true,
        floor: "shared",
      },
    });
    expect(duplex.envelope).toBeCloseTo(outputOnly, 8);
    expect(duplex.opening).toBeGreaterThan(STATE_TARGETS.speaking.opening);
  });

  it("keeps orthogonal cognition cues secondary to the foreground", () => {
    const base = visualInput("speaking");
    const frame = evaluateTwice({
      ...base,
      interaction: { ...base.interaction, reasoning: true, delegatedWork: true },
      audio: { output: { receivedMs: 0, envelope: 0.4 } },
    });
    expect(frame.foreground).toBe("speaking");
    expect(frame.reasoningCue).toBeGreaterThan(0);
    expect(frame.delegatedCue).toBeGreaterThan(frame.reasoningCue);
  });

  it("fires interruption once and decays without replay", () => {
    const evaluator = new MotionEvaluator(4);
    evaluator.evaluate(
      visualInput("speaking"),
      0,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    const interrupted = evaluator.evaluate(
      visualInput("interrupted"),
      80,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    const firstImpulse = interrupted.interruption;
    const repeated = evaluator.evaluate(
      visualInput("interrupted"),
      160,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    expect(firstImpulse).toBe(1);
    expect(repeated.interruption).toBeLessThan(firstImpulse);
    expect(repeated.peelRephase).toBeLessThanOrEqual(0.12);
  });

  it("baselines a historical interrupt serial when a renderer attaches", () => {
    const evaluator = new MotionEvaluator(8);
    const idle = visualInput("idle");
    const frame = evaluator.evaluate(
      {
        ...idle,
        interaction: { ...idle.interaction, interruptSerial: 7 },
      },
      100,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    expect(frame.interruption).toBe(0);
    expect(frame.peelRephase).toBe(0);
  });

  it("expires stale output and cannot retain its excitation", () => {
    const evaluator = new MotionEvaluator(9);
    const input = {
      ...visualInput("speaking"),
      audio: { output: { receivedMs: 0, envelope: 1 } },
    };
    evaluator.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    evaluator.evaluate(input, 80, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    const stale = evaluator.evaluate(
      input,
      1200,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    expect(stale.outputEnvelope).toBe(0);
    expect(stale.envelope).toBeLessThan(0.5);
  });

  it("freezes continuous motion in reduced mode while retaining state identity", () => {
    const settings = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, reducedMotion: "on" as const };
    const evaluator = new MotionEvaluator(17);
    const idle = evaluator.evaluate(visualInput("idle"), 0, settings, RENDER_BUDGETS.low);
    const phase = idle.spin;
    const transitionStart = evaluator.evaluate(
      visualInput("listening"),
      1000,
      settings,
      RENDER_BUDGETS.low,
    );
    expect(transitionStart.spin).toBe(phase);
    expect(transitionStart.opening).toBe(STATE_TARGETS.idle.opening);
    const midpointOpening = evaluator.evaluate(
      visualInput("listening"),
      1100,
      settings,
      RENDER_BUDGETS.low,
    ).opening;
    expect(midpointOpening).toBeGreaterThan(STATE_TARGETS.idle.opening);
    expect(midpointOpening).toBeLessThan(STATE_TARGETS.listening.opening);
    const listening = evaluator.evaluate(
      visualInput("listening"),
      1200,
      settings,
      RENDER_BUDGETS.low,
    );
    expect(listening.spin).toBe(phase);
    expect(listening.opening).toBe(STATE_TARGETS.listening.opening);
    expect(listening.surfaceDeformation).toBe(0);
    expect(listening.particleExcitation).toBe(0);
    expect(listening.reducedMotion).toBe(true);
  });

  it("reuses one bounded frame without per-frame allocation", () => {
    const evaluator = new MotionEvaluator(5);
    const input = visualInput("idle");
    const first = evaluator.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.low);
    const second = evaluator.evaluate(
      input,
      80,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      RENDER_BUDGETS.low,
    );
    expect(first).toBe(second);
    expect(second.radius).toBeGreaterThanOrEqual(0.92);
    expect(second.radius).toBeLessThanOrEqual(1.1);
  });
});
