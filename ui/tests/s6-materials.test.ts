import { expect, it } from "vitest";
import { desktopFragment } from "../src/visual-engine/desktop-modes";
import { selectMaterialFamily } from "../src/visual-engine/experimental-palettes";
import {
  lavaFissure,
  lavaReference,
  synthContour,
  synthPosterize,
  synthReference,
} from "../src/visual-engine/material-reference";
import { ORB_FRAGMENT, PEEL_FRAGMENT } from "../src/visual-engine/webgl";

const bank = selectMaterialFamily("lava").colors;
it("Lava has finite crust/hot/fissure layers with bounded activity, poles and cyclic phase", () => {
  for (const p of [
    [0, 1, 0],
    [0, -1, 0],
    [1, 0, 0],
    [0, 0, 1],
    [0.3, 0.4, 0.5],
  ] as const)
    for (const phase of [0, 0.2, Math.PI, 2 * Math.PI, 2 * Math.PI - 1e-7])
      for (const energy of [-1, 0, 0.5, 1, 10]) {
        const v = lavaReference(p, phase, energy, bank);
        expect(v.fissure).toBeGreaterThanOrEqual(0);
        expect(v.fissure).toBeLessThanOrEqual(1);
        expect(
          [...v.albedo, ...v.emission].every((x) => Number.isFinite(x) && x >= 0 && x <= 1),
        ).toBe(true);
        expect(lavaFissure(p, phase + 2 * Math.PI)).toBeCloseTo(v.fissure, 12);
      }
  expect(() => lavaFissure([NaN, 0, 0], 0)).toThrow();
});
it("Lava nodal fissure is spatially continuous with a connected great-circle proxy", () => {
  let bright = 0,
    dark = 0;
  for (let i = 0; i <= 200; i++) {
    const t = (i * Math.PI * 2) / 200,
      p = [0, Math.cos(t), Math.sin(t)] as const;
    const v = lavaFissure(p, 0);
    if (v > 0.5) bright++;
    if (v < 0.1) dark++;
    expect(Math.abs(v - lavaFissure([1e-6, p[1], p[2]], 0))).toBeLessThan(0.0002);
  }
  expect(bright).toBeGreaterThan(4);
  expect(dark).toBeGreaterThan(50);
  // Connected analytical nodal curve in the unit-object volume, a proxy only.
  let previous: number | undefined;
  for (let i = 0; i <= 100; i++) {
    const y = -0.9 + i * 0.018,
      x = (-0.35 * Math.sin(2.7 * y)) / 3.8;
    expect(lavaFissure([x, y, 0], 0)).toBeGreaterThan(0.999);
    if (previous !== undefined) expect(Math.abs(x - previous)).toBeLessThan(0.006);
    previous = x;
  }
});
it("Lava source composes both surfaces without changing ordinary shader bytes", () => {
  for (const source of [ORB_FRAGMENT, PEEL_FRAGMENT]) {
    expect(desktopFragment(source, "living-connected")).toBe(source);
    const shader = desktopFragment(source, "lava-experimental");
    expect(shader).toContain("lavaFissure(field.transported,u_palette_phase.x)");
    expect(shader).toContain("(.28+.30*energy)");
    expect(shader).toContain(source.match(/linear=linear\/\(1\.(?:0)?\+linear\);/)?.[0]);
    expect(shader).not.toContain("while(");
    expect(shader).not.toContain("Date");
    for (const name of [
      "u_light_count",
      "u_light_phase",
      "u_palette_phase",
      "u_behavior",
      "u_provider",
    ])
      expect(shader).toContain(name);
  }
});

it("Synthwave uses continuous soft five-level shading and anchored repeatable contours", () => {
  for (let i = 0; i <= 1000; i++) {
    const shade = i / 1000,
      q = synthPosterize(shade);
    expect(q).toBeGreaterThanOrEqual(0);
    expect(q).toBeLessThanOrEqual(1);
    expect(Math.abs(q - synthPosterize(shade + 1e-6))).toBeLessThan(0.00002);
  }
  for (const x of [0, 0.25, 0.5, 0.75, 1]) expect(synthPosterize(x)).toBe(x);
  for (const p of [
    [0, -1, 0],
    [0, 1, 0],
    [1, 0, 0],
    [0, 0, -1],
    [0.3, 0.4, 0.5],
  ] as const)
    for (const phase of [0, 0.3, 3, 6.283185307179586]) {
      const value = synthContour(p, phase);
      expect(synthContour(p, phase + 2 * Math.PI)).toBeCloseTo(value, 12);
      expect(Math.abs(value - synthContour(p, phase + 1e-6))).toBeLessThan(0.00002);
      for (const a of [-10, 0, 1, 10]) {
        const v = synthReference(p, phase, a, 0.6, selectMaterialFamily("synthwave").colors);
        expect(synthReference(p, phase, a, 0.6, selectMaterialFamily("synthwave").colors)).toEqual(
          v,
        );
        expect(
          [...v.albedo, ...v.emission].every((x) => Number.isFinite(x) && x >= 0 && x <= 1),
        ).toBe(true);
      }
    }
  expect(() => synthPosterize(NaN)).toThrow();
});
it("Synthwave composes diffuse posterization and object contours, preserving premultiplied film and strict inputs", () => {
  for (const source of [ORB_FRAGMENT, PEEL_FRAGMENT]) {
    const shader = desktopFragment(source, "synthwave-experimental");
    expect(shader).toContain("synthPosterize(light.diffuse)");
    expect(shader).toContain("synthContour(field.transported,u_palette_phase.x)");
    expect(shader).not.toContain("gl_FragCoord");
    expect(shader.match(/uniform /g)?.length).toBe(source.match(/uniform /g)?.length);
    expect(shader).toContain(source.slice(source.lastIndexOf("color=vec4")));
    expect((shader.match(/{/g) || []).length).toBe((shader.match(/}/g) || []).length);
  }
});
