import { expect, it } from "vitest";
import { desktopFragment, topologyEdges } from "../src/visual-engine/desktop-modes";
import { createParticleGeometry, createSphereGeometry } from "../src/visual-engine/geometry";
import { MotionEvaluator } from "../src/visual-engine/motion";
import { RENDER_BUDGETS } from "../src/visual-engine/quality";
import { createSkinOpenings, packSkinOpenings } from "../src/visual-engine/skin-domain";
import { createSkinGeometry } from "../src/visual-engine/skin-geometry";
import { DEFAULT_VISUAL_ENGINE_SETTINGS } from "../src/visual-engine/types";
import { ORB_FRAGMENT, PEEL_FRAGMENT } from "../src/visual-engine/webgl";
import { visualInput } from "./fixtures/visual-identity-II";

it("records all five tier resource envelopes from actual CPU geometry", async () => {
  const rows = Object.values(RENDER_BUDGETS).flatMap((b) => {
    const body = createSphereGeometry(b.sphereLongitude, b.sphereLatitude),
      skin = createSkinGeometry(b),
      particle = createParticleGeometry(b.particles),
      edges = topologyEdges(body),
      packed = packSkinOpenings(createSkinOpenings());
    const descriptorBytes = Object.values(packed).reduce((sum, v) => sum + v.byteLength, 0);
    return (
      [
        "living-connected",
        "gold-experimental",
        "wireframe-experimental",
        "lava-experimental",
        "synthwave-experimental",
      ] as const
    ).map((mode) => ({
      mode,
      quality: b.quality,
      bodyVertices: body.vertices.length / 6,
      skinVertices: skin.vertices.length / 3,
      bodyIndices: body.indices.length,
      skinIndices: skin.indices.length,
      edges: mode === "wireframe-experimental" ? edges.indices.length / 2 : 0,
      typedBufferBytes:
        body.vertices.byteLength +
        body.indices.byteLength +
        skin.vertices.byteLength +
        skin.indices.byteLength +
        particle.vertices.byteLength +
        44 +
        (mode === "wireframe-experimental" ? edges.indices.byteLength : 0),
      descriptorBytes,
      programs: 4,
      vaos: mode === "wireframe-experimental" ? 5 : 4,
      buffers: mode === "wireframe-experimental" ? 8 : 7,
      setupUploads: mode === "wireframe-experimental" ? 8 : 7,
      sceneDraws: 9 + (b.membraneDepthPass ? 1 : 0) + (mode === "wireframe-experimental" ? 1 : 0),
      particles: b.particles,
    }));
  });
  for (const r of rows) expect(r.bodyVertices + r.skinVertices).toBeLessThan(20000);
  const env = (globalThis as unknown as { process: { env: Record<string, string> } }).process.env;
  if (env.SAM_S6_COSTS) {
    const mod = "node:fs",
      fs = await import(mod);
    fs.writeFileSync(env.SAM_S6_COSTS, JSON.stringify(rows, null, 2));
  }
  expect(rows).toHaveLength(15);
});
it("new material phases freeze with the actual reduced-motion clock, without a second timer", () => {
  const m = new MotionEvaluator(0x5a17),
    settings = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, reducedMotion: "on" as const };
  const input = visualInput(0, "speaking");
  const a = m.evaluate(input, 0, settings, RENDER_BUDGETS.low, true).palettePhase;
  for (const now of [16, 1000, 10000])
    expect(m.evaluate(input, now, settings, RENDER_BUDGETS.low, true).palettePhase).toBe(a);
});
it("new compositions preserve original uniforms, attributes, alpha and loop budgets", () => {
  const names = (s: string) => [...s.matchAll(/uniform\s+\w+\s+(\w+)/g)].map((v) => v[1]).sort();
  for (const source of [ORB_FRAGMENT, PEEL_FRAGMENT])
    for (const mode of ["lava-experimental", "synthwave-experimental"] as const) {
      const next = desktopFragment(source, mode);
      expect(names(next)).toEqual(names(source));
      expect(next.match(/for\s*\(/g)?.length).toBe(source.match(/for\s*\(/g)?.length);
      expect(next).not.toContain("while");
      expect(next.slice(next.lastIndexOf("color=vec4"))).toBe(
        source.slice(source.lastIndexOf("color=vec4")),
      );
    }
});
