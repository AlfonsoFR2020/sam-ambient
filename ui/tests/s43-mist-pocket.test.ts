import { describe, expect, it } from "vitest";
import { previewPeelOptics, previewPeelVertex } from "../src/visual-engine/living-preview";
import { PEEL_FRAGMENT, PEEL_VERTEX } from "../src/visual-engine/webgl";
import { patchS43MistShader, s43MistPath } from "./fixtures/s43-mist-pocket";

describe("S43 closed optical path through a locally bounded mist pocket", () => {
  it("uses the gap at face-on incidence and the shorter side path at grazing", () => {
    expect(s43MistPath(0.1, 0.1, 1)).toBeCloseTo(0.13);
    expect(s43MistPath(0.1, 0.1, 0)).toBeCloseTo(0.065);
    expect(s43MistPath(0.1, 0.02, 0)).toBeCloseTo(0.02);
    expect(s43MistPath(0.1, 0.02, -0.5)).toBe(s43MistPath(0.1, 0.02, 0.5));
  });

  it("remains finite, continuous and bounded as the root, edge or grazing limits approach", () => {
    for (const gap of [0, 0.00001, 0.08, 0.23, 1]) {
      for (const wall of [0, 0.00001, 0.05, 0.2, 1]) {
        for (const incidence of [0, 0.000001, 0.5, 0.999999, 1]) {
          const path = s43MistPath(gap, wall, incidence);
          expect(path).toBeGreaterThanOrEqual(0);
          expect(path).toBeLessThanOrEqual(1.3 * Math.min(gap, 0.32) + 1e-10);
          if (!gap || !wall) expect(path).toBe(0);
        }
        expect(Math.abs(s43MistPath(gap, wall, 0) - s43MistPath(gap, wall, 0.000001))).toBeLessThan(
          1e-8,
        );
      }
    }
    expect(s43MistPath(0.08, 1e-10, 0.8)).toBeLessThan(1e-5);
  });

  it("only patches High atmosphere sources without changing extinction, diffusion or depth policy", () => {
    for (const preview of ["reference", "thin-peels", "lifted-mist", "seamed-films"] as const) {
      const medium = previewPeelOptics(PEEL_FRAGMENT, preview, false);
      expect(patchS43MistShader(medium)).toBe(medium);
    }
    const vertex = previewPeelVertex(PEEL_VERTEX, "seamed-films", true);
    const fragment = previewPeelOptics(PEEL_FRAGMENT, "seamed-films", true);
    const patchedVertex = patchS43MistShader(vertex);
    const patchedFragment = patchS43MistShader(fragment);
    expect(patchedVertex).toContain("out float v_pocket_wall;");
    expect(patchedVertex).toContain("length(dt)*(1.-abs(t))");
    expect(patchedFragment).toContain("in float v_pocket_wall;");
    expect(patchedFragment).toContain("float extinction=u_preview_tuning.w*");
    expect(patchedFragment).toContain("float outerShare=mix(.18,.46,u_preview_diffusion);");
    expect(patchedFragment).toContain("1.-exp(-opticalDepth)");
    expect(patchedFragment).toContain("float pocketFacing=");
    expect(patchedFragment).toContain("if(u_s46_finite_pocket)");
    const afterAtmosphere = "  float alpha=clamp";
    expect(patchedFragment.slice(patchedFragment.indexOf(afterAtmosphere))).toBe(
      fragment.slice(fragment.indexOf(afterAtmosphere)),
    );
  });
});
