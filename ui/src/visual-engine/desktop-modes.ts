import {
  type MaterialFamily,
  type PaletteChoice,
  selectMaterialFamily,
} from "./experimental-palettes";
import type { IndexedGeometry } from "./geometry";
import { lavaFragment } from "./lava-material";
import { LIVING_MATERIAL_GLSL } from "./living-material";
import { type Color, paletteBank } from "./palette";
import { synthwaveFragment } from "./synthwave-material";

/** Closed, constructor-only experiment. Never a persisted owner preference. */
export type DesktopMode =
  | "living-connected"
  | "gold-experimental"
  | "wireframe-experimental"
  | "lava-experimental"
  | "synthwave-experimental";
export function desktopMode(value: unknown = "living-connected"): DesktopMode {
  if (
    value === "living-connected" ||
    value === "gold-experimental" ||
    value === "wireframe-experimental" ||
    value === "lava-experimental" ||
    value === "synthwave-experimental"
  )
    return value;
  throw new RangeError("Unsupported desktop visual mode");
}
export const GOLD_BANK: readonly Color[] = Object.freeze([
  [0.19, 0.075, 0.018],
  [0.72, 0.38, 0.08],
  [1, 0.76, 0.31],
  [0.43, 0.19, 0.035],
]);
export function goldPigment(phase: number, broad: number): Color {
  if (!Number.isFinite(phase) || !Number.isFinite(broad))
    throw new RangeError("Finite gold inputs required");
  const bank = paletteBank(GOLD_BANK, phase);
  const factor = 0.55 + 0.45 * Math.max(0, Math.min(1, broad));
  return bank.map((v) => v * factor) as unknown as Color;
}
// Preserve the complete shared lighting/field uniform contract, including palette
// phases. Gold changes the material response, not geometry or animation clocks.
const goldMaterial = LIVING_MATERIAL_GLSL.replace(
  "return LivingPigment(paletteColor(field.broad,field.medium,field.palette,cool),cool);",
  `vec3 source=paletteColor(field.broad,field.medium,field.palette,cool);
  float metal=clamp(.55*field.broad+.30*field.medium+.15*dot(source,vec3(.2126,.7152,.0722)),0.,1.);
  const vec3 bank[4]=vec3[4](vec3(.19,.075,.018),vec3(.72,.38,.08),vec3(1.,.76,.31),vec3(.43,.19,.035));
  float turn=fract(u_palette_phase.x/6.28318530718)*4.;
  int index=int(floor(turn)); float t=fract(turn); t=t*t*(3.-2.*t);
  vec3 gold=mix(bank[index],bank[(index+1)%4],t)*(.55+.45*clamp(field.broad,0.,1.))*(.85+.15*metal);
  return LivingPigment(gold,.12*cool);`,
).replace("12.+26.*smoothness", "28.+34.*smoothness");
if (goldMaterial === LIVING_MATERIAL_GLSL || !goldMaterial.includes("vec3 gold="))
  throw new Error("Gold material contract changed");
export function resolveDesktopPalette(
  mode: DesktopMode,
  choice?: PaletteChoice,
): MaterialFamily | undefined {
  desktopMode(mode);
  if (mode === "lava-experimental") return selectMaterialFamily("lava", choice);
  if (mode === "synthwave-experimental") return selectMaterialFamily("synthwave", choice);
  if (choice !== undefined)
    throw new RangeError("Palette variation is limited to Lava and Synthwave experiments");
  return undefined;
}
export function desktopFragment(
  source: string,
  mode: DesktopMode,
  family?: MaterialFamily,
): string {
  desktopMode(mode);
  if (mode === "lava-experimental")
    return lavaFragment(source, family ?? selectMaterialFamily("lava"));
  if (mode === "synthwave-experimental")
    return synthwaveFragment(source, family ?? selectMaterialFamily("synthwave"));
  if (mode === "living-connected") return source;
  if (mode === "wireframe-experimental")
    return source.replace(
      "pow(linear,vec3(1./2.2))",
      "mix(vec3(.12,.62,.76),pow(linear,vec3(1./2.2)),.25)",
    );
  if (!source.includes(LIVING_MATERIAL_GLSL)) throw new Error("Missing shared gold material");
  return source
    .replace(LIVING_MATERIAL_GLSL, goldMaterial)
    .replace(/vec3 glintColor=[^;]+;/g, "vec3 glintColor=vec3(1.,.82,.46);")
    .replace(/vec3 rimColor=[^;]+;/g, "vec3 rimColor=vec3(.62,.30,.06);");
}

/** Weld only coincident position+normal seam/pole vertices; preserve deformation.
 * Every non-degenerate triangle edge appears once, with original vertex indices.
 * No frame-time topology work. Only the sphere's six-float layout is accepted.
 */
export function topologyEdges(mesh: IndexedGeometry): IndexedGeometry {
  if (mesh.vertices.length % 6 || mesh.vertices.length / 6 > 65535 || mesh.indices.length % 3)
    throw new RangeError("Unsupported edge mesh");
  const canonical: number[] = [],
    points = new Map<string, number>();
  for (let i = 0; i < mesh.vertices.length / 6; i++) {
    const values = Array.from(mesh.vertices.subarray(i * 6, i * 6 + 6));
    if (!values.every(Number.isFinite)) throw new RangeError("Non-finite edge vertex");
    const key = values.map((v) => Math.round(v * 1e6)).join(":");
    const prior = points.get(key);
    canonical.push(prior ?? i);
    if (prior === undefined) points.set(key, i);
  }
  const seen = new Set<string>(),
    edges: number[] = [];
  for (let i = 0; i < mesh.indices.length; i += 3)
    for (const [a, b] of [
      [0, 1],
      [1, 2],
      [2, 0],
    ]) {
      const x = canonical[mesh.indices[i + a]],
        y = canonical[mesh.indices[i + b]];
      if (x === undefined || y === undefined) throw new RangeError("Invalid edge index");
      if (x === y) continue;
      const lo = Math.min(x, y),
        hi = Math.max(x, y),
        key = `${lo}:${hi}`;
      if (!seen.has(key)) {
        seen.add(key);
        edges.push(lo, hi);
      }
    }
  return { vertices: mesh.vertices, indices: new Uint16Array(edges) };
}
