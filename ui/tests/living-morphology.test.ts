import { describe, expect, it } from "vitest";
import {
  LivingMorphology,
  MAX_MORPH_HEIGHT,
  MORPH_LOBE_COUNT,
  morphHeight,
  sampleMorphCycle,
} from "../src/visual-engine/living-morphology";
import { MotionEvaluator } from "../src/visual-engine/motion";
import { RENDER_BUDGETS } from "../src/visual-engine/quality";
import {
  type SkinVector,
  skinCross,
  skinDot,
  skinNormalize,
} from "../src/visual-engine/skin-domain";
import { DEFAULT_VISUAL_ENGINE_SETTINGS, type VisualInputV1 } from "../src/visual-engine/types";

const TAU = Math.PI * 2;
const response = {
  inputPresence: 0,
  outputPulse: 0,
  sustained: 0,
  onset: 0,
  particleSpread: 0,
  particleDrift: 0,
  particleOpacity: 0,
};
const frame = (cycle: number, second = cycle + 1 / 3, third = cycle + 2 / 3) => ({
  morphologyPhases: [TAU * cycle, TAU * second, TAU * third] as const,
  ripplePhase: 0.7,
  reasoningCue: 0,
  reducedMotion: false,
  reactivity: response,
});

const firstPair = (field: LivingMorphology) => field.lobes.slice(0, 8);
const centerOf = (pair: Float32Array, at: number): SkinVector =>
  skinNormalize([pair[at], pair[at + 1], pair[at + 2]]);

const midpoint = (pair: Float32Array): SkinVector =>
  skinNormalize([pair[0] + pair[4], pair[1] + pair[5], pair[2] + pair[6]]);

describe("preview surface morphogenesis", () => {
  it("grows, merges and splits in displacement before reabsorption", () => {
    const field = new LivingMorphology(0x5a17);
    field.update(frame(0.04), 1);
    const nascent = firstPair(field);
    field.update(frame(0.44), 1);
    const joined = firstPair(field);
    field.update(frame(0.75), 1);
    const split = firstPair(field);
    field.update(frame(0.985), 1);
    const receding = firstPair(field);

    expect(joined[3]).toBeGreaterThan(nascent[3] * 6);
    expect(morphHeight(midpoint(joined), joined)).toBeGreaterThan(0.09);
    expect(morphHeight(midpoint(split), split)).toBeLessThan(0.008);
    for (const at of [0, 4]) expect(morphHeight(centerOf(split, at), split)).toBeGreaterThan(0.05);
    expect(receding[3]).toBeLessThan(split[3] / 100);
    expect(sampleMorphCycle(0.8).envelope).toBeLessThan(sampleMorphCycle(0.75).envelope);
  });

  it("preserves deterministic slot identities and the period across wrap", () => {
    const field = new LivingMorphology(0x5a17);
    const repeat = new LivingMorphology(0x5a17);
    const original = field.lobes;
    const moment = frame(0.617);
    field.update(moment, 0.8);
    repeat.update(moment, 0.8);
    expect(repeat.lobes).toEqual(original);
    field.update(frame(0.617 + 1), 0.8);
    expect(field.lobes).toBe(original);
    expect(field.lobes).toHaveLength(MORPH_LOBE_COUNT * 4);
    for (const [index, value] of repeat.lobes.entries())
      expect(original[index]).toBeCloseTo(value, 6);
    const alternateSeed = new LivingMorphology(0xf1000000);
    alternateSeed.update(moment, 0.8);
    expect(alternateSeed.lobes).not.toEqual(original);
  });

  it("moves the actual relief across the body and lets another pair keep its phase", () => {
    const field = new LivingMorphology(0x5a17);
    field.update(frame(0.24, 0.45, 0.7), 1);
    const early = firstPair(field);
    const earlySurface = field.lobes.slice();
    const stationary = field.lobes.slice(8);
    field.update(frame(0.75, 0.45, 0.7), 1);
    const late = firstPair(field);
    expect(skinDot(midpoint(early), midpoint(late))).toBeLessThan(Math.cos(1));
    const formerPeak = centerOf(early, 0);
    expect(morphHeight(formerPeak, earlySurface)).toBeGreaterThan(0.06);
    expect(morphHeight(formerPeak, field.lobes)).toBeLessThan(0.01);
    expect(morphHeight(centerOf(late, 0), field.lobes)).toBeGreaterThan(0.05);
    expect(field.lobes.slice(8)).toEqual(stationary);
  });

  it("sums all six compact supports before saturating the displacement", () => {
    const amplitudes = [0.125, 0.25, 0.375, 0.5, 0.625, 0.75];
    const similarities = [1, 0.91 + 0.09 * 0.75, 0.91 + 0.09 * 0.5, 0.3, -1, 1];
    const lobes = new Float32Array(
      amplitudes.flatMap((amplitude, index) => {
        const z = similarities[index];
        return [Math.sqrt(1 - z * z), 0, z, amplitude];
      }),
    );
    const sum =
      amplitudes[0] + amplitudes[1] * 0.75 ** 3 + amplitudes[2] * 0.5 ** 3 + amplitudes[5];
    expect(morphHeight([0, 0, 1], lobes)).toBeCloseTo((0.165 * sum) / (0.72 + sum), 7);
    expect(morphHeight([0, 1, 0], lobes)).toBe(0);
  });

  it("reabsorbs the first pair at the seam while the other regions retain their relief", () => {
    const field = new LivingMorphology(0x5a17);
    field.update(frame(1 - 0.0001, 0.44, 0.7), 1);
    const before = field.lobes.slice();
    field.update(frame(0.0001, 0.44, 0.7), 1);
    const after = field.lobes;
    expect([before[3], before[7], after[3], after[7]]).toEqual([0, 0, 0, 0]);
    for (const at of [0, 4])
      expect(skinDot(centerOf(before, at), centerOf(after, at))).toBeGreaterThan(0.999999);
    for (const at of [8, 12, 16, 20]) {
      const direction = centerOf(before, at);
      expect(morphHeight(direction, before)).toBeGreaterThan(0.05);
      expect(morphHeight(direction, after)).toBe(morphHeight(direction, before));
    }
  });

  it("advances the same independent periods through budget changes while pigment transport is stopped", () => {
    const input: VisualInputV1 = {
      version: 1,
      streamKey: "preview-quiet",
      sequence: 1,
      receivedMs: 0,
      audio: {},
      interaction: {
        foreground: "idle",
        listening: false,
        speaking: false,
        floor: "none",
        availability: "ready",
        interruptSerial: 0,
        responseReady: false,
        userPause: false,
        acknowledgement: false,
        reasoning: false,
        delegatedWork: false,
      },
    };
    const settings = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, surfaceFlow: 0 };
    const motion = new MotionEvaluator(0x5a17);
    const stableTier = new MotionEvaluator(0x5a17);
    const initial = motion.evaluate(input, 0, settings, RENDER_BUDGETS.low);
    const phases = [...initial.morphologyPhases];
    const pigment = [
      initial.fieldPhase1,
      initial.fieldPhase2,
      initial.fieldTwist1,
      initial.fieldTwist2,
    ];
    stableTier.evaluate(input, 0, settings, RENDER_BUDGETS.high);
    for (let tick = 1; tick <= 40; tick++) {
      const tier = tick <= 10 ? "low" : tick <= 20 ? "medium" : "high";
      motion.evaluate(input, tick * 25, settings, RENDER_BUDGETS[tier]);
      stableTier.evaluate(input, tick * 25, settings, RENDER_BUDGETS.high);
    }
    const next = motion.currentFrame;
    expect(next.morphologyPhases).toEqual(stableTier.currentFrame.morphologyPhases);
    for (const [index, period] of [10.2, 13.2, 16.2].entries()) {
      expect((next.morphologyPhases[index] - phases[index] + TAU) % TAU).toBeCloseTo(
        (TAU * settings.motionIntensity) / period,
        9,
      );
    }
    expect([next.fieldPhase1, next.fieldPhase2, next.fieldTwist1, next.fieldTwist2]).toEqual(
      pigment,
    );

    const field = new LivingMorphology(0x5a17);
    field.update(next, 1);
    const fullRelief = field.lobes.slice();
    const stopped = { ...settings, motionIntensity: 0 };
    field.update(motion.evaluate(input, 1025, stopped, RENDER_BUDGETS.low), 1);
    expect(field.lobes).toEqual(fullRelief);
  });

  it("keeps the surface and its sampled normal finite through fusion and division", () => {
    const field = new LivingMorphology(231);
    const point = (n: SkinVector): SkinVector => {
      const radius = 1 + morphHeight(n, field.lobes);
      return [n[0] * radius, n[1] * radius, n[2] * radius];
    };
    for (let tick = 0; tick <= 80; tick++) {
      field.update(frame(tick / 80), 1);
      const n = midpoint(firstPair(field));
      const height = morphHeight(n, field.lobes);
      expect(height).toBeGreaterThanOrEqual(0);
      expect(height).toBeLessThan(MAX_MORPH_HEIGHT);
      const a = skinNormalize(skinCross([0, 1, 0], n));
      const b = skinCross(n, a);
      const difference = (direction: SkinVector): SkinVector => {
        const sample = (step: number): SkinVector =>
          point(
            skinNormalize([
              n[0] + step * direction[0],
              n[1] + step * direction[1],
              n[2] + step * direction[2],
            ]),
          );
        const hi = sample(0.001);
        const lo = sample(-0.001);
        return [hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]];
      };
      const normal = skinNormalize(skinCross(difference(a), difference(b)));
      expect(normal.every(Number.isFinite)).toBe(true);
      expect(normal[0] * n[0] + normal[1] * n[1] + normal[2] * n[2]).toBeGreaterThan(0);
    }
  });

  it("zero Audio Reactivity has no injected speech response, while Reduced Motion freezes preview geometry", () => {
    const input: VisualInputV1 = {
      version: 1,
      streamKey: "preview-fixture",
      sequence: 1,
      receivedMs: 0,
      audio: { output: { receivedMs: 0, envelope: 0.95, peak: 0.95 } },
      interaction: {
        foreground: "speaking",
        listening: false,
        speaking: true,
        floor: "sam",
        availability: "ready",
        interruptSerial: 0,
        responseReady: false,
        userPause: false,
        acknowledgement: false,
        reasoning: false,
        delegatedWork: false,
      },
    };
    const settings = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, audioReactivity: 0 };
    const evaluate = (signal: VisualInputV1, frozen: boolean) => {
      const motion = new MotionEvaluator(7);
      const field = new LivingMorphology(7);
      field.update(motion.evaluate(signal, 0, settings, RENDER_BUDGETS.high, frozen), 0.7);
      const first = [...field.lobes];
      const phases = [...motion.currentFrame.morphologyPhases];
      for (let time = 20; time <= 400; time += 20)
        field.update(motion.evaluate(signal, time, settings, RENDER_BUDGETS.high, frozen), 0.7);
      const advances = motion.currentFrame.morphologyPhases.map((phase, i) => phase - phases[i]);
      return { first, final: [...field.lobes], advances };
    };
    const audible = evaluate(input, false);
    const silent = evaluate({ ...input, audio: {} }, false);
    expect(audible.final).toEqual(silent.final);
    expect(audible.advances[0]).toBeGreaterThan(audible.advances[1]);
    expect(audible.advances[1]).toBeGreaterThan(audible.advances[2]);
    expect(audible.advances[2]).toBeGreaterThan(0);
    const reduced = evaluate(input, true);
    expect(reduced.first).toEqual(reduced.final);
    expect(reduced.advances).toEqual([0, 0, 0]);
  });
});
