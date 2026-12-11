import { expect, it } from "vitest";
import {
  desktopFragment,
  desktopMode,
  GOLD_BANK,
  goldPigment,
  topologyEdges,
} from "../src/visual-engine/desktop-modes";
import { createSphereGeometry } from "../src/visual-engine/geometry";
import { RENDER_BUDGETS } from "../src/visual-engine/quality";
import { ORB_FRAGMENT, PEEL_FRAGMENT } from "../src/visual-engine/webgl";

it("closed mode selection preserves exact default source and rejects unknown identities", () => {
  expect(desktopMode()).toBe("living-connected");
  expect(() => desktopMode("gold")).toThrow(RangeError);
  for (const source of [ORB_FRAGMENT, PEEL_FRAGMENT]) {
    expect(desktopFragment(source, "living-connected")).toBe(source);
    const gold = desktopFragment(source, "gold-experimental");
    expect(gold).toContain("vec3 gold=");
    expect(gold).toContain("28.+34.*smoothness");
    for (const name of ["u_behavior", "u_provider", "u_palette_phase", "u_light_phase"])
      expect(gold).toContain(name);
  }
});
it("gold banks remain finite bounded and cyclic with continuous interpolation", () => {
  expect(GOLD_BANK).toHaveLength(4);
  for (let i = 0; i < 100; i++)
    for (const b of [-1, 0, 0.5, 1, 2]) {
      const color = goldPigment(i * 0.1, b);
      expect(color.every((v) => Number.isFinite(v) && v >= 0 && v <= 1)).toBe(true);
      expect(goldPigment(i * 0.1 + Math.PI * 2, b)).toEqual(
        expect.arrayContaining(color.map((v) => expect.closeTo(v, 12))),
      );
    }
  expect(() => goldPigment(NaN, 1)).toThrow();
});
it.each(Object.values(RENDER_BUDGETS))(
  "$quality true edge indices cover every welded triangle edge exactly once",
  (budget) => {
    const mesh = createSphereGeometry(budget.sphereLongitude, budget.sphereLatitude),
      wire = topologyEdges(mesh);
    expect(wire.vertices).toBe(mesh.vertices);
    const point = (i: number) =>
      Array.from(mesh.vertices.slice(i * 6, i * 6 + 6))
        .map((v) => Math.round(v * 1e6))
        .join(":");
    const edge = (a: number, b: number) => [point(a), point(b)].sort().join("|");
    const required = new Set<string>();
    for (let k = 0; k < mesh.indices.length; k += 3)
      for (const [a, b] of [
        [0, 1],
        [1, 2],
        [2, 0],
      ])
        if (point(mesh.indices[k + a]) !== point(mesh.indices[k + b]))
          required.add(edge(mesh.indices[k + a], mesh.indices[k + b]));
    const actual = new Set<string>();
    for (let i = 0; i < wire.indices.length; i += 2) {
      expect(wire.indices[i]).toBeLessThan(mesh.vertices.length / 6);
      actual.add(edge(wire.indices[i], wire.indices[i + 1]));
    }
    expect(actual).toEqual(required);
    expect(actual.size * 2).toBe(wire.indices.length);
    expect(wire.indices.byteLength).toBeLessThan(mesh.indices.byteLength * 2);
  },
);
it("wire topology rejects malformed and non-finite meshes", () => {
  expect(() =>
    topologyEdges({
      vertices: new Float32Array([NaN, 0, 0, 1, 0, 0]),
      indices: new Uint16Array([0, 1, 2]),
    }),
  ).toThrow();
  expect(() =>
    topologyEdges({ vertices: new Float32Array(6), indices: new Uint16Array([0, 1, 2]) }),
  ).toThrow();
});

it("records deterministic topology payload budgets without a graphics context", async () => {
  const rows = Object.values(RENDER_BUDGETS).map((b) => {
    const m = createSphereGeometry(b.sphereLongitude, b.sphereLatitude),
      e = topologyEdges(m);
    return {
      quality: b.quality,
      vertices: m.vertices.length / 6,
      triangles: m.indices.length / 3,
      edges: e.indices.length / 2,
      bodyBytes: m.vertices.byteLength + m.indices.byteLength,
      additionalWireBytes: e.indices.byteLength,
      particles: b.particles,
    };
  });
  const env = (globalThis as unknown as { process: { env: Record<string, string> } }).process.env;
  if (env.SAM_S5_BUDGET) {
    const mod = "node:fs";
    const fs = await import(mod);
    fs.writeFileSync(env.SAM_S5_BUDGET, JSON.stringify(rows, null, 2));
  }
  expect(rows.map((r) => r.particles)).toEqual([12, 24, 88]);
});
