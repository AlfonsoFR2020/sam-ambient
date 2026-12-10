import type { MotionEvaluator } from "../../src/visual-engine/motion";
import { RENDER_BUDGETS } from "../../src/visual-engine/quality";
import type { VisualEngineSettings } from "../../src/visual-engine/types";
import { WebGLBackend } from "../../src/visual-engine/webgl";
import { seed } from "./s24-visual-comparison";
import {
  captureS41ContinuousSkin,
  chart,
  profile,
  replaceOnce,
  s41SkinLift,
  smooth,
} from "./s41-continuous-skin";

export const s42SkinProfile = profile;
const high = RENDER_BUDGETS.high;
const alongSegments = 35;
const transverseSegments = 4;
const root = [-0.5, 0, Math.sqrt(0.75)] as const;
const forward = [root[2], 0, 0.5] as const;
const width = (s: number) =>
  profile.halfWidth * (0.8 + 0.2 * smooth(0, 0.35, s)) * (1 - 0.92 * smooth(0.43, 1, s));
const latitudeAt = (s: number, t: number) => profile.bend * s * s + width(s) * t;

function direction(lon: number, lat: number): readonly [number, number, number] {
  const c = Math.cos(lat);
  return [
    c * (Math.cos(lon) * root[0] + Math.sin(lon) * forward[0]),
    Math.sin(lat),
    c * (Math.cos(lon) * root[2] + Math.sin(lon) * forward[2]),
  ];
}

export function s42ChartDirection(s: number, t: number) {
  return direction(profile.length * s, latitudeAt(s, t));
}

export function s42Gap(s: number, t: number, pulse: number): number {
  return s41SkinLift(s, t, false, pulse);
}

/** Index the open chart and uncut body against a single vertex array. The
 * common root is a three-face join: the opaque substrate continues under the
 * film. Its equatorial sample row follows the curved root in parameter space.
 */
export function createS42SkinGeometry() {
  const columns = high.sphereLongitude;
  const rows = high.sphereLatitude;
  const left = Math.floor((columns - alongSegments) / 2);
  const right = left + alongSegments;
  const vertices: number[] = [];
  const bodyIndices: number[] = [];
  const filmIndices: number[] = [];
  const roots: number[] = [];
  const freeEdge: number[] = [];
  const append = (point: readonly [number, number, number]) => {
    const index = vertices.length / 6;
    vertices.push(...point, ...point);
    return index;
  };
  const longitudes = Array.from({ length: columns + 1 }, (_, x) =>
    x < left
      ? -Math.PI * (1 - x / left)
      : x <= right
        ? (profile.length * (x - left)) / alongSegments
        : profile.length + ((Math.PI - profile.length) * (x - right)) / (columns - right),
  );
  for (let y = 0; y <= rows; y++) {
    const lat = (y / rows - 0.5) * Math.PI;
    for (const [x, lon] of longitudes.entries()) {
      const shift =
        x < left
          ? latitudeAt(0, -1) * smooth(-0.4, 0, lon)
          : x <= right
            ? latitudeAt((x - left) / alongSegments, -1)
            : latitudeAt(1, -1) * (1 - smooth(profile.length, profile.length + 0.4, lon));
      const index = append(direction(lon, lat + (1 - Math.abs(2 * lat) / Math.PI) * shift));
      if (y === rows / 2 && x >= left && x <= right) roots.push(index);
      if (x === columns || y === rows) continue;
      const nextRow = index + columns + 1;
      if (y > 0) bodyIndices.push(index, index + 1, nextRow);
      if (y < rows - 1) bodyIndices.push(index + 1, nextRow + 1, nextRow);
    }
  }
  const panel = roots.map((rootIndex, i) => {
    const s = i / alongSegments;
    const across = [rootIndex];
    for (let j = 1; j <= transverseSegments; j++) {
      const index = append(s42ChartDirection(s, -1 + (2 * j) / transverseSegments));
      across.push(index);
      if (j === transverseSegments) freeEdge.push(index);
    }
    return across;
  });
  for (let i = 0; i < alongSegments; i++) {
    for (let j = 0; j < transverseSegments; j++) {
      const a = panel[i][j];
      const b = panel[i + 1][j];
      const c = panel[i][j + 1];
      const d = panel[i + 1][j + 1];
      filmIndices.push(a, b, c, c, b, d);
    }
  }
  return {
    body: { vertices: new Float32Array(vertices), indices: new Uint16Array(bodyIndices) },
    film: {
      indices: new Uint16Array(filmIndices),
      ranges: [
        { center: s42ChartDirection(profile.crest, 0), offset: 0, count: filmIndices.length },
      ],
    },
    roots,
    freeEdge,
  };
}

const travelDirection = `
vec3 s42TravelDirection(vec3 n) {
  float c=cos(s41Travel()),s=sin(s41Travel());
  return normalize(vec3(c*n.x+s*n.z,n.y,c*n.z-s*n.x));
}
`;

const sharedPeel = `
vec2 s42Coordinates(vec3 n) {
  float s=clamp(atan(dot(n,S41_FORWARD),dot(n,S41_ROOT))/S41_LENGTH,0.,1.);
  float t=clamp((asin(clamp(n.y,-1.,1.))-S41_BEND*s*s)/s41Width(s),-1.,1.);
  if(t < -.99999) t=-1.;
  return vec2(s,t);
}
vec3 s42FilmPoint(float s,float t) {
  return ribbonPoint(s41Direction(s,t),ribbonAltitude(s41Lift(s,t,false)));
}
void main(){
  vec2 chart=s42Coordinates(a_direction);
  float q=chart.x,t=chart.y;
  vec3 direction=s42TravelDirection(a_direction);
  float lift=s41Lift(q,t,false);
  // Keep the normal preview contract and its uniform locations valid. The
  // standard preview tuning excludes this diagnostic-only branch.
  float gap=u_preview_tuning.x<0. ? ribbonLift(q,t,.5)+ribbonClearance(q) : lift;
  float altitude=ribbonAltitude(gap);
  vec3 body=livingBodyPoint(direction,u_radius,u_breath_phase,u_ripple_phase,u_deformation,u_ripple);
  vec3 position=t==-1. ? body : body+direction*altitude;
  vec3 localNormal;
  if(t==-1.) {
    localNormal=livingBodyNormal(direction,position,u_radius,u_breath_phase,u_ripple_phase,u_deformation,u_ripple);
  } else {
    vec3 ds=s42FilmPoint(min(1.,q+.003),t)-s42FilmPoint(max(0.,q-.003),t);
    vec3 dt=s42FilmPoint(q,min(1.,t+.004))-s42FilmPoint(q,max(-1.,t-.004));
    vec3 derivative=cross(ds,dt);
    localNormal=dot(derivative,derivative)>1.e-14 ? normalize(derivative) : direction;
  }
  v_air_distance=vec2(altitude,gap-altitude);
  v_transverse=t;
  v_ribbon_width=${profile.halfWidth};
`;

type SkinTreatment = "body" | "ribbon" | "continuous" | "shared-open";

export function patchS42SkinShader(source: string, treatment: SkinTreatment): string {
  const bodyPoint = "vec3 livingBodyPoint(";
  const ribbonDirection = "vec3 ribbonDirection(float s,float t,float shoulder) {";
  const ribbonLift = "float ribbonLift(float s,float t,float shoulder) {";
  if (source.includes("in vec3 a_normal;")) {
    source = replaceOnce(source, bodyPoint, `${chart}\n${travelDirection}\n${bodyPoint}`);
    source = replaceOnce(
      source,
      "precision highp float;",
      "precision highp float;\ninvariant gl_Position;",
    );
    source = replaceOnce(
      source,
      "  vec3 position=livingBodyPoint(a_position,",
      "  vec3 direction=s42TravelDirection(a_position);\n  vec3 position=livingBodyPoint(direction,",
    );
    source = replaceOnce(source, "livingBodyNormal(a_normal,", "livingBodyNormal(direction,");
    source = replaceOnce(source, "v_object_direction=a_normal;", "v_object_direction=direction;");
    if (treatment === "continuous") {
      const bodyScale = "  position.y *= 1.06;";
      source = replaceOnce(source, bodyScale, `${bodyScale}\n  position += n*s41ClosedLift(n);`);
    }
  } else if (treatment === "ribbon" && source.includes(ribbonDirection)) {
    source = replaceOnce(source, bodyPoint, `${chart}\n${bodyPoint}`);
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
  } else if (treatment === "shared-open" && source.includes(ribbonDirection)) {
    source = replaceOnce(source, bodyPoint, `${chart}\n${travelDirection}\n${bodyPoint}`);
    const start = source.indexOf("void main(){");
    const end = source.indexOf("  mat3 rotation=", start);
    if (start < 0 || end < 0) throw new Error("S42 shared film shader main changed");
    source = source.slice(0, start) + sharedPeel + source.slice(end);
  }
  if (
    (treatment === "ribbon" || treatment === "shared-open") &&
    source.includes("in float v_seam_gap;")
  ) {
    const alpha = "  alpha*=min(1.,";
    // Suppress both depth and color at the zero-gap region. Compare the
    // same seam coverage on both open cases; the topology differs.
    source = replaceOnce(source, alpha, `  alpha*=smoothstep(.0008,.012,v_seam_gap);\n${alpha}`);
  }
  return source;
}

export function createS42SkinBackend(
  canvas: HTMLCanvasElement,
  gl: WebGL2RenderingContext,
  settings: VisualEngineSettings,
  motion: MotionEvaluator,
  treatment: SkinTreatment,
) {
  const { body, film } = createS42SkinGeometry();
  const shaderSource = gl.shaderSource;
  let patched = 0;
  gl.shaderSource = (shader, source) => {
    const updated = patchS42SkinShader(source, treatment);
    if (updated !== source) patched++;
    shaderSource.call(gl, shader, updated);
  };
  try {
    const open = treatment === "ribbon" || treatment === "shared-open";
    const backend = new WebGLBackend(
      canvas,
      gl,
      { ...high, peels: open ? 1 : 0, skinClearance: 0, particles: 0 },
      settings,
      seed,
      motion,
      "living-connected",
      undefined,
      "seamed-films",
      { body, film: treatment === "shared-open" ? film : undefined },
    );
    if (patched !== (open ? 3 : 1)) {
      backend.dispose();
      throw new Error(`S42 ${treatment}: unexpected shader count ${patched}`);
    }
    return backend;
  } finally {
    gl.shaderSource = shaderSource;
  }
}

export function captureS42OpenSkin() {
  const result = captureS41ContinuousSkin({ createBackend: createS42SkinBackend });
  return {
    ...result,
    metadata: {
      ...result.metadata,
      topology: "Shared vertex buffer and root indices, separate body and film passes",
      controls: "Matched body tessellation and suppression of the near-zero gap in both open cases",
    },
  };
}
