import type { MotionEvaluator } from "../../src/visual-engine/motion";
import { RENDER_BUDGETS } from "../../src/visual-engine/quality";
import { DEFAULT_LIVING_PREVIEW_TUNING } from "../../src/visual-engine/types";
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
} from "./s24-visual-comparison";
import { replaceOnce } from "./s41-continuous-skin";
import { visualInput } from "./visual-identity-II";

const maxGap = 0.32;
const normalScale = 1.3;
const sideScale = 0.65;
const epsilon = 0.000001;
const treatmentUniform = "u_s46_finite_pocket";

/** Project a ray through an approximate elliptical cross-section. The vertical
 * distance is bounded by the local gap. The lateral distance is measured from
 * the sample toward the narrower side wall with a soft transition at grazing.
 */
export function s43MistPath(gap: number, wall: number, incidence: number) {
  const thickness = Math.min(maxGap, Math.max(0, gap));
  const normalDistance = normalScale * thickness;
  const sideDistance = Math.min(Math.max(0, wall), sideScale * thickness);
  const facing = Math.min(1, Math.abs(incidence));
  const along = Math.sqrt(Math.max(0, 1 - facing * facing));
  return (
    (normalDistance * sideDistance) /
    Math.max(epsilon, Math.hypot(sideDistance * facing, normalDistance * along))
  );
}

export function patchS43MistShader(source: string): string {
  const vertexDistance = "out vec2 v_air_distance;";
  if (source.includes(vertexDistance)) {
    const distanceAssignment = "  v_air_distance=vec2(altitude,gap-altitude);";
    return replaceOnce(
      replaceOnce(source, vertexDistance, `${vertexDistance}\nout float v_pocket_wall;`),
      distanceAssignment,
      `${distanceAssignment}
  // The existing transverse finite difference estimates the local width of
  // this proxy layer, including the diffusion-dependent spread.
  float dtSpan=min(1.,t+.004)-max(-1.,t-.004);
  v_pocket_wall=u_lift_volume>0 ? length(dt)*(1.-abs(t))/max(dtSpan,${epsilon}) : 0.;`,
    );
  }
  const fragmentDistance = "in vec2 v_air_distance;";
  if (!source.includes(fragmentDistance)) return source;
  const angleOnly = `    float pocketFacing=smoothstep(.10,.56,abs(normalize(v_normal).z));
    float pathLength=gap*mix(.30,1.30,pocketFacing);`;
  return replaceOnce(
    replaceOnce(
      source,
      fragmentDistance,
      `${fragmentDistance}\nin float v_pocket_wall;\nuniform bool ${treatmentUniform};`,
    ),
    angleOnly,
    `${angleOnly}
    if(${treatmentUniform}){
    float thickness=clamp(gap,0.,${maxGap});
    float normalDistance=${normalScale}*thickness;
    float sideDistance=clamp(v_pocket_wall,0.,${sideScale}*thickness);
    float facing=clamp(abs(v_normal.z)/max(length(v_normal),${epsilon}),0.,1.);
    float along=sqrt(max(0.,1.-facing*facing));
    pathLength=normalDistance*sideDistance/max(${epsilon},
      length(vec2(sideDistance*facing,normalDistance*along)));
    }`,
  );
}

const samplesToDraw = [
  { setting: "clear", density: 0, diffusion: 0.25 },
  { setting: "clear-wide", density: 0, diffusion: 0.75 },
  { setting: "pocket", density: 0.6, diffusion: 0.25 },
  { setting: "spread", density: 0.6, diffusion: 0.75 },
  { setting: "dense", density: 1, diffusion: 0.25 },
];

export function captureS43MistPocket() {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2", {
    alpha: true,
    antialias: true,
    depth: true,
    premultipliedAlpha: true,
    preserveDrawingBuffer: true,
  });
  if (!gl) throw new Error("S43 optical-path comparison requires WebGL2");
  const frame = comparisonFrame(comparisonIdle(), stills[2].ms);
  const motion = { evaluate: () => frame } as unknown as MotionEvaluator;
  const references = new Map<string, Uint8Array>();
  const samples = [];
  const shots: { name: string; png: string }[] = [];
  let renderer: string | undefined;
  for (const quality of ["high", "medium"] as const) {
    const views: readonly View[] = quality === "high" ? ["rim", "south"] : ["south"];
    const settings =
      quality === "high"
        ? samplesToDraw
        : samplesToDraw.filter(
            ({ setting }) => setting === "clear" || setting === "spread" || setting === "dense",
          );
    const shaderSource = gl.shaderSource;
    const useProgram = gl.useProgram;
    const uniformLocations = new WeakMap<WebGLProgram, WebGLUniformLocation | null>();
    let patched = 0;
    let finite = false;
    gl.shaderSource = (shader, source) => {
      const updated = patchS43MistShader(source);
      if (updated !== source) patched++;
      shaderSource.call(gl, shader, updated);
    };
    const backend = (() => {
      try {
        return new WebGLBackend(
          canvas,
          gl,
          RENDER_BUDGETS[quality],
          comparisonSettings,
          seed,
          motion,
          "living-connected",
          undefined,
          "seamed-films",
        );
      } finally {
        gl.shaderSource = shaderSource;
      }
    })();
    gl.useProgram = (program) => {
      useProgram.call(gl, program);
      if (!program) return;
      if (!uniformLocations.has(program)) {
        uniformLocations.set(program, gl.getUniformLocation(program, treatmentUniform));
      }
      const location = uniformLocations.get(program);
      if (location) gl.uniform1i(location, Number(finite));
    };
    try {
      if (patched !== (quality === "high" ? 2 : 0)) {
        throw new Error("S43 atmosphere shader anchors changed");
      }
      renderer = backend.browserRenderer;
      backend.resize(size, size, dpr);
      backend.update(visualInput(baseMs));
      for (const treatment of ["current", "finite-pocket"] as const) {
        finite = treatment === "finite-pocket";
        for (const view of views) {
          backend.setObjectOrientation(orientation(view));
          let clear: Uint8Array | undefined;
          for (const { setting, density, diffusion } of settings) {
            backend.configure({
              ...comparisonSettings,
              previewTuning: { ...DEFAULT_LIVING_PREVIEW_TUNING, atmosphere: density, diffusion },
            });
            backend.render(baseMs);
            const image = new Uint8Array(size * size * 4);
            gl.readPixels(0, 0, size, size, gl.RGBA, gl.UNSIGNED_BYTE, image);
            const key = `${quality}-${view}-${setting}`;
            clear ??= image;
            if (treatment === "current") references.set(key, image);
            const current = references.get(key);
            if (!current) throw new Error(`Missing S43 matched reference ${key}`);
            samples.push({
              treatment,
              quality,
              view,
              setting,
              density,
              diffusion,
              againstCurrent: pixelDelta(current, image),
              againstClear: pixelDelta(clear, image),
            });
            if (quality === "high" && setting !== "clear-wide") {
              shots.push({ name: `${treatment}-${key}`, png: canvas.toDataURL() });
            }
          }
        }
        const error = gl.getError();
        if (gl.isContextLost() || error !== gl.NO_ERROR)
          throw new Error(`S43 ${treatment}: WebGL error ${error}`);
      }
    } finally {
      gl.useProgram = useProgram;
      backend.dispose();
    }
  }
  return {
    metadata: {
      renderer,
      seed,
      size,
      dpr,
      phase: stills[2].phase,
      samples,
      controlNote:
        "Matched Seamed films, two atmosphere layers, one compiled program per tier, fixed pose, no particles",
      geometryNote: "Local elliptical path approximation using gap and transverse wall distance",
    },
    shots,
  };
}
