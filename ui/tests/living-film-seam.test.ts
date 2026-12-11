import { describe, expect, it } from "vitest";
import {
  seamOpening,
  seamWidthScale,
  suspendedFilmOpening,
} from "../src/visual-engine/living-film-seam";

it("keeps both flanks lifted beyond a local attachment, with bounded undulation", () => {
  for (const wave of [-1, 0, 1]) {
    for (const flank of [-1, 0, 1]) {
      expect(suspendedFilmOpening(0.06, flank, wave)).toBe(0);
      expect(suspendedFilmOpening(0.061, flank, wave)).toBeLessThan(0.00002);
    }
    for (let i = 0; i <= 100; i++) {
      const progress = i / 100;
      const left = suspendedFilmOpening(progress, -1, wave);
      const right = suspendedFilmOpening(progress, 1, wave);
      expect(Math.min(left, right)).toBeGreaterThanOrEqual(0);
      expect(Math.max(left, right)).toBeLessThanOrEqual(1.22);
      if (progress >= 0.53) {
        expect(Math.min(left, right)).toBeGreaterThan(0.65);
        expect(Math.abs(left - right) / ((left + right) / 2)).toBeLessThan(0.17);
      }
    }
  }
});

import { sampleMorphTravel } from "../src/visual-engine/living-morphology";

describe("experimental film attachment", () => {
  it("keeps a closed root, a near-surface flank and positive progressively opening lift", () => {
    for (let row = 0; row <= 100; row++) {
      const progress = row / 100;
      expect(seamWidthScale(progress)).toBeGreaterThan(0);
      expect(seamWidthScale(progress)).toBeLessThanOrEqual(1.49);
      const seam = seamOpening(progress, 0);
      expect(seam).toBeLessThanOrEqual(0.045);
      expect(seamOpening(progress, 0.1)).toBe(seam);
      let previous = 0;
      for (let col = 0; col <= 20; col++) {
        const opening = seamOpening(progress, col / 20);
        expect(opening).toBeGreaterThanOrEqual(previous);
        expect(opening).toBeLessThanOrEqual(1);
        previous = opening;
      }
    }
    expect(seamOpening(0, 1)).toBe(0);
    expect(seamOpening(0.63, 1)).toBe(1);
    expect(seamOpening(1, 1)).toBeCloseTo(0.52);
  });
  it("moves the crest in one direction during the visible cycle and joins the return smoothly", () => {
    let previous = sampleMorphTravel(0);
    for (let step = 1; step <= 79; step++) {
      const travel = sampleMorphTravel(step / 100);
      expect(travel).toBeLessThanOrEqual(previous);
      expect(travel).toBeGreaterThanOrEqual(-1);
      previous = travel;
    }
    expect(sampleMorphTravel(0.99)).toBeGreaterThan(0.99);
    expect(sampleMorphTravel(1)).toBe(sampleMorphTravel(0));
  });
  it("joins the closed and tapered spans with continuous first derivatives", () => {
    const epsilon = 0.00001;
    for (const join of [0.06, 0.63, 0.82]) {
      const before = (seamOpening(join, 1) - seamOpening(join - epsilon, 1)) / epsilon;
      const after = (seamOpening(join + epsilon, 1) - seamOpening(join, 1)) / epsilon;
      expect(Math.abs(after - before)).toBeLessThan(0.001);
    }
  });
});
