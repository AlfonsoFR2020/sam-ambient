import { describe, expect, it } from "vitest";
import { createPreviewRibbons } from "../src/visual-engine/living-ribbon";
import { RENDER_BUDGETS } from "../src/visual-engine/quality";
import { s41SkinLift } from "./fixtures/s41-continuous-skin";

describe("S41 matched lift", () => {
  it("keeps both treatments bounded with the same peak and approaching flank", () => {
    for (let along = 0; along <= 30; along++) {
      for (let across = -20; across <= 20; across++) {
        const closed = s41SkinLift(along / 30, across / 20, true, 0.7);
        const open = s41SkinLift(along / 30, across / 20, false, 0.7);
        expect(closed).toBeGreaterThanOrEqual(0);
        expect(closed).toBeLessThanOrEqual(open);
        expect(open).toBeLessThanOrEqual(0.14);
        if (across <= 7) expect(open).toBe(closed);
      }
    }
    expect(s41SkinLift(0.61, 0.35, true, 1)).toBe(0.14);
    expect(s41SkinLift(0.61, 0.35, false, 1)).toBe(0.14);
  });

  it("has smooth closed transitions while the open edge retains a raised boundary", () => {
    const lift = (s: number, t: number) => s41SkinLift(s, t, true, 1);
    const epsilon = 0.00001;
    for (const join of [0, 0.61, 1]) {
      expect(Math.abs(lift(join + epsilon, 0) - lift(join - epsilon, 0)) / epsilon).toBeLessThan(
        0.001,
      );
    }
    for (const join of [-1, 0.35, 1]) {
      expect(
        Math.abs(lift(0.61, join + epsilon) - lift(0.61, join - epsilon)) / epsilon,
      ).toBeLessThan(0.001);
    }
    expect(lift(0.61, 1)).toBe(0);
    expect(s41SkinLift(0.61, 1, false, 1)).toBe(0.14);
  });

  it("supports exactly one independent chart without changing the existing high tier", () => {
    const high = RENDER_BUDGETS.high;
    const control = createPreviewRibbons({ ...high, peels: 1 }, 0x5a17, true);
    const full = createPreviewRibbons(high, 0x5a17, true);
    expect(control.ranges).toEqual(full.ranges.slice(0, 1));
    expect(control.indices).toEqual(full.indices.slice(0, control.indices.length));
    expect(full.ranges).toHaveLength(6);
  });
});
