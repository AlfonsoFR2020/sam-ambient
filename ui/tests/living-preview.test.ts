import { describe, expect, it } from "vitest";
import { MORPH_FIELD_GLSL } from "../src/visual-engine/living-morphology";
import {
  previewBodyOptics,
  previewPeelOptics,
  previewPeelVertex,
  previewShape,
} from "../src/visual-engine/living-preview";
import { createPreviewRibbons, RIBBON_STRIDE } from "../src/visual-engine/living-ribbon";
import { RENDER_BUDGETS } from "../src/visual-engine/quality";
import { resolveVisualEngineSettings } from "../src/visual-engine/settings";
import { DEFAULT_LIVING_PREVIEW_TUNING } from "../src/visual-engine/types";
import { ORB_FRAGMENT, ORB_VERTEX, PEEL_FRAGMENT, PEEL_VERTEX } from "../src/visual-engine/webgl";

describe("experimental longitudinal membranes", () => {
  it("leaves the reference shaders identical at every quality", () => {
    expect(previewShape(ORB_VERTEX, "reference")).toBe(ORB_VERTEX);
    expect(previewBodyOptics(ORB_FRAGMENT, "reference")).toBe(ORB_FRAGMENT);
    expect(previewPeelVertex(PEEL_VERTEX, "reference", true)).toBe(PEEL_VERTEX);
    expect(previewPeelOptics(PEEL_FRAGMENT, "reference", true)).toBe(PEEL_FRAGMENT);
  });

  it.each(["thin-peels", "lifted-mist"] as const)(
    "shares the displaced body at %s roots",
    (variant) => {
      const shader = previewPeelVertex(PEEL_VERTEX, variant, true);
      const body = previewShape(ORB_VERTEX, variant);
      const bodyPoint = /vec3 livingBodyPoint\([^}]+}/;
      expect(body.match(bodyPoint)?.[0]).toContain("position += n*livingMorphHeight(n)");
      expect(shader.match(bodyPoint)?.[0]).toBe(body.match(bodyPoint)?.[0]);
      expect(shader).toContain(MORPH_FIELD_GLSL);
      expect(body).toContain(MORPH_FIELD_GLSL);
      expect(shader).toContain("vec3 body=livingBodyPoint");
      expect(shader).toContain("float gap=lift+ribbonClearance(q)");
      expect(shader).toContain("float altitude=ribbonAltitude(gap)");
      expect(shader).toContain("vec3 position=ribbonPoint(direction,altitude)");
      expect(shader).toContain("float hinge=s*s*(3.-2.*s)");
      expect(shader).toContain("return u_skin_clearance*smoothstep(0.,.19,s)");
      expect(shader).toContain("return body+direction*altitude");
    },
  );

  it("solves ribbon normals on the full curved chart and shares the relief pigment term", () => {
    const shader = previewPeelVertex(PEEL_VERTEX, "thin-peels", true);
    expect(shader).toContain("vec3 derivative=cross(ds,dt)");
    expect(shader).not.toContain("direction=normalize(a_direction)");
    expect(shader).toContain("cos(travel)*a_root+sin(travel)*a_forward");
    expect(shader).toContain("livingMorphHeight(a_root)");
    expect(shader).toContain("*width*t*s*s");
    expect(previewBodyOptics(ORB_FRAGMENT, "thin-peels")).toContain(
      "field.medium=mix(field.medium,.5+.38*field.broad,.34*v_morph_relief)",
    );
    expect(previewPeelOptics(PEEL_FRAGMENT, "thin-peels", false)).toContain(
      "field.medium=mix(field.medium,.5+.38*field.broad,.34*v_morph_relief)",
    );
  });

  it.each(["low", "medium", "high"] as const)(
    "packs finite, distinct, bounded %s charts",
    (tier) => {
      const budget = RENDER_BUDGETS[tier];
      const thin = createPreviewRibbons(budget, 0x5a17, false);
      const mixed = createPreviewRibbons(budget, 0x5a17, true);
      const vertexCount = thin.vertices.length / RIBBON_STRIDE;
      expect(thin.ranges).toHaveLength(6);
      expect(mixed.ranges).toEqual(thin.ranges);
      expect(thin.vertices).toEqual(createPreviewRibbons(budget, 0x5a17, false).vertices);
      expect(thin.vertices).not.toEqual(mixed.vertices);
      expect(vertexCount).toBeLessThanOrEqual(1080);
      expect(thin.vertices.every(Number.isFinite)).toBe(true);
      expect(thin.indices.every((index) => index < vertexCount)).toBe(true);
      const indicesPerRibbon = thin.ranges[0].count;
      const verticesPerRibbon = vertexCount / 6;
      thin.ranges.forEach((range, n) => {
        expect(range.count).toBe(indicesPerRibbon);
        expect(range.offset).toBe(indicesPerRibbon * n * 2);
        const first = n * verticesPerRibbon * RIBBON_STRIDE;
        const last = first + (verticesPerRibbon - 1) * RIBBON_STRIDE;
        expect(Array.from(thin.vertices.slice(first, first + 2))).toEqual([0, -1]);
        expect(Array.from(thin.vertices.slice(last, last + 2))).toEqual([1, 1]);
        const v = thin.vertices.subarray(first, first + RIBBON_STRIDE);
        expect(v[3] * v[6] + v[4] * v[7] + v[5] * v[8]).toBeCloseTo(0, 6);
        expect(Math.hypot(v[3], v[4], v[5])).toBeCloseTo(1, 6);
        const mixedProfile = mixed.vertices.subarray(first + 9, first + 12);
        for (const [length, halfWidth, lift] of [v.subarray(9, 12), mixedProfile]) {
          expect(length / (2 * halfWidth)).toBeGreaterThan(4.5);
          expect(length).toBeLessThan(1.3);
          expect(lift).toBeGreaterThan(0.14);
          expect(lift).toBeLessThan(0.23);
        }
      });
    },
  );

  it("assembles layered pigment scattering only in the High mixed variant", () => {
    const vertex = previewPeelVertex(PEEL_VERTEX, "lifted-mist", true);
    const fragment = previewPeelOptics(PEEL_FRAGMENT, "lifted-mist", true);
    expect(vertex).toContain("v_air_distance=vec2(altitude,gap-altitude)");
    expect(vertex).toContain("gap*mix(.53,.79,u_preview_diffusion)");
    expect(fragment).toContain("outerShare=mix(.18,.46,u_preview_diffusion)");
    expect(fragment).toContain("extinction=u_preview_tuning.w*");
    expect(fragment).toContain("gap*mix(.30,1.30,pocketFacing)");
    expect(fragment).toContain("edge*tip*sheetCoverage");
    expect(fragment).toContain("1.-exp(-opticalDepth)");
    expect(fragment).toContain("exp(-v_air_distance.x");
    expect(fragment).toContain("exp(-v_air_distance.y");
    expect(fragment).toContain("uniform highp int u_lift_volume;");
    expect(vertex).toContain("uniform highp int u_lift_volume;");
    expect(vertex).toContain("out vec2 v_air_distance;");
    expect(fragment).toContain("in vec2 v_air_distance;");
    expect(fragment).toContain("color=vec4(pow(tint,vec3(.55))*a,a)");
    expect(fragment.indexOf("alpha*=")).toBeLessThan(fragment.indexOf("if(u_depth_only)"));
    for (const variant of ["reference", "thin-peels", "lifted-mist"] as const) {
      expect(previewPeelOptics(PEEL_FRAGMENT, variant, false)).not.toContain("u_lift_volume");
      expect(previewPeelVertex(PEEL_VERTEX, variant, false)).not.toContain("u_lift_volume");
    }
    expect(previewPeelOptics(PEEL_FRAGMENT, "thin-peels", true)).not.toContain("u_lift_volume");
  });

  it("leaves persisted defaults untouched and validates window-local tuning", () => {
    expect(resolveVisualEngineSettings().previewTuning).toBeUndefined();
    const previewTuning = { ...DEFAULT_LIVING_PREVIEW_TUNING, lift: 0, diffusion: 1 };
    expect(resolveVisualEngineSettings({ previewTuning }).previewTuning).toEqual(previewTuning);
    expect(() =>
      resolveVisualEngineSettings({ previewTuning: { ...previewTuning, diffusion: 1.5 } }),
    ).toThrow(TypeError);
  });
});
