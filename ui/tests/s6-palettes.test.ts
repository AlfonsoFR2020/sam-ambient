import { expect, it } from "vitest";
import { desktopFragment, resolveDesktopPalette } from "../src/visual-engine/desktop-modes";
import {
  materialFamilies,
  paletteGLSL,
  selectMaterialFamily,
} from "../src/visual-engine/experimental-palettes";
import { lavaReference, synthReference } from "../src/visual-engine/material-reference";
import { MotionEvaluator } from "../src/visual-engine/motion";
import { RENDER_BUDGETS } from "../src/visual-engine/quality";
import { DEFAULT_VISUAL_ENGINE_SETTINGS } from "../src/visual-engine/types";
import { createWebGLBackend, ORB_FRAGMENT } from "../src/visual-engine/webgl";

it.each(["lava", "synthwave"] as const)(
  "%s families are curated immutable and seed-reachable without caching growth",
  (kind) => {
    const seen = new Set<string>();
    for (let seed = 0; seed < 1000; seed++) {
      const a = selectMaterialFamily(kind, { seed });
      expect(selectMaterialFamily(kind, { seed })).toBe(a);
      seen.add(a.id);
      expect(Object.isFrozen(a.colors[0])).toBe(true);
    }
    expect(seen.size).toBe(3);
    for (const f of materialFamilies(kind)) {
      expect(selectMaterialFamily(kind, { family: f.id })).toBe(f);
      expect(f.colors).toHaveLength(4);
      expect(paletteGLSL(f)).toContain("materialBank[4]");
      for (const c of f.colors)
        expect(c.every((v) => Number.isFinite(v) && v >= 0 && v <= 1)).toBe(true);
      const dark = f.colors[0],
        neon = f.colors[3],
        lum = (c: readonly number[]) => c[0] * 0.2126 + c[1] * 0.7152 + c[2] * 0.0722;
      expect((lum(neon) + 0.05) / (lum(dark) + 0.05)).toBeGreaterThan(3);
    }
  },
);
it("invalid palette options fail before context creation; ordinary default never silently randomizes", () => {
  for (const mode of ["living-connected", "gold-experimental", "wireframe-experimental"] as const) {
    expect(resolveDesktopPalette(mode)).toBeUndefined();
    expect(() => resolveDesktopPalette(mode, { seed: 1 })).toThrow();
  }
  for (const bad of [
    { seed: -1 },
    { seed: 2 ** 32 },
    { seed: 1.5 },
    { seed: NaN },
    { family: "other" },
    { family: "basalt-amber", seed: 1 },
    {},
    null,
    { random: true },
  ])
    expect(() => selectMaterialFamily("lava", bad as never)).toThrow();
  const canvas = {
    getContext: () => {
      throw new Error("must not reach context");
    },
  } as unknown as HTMLCanvasElement;
  expect(() =>
    createWebGLBackend(
      canvas,
      RENDER_BUDGETS.low,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      1,
      new MotionEvaluator(1),
      "unknown" as never,
    ),
  ).toThrow(RangeError);
  expect(() =>
    createWebGLBackend(
      canvas,
      RENDER_BUDGETS.low,
      DEFAULT_VISUAL_ENGINE_SETTINGS,
      1,
      new MotionEvaluator(1),
      "lava-experimental",
      { seed: -1 },
    ),
  ).toThrow(RangeError);
});
it("explicit and seeded family choices match source and do not mutate after resolution", () => {
  const choice = { seed: 42 };
  const family = resolveDesktopPalette("lava-experimental", choice);
  const before = desktopFragment(ORB_FRAGMENT, "lava-experimental", family);
  choice.seed = 100;
  expect(desktopFragment(ORB_FRAGMENT, "lava-experimental", family)).toBe(before);
  expect(
    desktopFragment(
      ORB_FRAGMENT,
      "lava-experimental",
      selectMaterialFamily("lava", { family: family?.id }),
    ),
  ).toBe(before);
});
it("quiet and active reference layers stay bounded across all curated families", () => {
  for (const kind of ["lava", "synthwave"] as const)
    for (const family of materialFamilies(kind))
      for (let i = 0; i < 100; i++) {
        const p = [Math.sin(i * 0.1), 0, Math.cos(i * 0.1)] as const;
        const v =
          kind === "lava"
            ? lavaReference(p, i * 0.02, 1, family.colors)
            : synthReference(p, i * 0.02, 1, 0.5, family.colors);
        expect(
          [...v.albedo, ...v.emission].every((x) => x >= 0 && x <= 1 && Number.isFinite(x)),
        ).toBe(true);
      }
});
