import { describe, expect, it } from "vitest";
import {
  previewPeelOptics,
  previewPeelVertex,
  previewShape,
} from "../src/visual-engine/living-preview";
import { ORB_VERTEX, PEEL_FRAGMENT, PEEL_VERTEX } from "../src/visual-engine/webgl";
import {
  createS42SkinGeometry,
  patchS42SkinShader,
  s42ChartDirection,
  s42Gap,
  s42SkinProfile,
} from "./fixtures/s42-open-skin";

describe("S42 shared-root geometry", () => {
  it("joins the body and open film using exactly the same root indices", () => {
    const { body, film, roots, freeEdge } = createS42SkinGeometry();
    const bodyIds = new Set(body.indices);
    const filmIds = new Set(film.indices);
    expect(roots.length).toBeGreaterThan(30);
    expect([...filmIds].filter((index) => bodyIds.has(index))).toEqual(roots);
    expect(freeEdge.every((index) => !bodyIds.has(index) && filmIds.has(index))).toBe(true);
    expect(Math.max(...film.indices)).toBeLessThan(body.vertices.length / 6);
    for (const [column, index] of roots.entries()) {
      const direction = s42ChartDirection(column / (roots.length - 1), -1);
      for (const [axis, value] of direction.entries()) {
        expect(body.vertices[index * 6 + axis]).toBeCloseTo(value, 6);
        expect(body.vertices[index * 6 + axis + 3]).toBeCloseTo(value, 6);
      }
    }
  });

  it("keeps a C1 lift envelope rooted, tapered and narrower near the tip", () => {
    const epsilon = 0.00001;
    for (const pulse of [0, 0.37, 1]) {
      for (let column = 0; column <= 30; column++) {
        const s = column / 30;
        expect(s42Gap(s, -1, pulse)).toBe(0);
        expect(s42Gap(s, -1 + epsilon, pulse) / epsilon).toBeLessThan(0.001);
        for (const t of [-1, -0.5, 0, 0.5, 1]) {
          expect(s42Gap(s, t, pulse)).toBeGreaterThanOrEqual(0);
          expect(s42Gap(s, t, pulse)).toBeLessThanOrEqual(s42SkinProfile.peak);
        }
      }
      expect(s42Gap(epsilon, 1, pulse) / epsilon).toBeLessThan(0.001);
      expect(s42Gap(1 - epsilon, 1, pulse) / epsilon).toBeLessThan(0.001);
      expect(s42Gap(s42SkinProfile.crest, 1, pulse)).toBeGreaterThan(0.11);
    }
    const width = (s: number) => {
      const [x, y, z] = s42ChartDirection(s, -1);
      const [u, v, w] = s42ChartDirection(s, 1);
      return Math.hypot(u - x, v - y, w - z);
    };
    expect(width(1)).toBeGreaterThan(0);
    expect(width(1)).toBeLessThan(width(0.43) / 10);
  });

  it("keeps film triangles nondegenerate and outward oriented at rest", () => {
    const { body, film } = createS42SkinGeometry();
    const point = (index: number) => body.vertices.subarray(index * 6, index * 6 + 3);
    for (let i = 0; i < film.indices.length; i += 3) {
      const [a, b, c] = [...film.indices.subarray(i, i + 3)].map(point);
      const [ux, uy, uz] = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
      const [vx, vy, vz] = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
      const dot =
        (uy * vz - uz * vy) * a[0] + (uz * vx - ux * vz) * a[1] + (ux * vy - uy * vx) * a[2];
      expect(dot).toBeGreaterThan(1e-6);
    }
  });

  it("assembles shared travel and root handling with the same seam mask on both open cases", () => {
    const body = previewShape(ORB_VERTEX, "seamed-films");
    const vertex = previewPeelVertex(PEEL_VERTEX, "seamed-films", true);
    const fragment = previewPeelOptics(PEEL_FRAGMENT, "seamed-films", true);
    const joinedBody = patchS42SkinShader(body, "shared-open");
    const joinedFilm = patchS42SkinShader(vertex, "shared-open");
    expect(joinedBody).toContain("direction=s42TravelDirection(a_position)");
    expect(joinedFilm).toContain("direction=s42TravelDirection(a_direction)");
    expect(joinedFilm).toContain("position=t==-1. ? body : body+direction*altitude");
    expect(joinedFilm).toContain("localNormal=livingBodyNormal(direction,position");
    expect(joinedFilm.match(/void main\(\)/g)).toHaveLength(1);
    expect(patchS42SkinShader(body, "ribbon")).toBe(joinedBody);
    expect(patchS42SkinShader(body, "continuous")).toContain("position += n*s41ClosedLift(n)");
    const masked = patchS42SkinShader(fragment, "shared-open");
    expect(masked).toBe(patchS42SkinShader(fragment, "ribbon"));
    const mask = masked.indexOf("alpha*=smoothstep(.0008,.012,v_seam_gap)");
    expect(mask).toBeGreaterThan(0);
    expect(masked.indexOf("if(u_depth_only)")).toBeGreaterThan(mask);
    expect(patchS42SkinShader(fragment, "continuous")).toBe(fragment);
  });
});
