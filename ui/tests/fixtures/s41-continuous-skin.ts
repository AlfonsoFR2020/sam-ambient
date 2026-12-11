import type { MotionEvaluator } from "../../src/visual-engine/motion";
import { RENDER_BUDGETS } from "../../src/visual-engine/quality";
import {
  DEFAULT_LIVING_PREVIEW_TUNING,
  type VisualEngineSettings,
} from "../../src/visual-engine/types";
import { WebGLBackend } from "../../src/visual-engine/webgl";
import {
  baseMs,
  comparisonFrame,
  comparisonIdle,
  comparisonSettings,
  dpr,
  orientation,
  pixelDelta,
  seed,
  size,
  stills,
  type View,
  viewNames,
} from "./s24-visual-comparison";
import { visualInput } from "./visual-identity-II";

export type SkinCase = "body" | "ribbon" | "continuous";

// Both treatments use the same chart, peak, pulse and approaching flank.
// The closed patch returns to the body on both flanks. The independent ribbon
// keeps one elevated free edge. A single radial graph cannot reproduce it.
export const profile = {
  length: 1.15,
  halfWidth: 0.105,
  bend: 0.13,
  peak: 0.14,
  crest: 0.61,
  flank: 0.35,
};

export const smooth = (left: number, right: number, value: number) => {
  const clamped = Math.max(0, Math.min(1, (value - left) / (right - left)));
  return clamped * clamped * (3 - 2 * clamped);
};

export function s41SkinLift(progress: number, across: number, closed: boolean, pulse: number) {
  const span = smooth(0, profile.crest, progress) * (1 - smooth(profile.crest, 1, progress));
  const flank = smooth(-1, profile.flank, across);
  const returnToSkin = closed ? 1 - smooth(profile.flank, 1, across) : 1;
  return (
    profile.peak * (0.82 + 0.18 * Math.max(0, Math.min(1, pulse))) * span * flank * returnToSkin
  );
}

export const chart = `
const vec3 S41_ROOT=vec3(-.5,0.,.866025404);
const vec3 S41_FORWARD=vec3(.866025404,0.,.5);
const vec3 S41_SIDE=vec3(0.,1.,0.);
const float S41_LENGTH=${profile.length};
const float S41_BEND=${profile.bend};
float s41Travel() { return .14*dot(u_morph_lobes[0].xyz,S41_FORWARD); }
float s41Width(float s) {
  return ${profile.halfWidth}*(.8+.2*smoothstep(0.,.35,s))*mix(1.,.08,smoothstep(.43,1.,s));
}
vec3 s41Direction(float s,float t) {
  float along=s41Travel()+S41_LENGTH*s;
  float across=S41_BEND*s*s+s41Width(s)*t;
  return normalize(cos(across)*(cos(along)*S41_ROOT+sin(along)*S41_FORWARD)+sin(across)*S41_SIDE);
}
float s41Lift(float s,float t,bool closed) {
  float span=smoothstep(0.,${profile.crest},s)*(1.-smoothstep(${profile.crest},1.,s));
  float flank=smoothstep(-1.,${profile.flank},t);
  float returnToSkin=closed ? 1.-smoothstep(${profile.flank},1.,t) : 1.;
  float pulse=.82+.18*clamp(u_morph_lobes[0].w,0.,1.);
  return ${profile.peak}*pulse*span*flank*returnToSkin;
}
float s41ClosedLift(vec3 n) {
  // Outside the forward semicircle this chart has no support. This also keeps
  // the two-argument atan away from the pole, where both projections vanish.
  float rootProjection=dot(n,S41_ROOT);
  if (rootProjection<=0.) return 0.;
  float along=(atan(dot(n,S41_FORWARD),rootProjection)-s41Travel())/S41_LENGTH;
  if (along<=0. || along>=1.) return 0.;
  float across=(asin(clamp(dot(n,S41_SIDE),-1.,1.))-S41_BEND*along*along)/s41Width(along);
  return s41Lift(along,across,true);
}
`;

export function replaceOnce(source: string, anchor: string, replacement: string) {
  if (source.indexOf(anchor) === -1 || source.indexOf(anchor) !== source.lastIndexOf(anchor))
    throw new Error(`S41 chart shader anchor changed: ${anchor}`);
  return source.replace(anchor, replacement);
}

export function createS41SkinBackend(
  canvas: HTMLCanvasElement,
  gl: WebGL2RenderingContext,
  settings: VisualEngineSettings,
  motion: MotionEvaluator,
  treatment: SkinCase,
) {
  const shaderSource = gl.shaderSource;
  let patched = 0;
  gl.shaderSource = (shader, source) => {
    const bodyPoint = "vec3 livingBodyPoint(";
    const ribbonDirection = "vec3 ribbonDirection(float s,float t,float shoulder) {";
    const ribbonLift = "float ribbonLift(float s,float t,float shoulder) {";
    if (treatment === "continuous" && source.includes("in vec3 a_normal;")) {
      source = replaceOnce(source, bodyPoint, `${chart}\n${bodyPoint}`);
      const bodyScale = "  position.y *= 1.06;";
      source = replaceOnce(source, bodyScale, `${bodyScale}\n  position += n*s41ClosedLift(n);`);
      patched++;
    } else if (treatment === "ribbon" && source.includes(ribbonDirection)) {
      source = replaceOnce(source, bodyPoint, `${chart}\n${bodyPoint}`);
      // Keep the existing backend's uniforms live on the unused, negative-
      // tuning path. Every real setting is non-negative.
      source = replaceOnce(
        source,
        ribbonDirection,
        `${ribbonDirection}\n  if (u_preview_tuning.x >= 0.) return s41Direction(s,t);`,
      );
      source = replaceOnce(
        source,
        ribbonLift,
        `${ribbonLift}\n  if (u_preview_tuning.x >= 0.) return s41Lift(s,t,false);`,
      );
      patched++;
    }
    shaderSource.call(gl, shader, source);
  };
  try {
    const backend = new WebGLBackend(
      canvas,
      gl,
      {
        ...RENDER_BUDGETS.high,
        peels: treatment === "ribbon" ? 1 : 0,
        skinClearance: 0,
        particles: 0,
      },
      settings,
      seed,
      motion,
      "living-connected",
      undefined,
      "seamed-films",
    );
    if (patched !== (treatment === "body" ? 0 : 1)) {
      backend.dispose();
      throw new Error(`S41 ${treatment}: unexpected shader count ${patched}`);
    }
    return backend;
  } finally {
    gl.shaderSource = shaderSource;
  }
}

export const s41Settings = {
  ...comparisonSettings,
  previewTuning: { ...DEFAULT_LIVING_PREVIEW_TUNING, atmosphere: 0 },
};

function coverage(body: Uint8Array, treatment: Uint8Array) {
  let overBody = 0;
  let outsideBody = 0;
  let awayFromBody = 0;
  let bodyCoverageLost = 0;
  const distance = 6;
  for (let index = 0; index < body.length; index += 4) {
    const baselineAlpha = body[index + 3];
    const treatmentAlpha = treatment[index + 3];
    if (baselineAlpha >= 250 && treatmentAlpha < 250) bodyCoverageLost++;
    if (baselineAlpha >= 250 && treatmentAlpha >= 250) {
      const colorDelta = Math.max(
        Math.abs(treatment[index] - body[index]),
        Math.abs(treatment[index + 1] - body[index + 1]),
        Math.abs(treatment[index + 2] - body[index + 2]),
      );
      if (colorDelta >= 12) overBody++;
    }
    if (baselineAlpha >= 5 || treatmentAlpha < 12) continue;
    outsideBody++;
    const x = (index / 4) % size;
    const y = Math.floor(index / 4 / size);
    let hasNearbyBody = false;
    for (let dy = -distance; dy <= distance && !hasNearbyBody; dy++) {
      const row = y + dy;
      if (row < 0 || row >= size) continue;
      for (let dx = -distance; dx <= distance; dx++) {
        const col = x + dx;
        if (col >= 0 && col < size && body[4 * (row * size + col) + 3] >= 5) {
          hasNearbyBody = true;
          break;
        }
      }
    }
    if (!hasNearbyBody) awayFromBody++;
  }
  return { overBody, outsideBody, awayFromBody, bodyCoverageLost, nearBodyRadiusPx: distance };
}

interface SharedSkinComparison {
  createBackend: (
    canvas: HTMLCanvasElement,
    gl: WebGL2RenderingContext,
    settings: VisualEngineSettings,
    motion: MotionEvaluator,
    treatment: SkinCase | "shared-open",
  ) => WebGLBackend;
}

export function captureS41ContinuousSkin(comparison?: SharedSkinComparison) {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2", {
    alpha: true,
    antialias: true,
    depth: true,
    premultipliedAlpha: true,
    preserveDrawingBuffer: true,
  });
  if (!gl) throw new Error("S41 continuous skin requires WebGL2");
  const idle = comparisonIdle();
  let current = idle;
  const motion = { evaluate: () => current } as unknown as MotionEvaluator;
  const shots: { name: string; png: string }[] = [];
  const baseline = new Map<string, Uint8Array>();
  const samples = [];
  const sequenceMs = comparison
    ? Array.from({ length: 25 }, (_, index) => index * 425)
    : Array.from({ length: 61 }, (_, index) => index * 170);
  const columns = 6;
  const groups = 12;
  const tileSize = 192;
  const settings = { ...s41Settings };
  let renderer: string | undefined;

  const treatments: readonly SkinCase[] = ["body", "ribbon", "continuous"];
  for (const treatment of comparison ? ([...treatments, "shared-open"] as const) : treatments) {
    const backend = comparison
      ? comparison.createBackend(canvas, gl, settings, motion, treatment)
      : createS41SkinBackend(canvas, gl, settings, motion, treatment as SkinCase);
    const draw = (view: View, ms: number) => {
      current = comparisonFrame(idle, ms);
      backend.setObjectOrientation(orientation(view));
      backend.render(baseMs);
    };
    const pixels = () => {
      const rgba = new Uint8Array(size * size * 4);
      gl.readPixels(0, 0, size, size, gl.RGBA, gl.UNSIGNED_BYTE, rgba);
      return rgba;
    };
    const shot = (name: string, element = canvas) => shots.push({ name, png: element.toDataURL() });
    try {
      renderer = backend.browserRenderer;
      backend.resize(size, size, dpr);
      backend.update(visualInput(baseMs));
      for (const view of viewNames) {
        for (const { phase, ms } of stills) {
          draw(view, ms);
          const sample = pixels();
          const id = `${view}-${phase}`;
          if (treatment === "body") baseline.set(id, sample);
          else {
            const body = baseline.get(id);
            if (!body) throw new Error(`Missing S41 reference ${id}`);
            samples.push({
              treatment,
              view,
              phase,
              ms,
              ...coverage(body, sample),
              ...pixelDelta(body, sample),
            });
          }
          if (phase === "merger" || (treatment !== "body" && view === "rim"))
            shot(`${treatment}-${id}`);
        }
      }
      if (treatment !== "body") {
        for (let start = 0; start < sequenceMs.length; start += groups) {
          const moments = sequenceMs.slice(start, start + groups);
          const sheet = document.createElement("canvas");
          sheet.width = columns * tileSize;
          sheet.height = Math.ceil(moments.length / columns) * tileSize;
          const context = sheet.getContext("2d");
          if (!context) throw new Error("S41 sequence requires a 2D contact sheet");
          for (const [index, ms] of moments.entries()) {
            draw("rim", ms);
            context.drawImage(
              canvas,
              (index % columns) * tileSize,
              Math.floor(index / columns) * tileSize,
              tileSize,
              tileSize,
            );
          }
          shot(`${treatment}-rim-motion-${start / groups + 1}`, sheet);
        }
      }
      const error = gl.getError();
      if (gl.isContextLost() || error !== gl.NO_ERROR)
        throw new Error(`S41 ${treatment}: WebGL error ${error}`);
    } finally {
      backend.dispose();
    }
  }
  return {
    metadata: {
      renderer,
      size,
      dpr,
      seed,
      profile,
      settings,
      contextAttributes: gl.getContextAttributes(),
      samples,
      sequence: { view: "rim", sequenceMs, columns, groups, tileSize },
      coverageCaveat:
        "Changes are projected pixels, not evidence of physical detachment or owner acceptance.",
    },
    shots,
  };
}
