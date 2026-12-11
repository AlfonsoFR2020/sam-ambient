import { describe, expect, it } from "vitest";
import { RENDER_BUDGETS } from "../src/visual-engine/quality";
import { s42DensityRank, s42ParticleWeight } from "./fixtures/s42-particle-density";

describe("S42 balanced particle controls", () => {
  it("keeps independent ranks stable across tiers and below the same cap", () => {
    const all = Array.from({ length: RENDER_BUDGETS.high.particles }, (_, i) => s42DensityRank(i));
    expect(new Set(all).size).toBe(all.length);
    expect(all.every((point) => point > 0 && point < 1)).toBe(true);
    for (const budget of Object.values(RENDER_BUDGETS)) {
      const weights = (value: number) =>
        all.slice(0, budget.particles).map((_, i) => s42ParticleWeight(i, value));
      expect(weights(0)).toEqual(all.slice(0, budget.particles).map(() => 0));
      expect(weights(1)).toEqual(all.slice(0, budget.particles).map(() => 1));
      for (const density of [0.1, 0.25, 0.5, 0.75]) {
        const sum = weights(density).reduce((a, b) => a + b, 0);
        expect(Math.abs(sum - budget.particles * density)).toBeLessThan(0.5);
      }
    }
  });

  it("fades through rank crossings and preserves zero or invalid settings", () => {
    for (let i = 0; i < RENDER_BUDGETS.high.particles; i++) {
      const rank = s42DensityRank(i);
      expect(s42ParticleWeight(i, rank)).toBeGreaterThan(0);
      expect(s42ParticleWeight(i, rank)).toBeLessThan(1);
      expect(s42ParticleWeight(i, rank - 0.002)).toBeLessThan(s42ParticleWeight(i, rank + 0.002));
      expect(s42ParticleWeight(i, -1)).toBe(0);
      expect(s42ParticleWeight(i, Number.NaN)).toBe(0);
    }
  });
});
