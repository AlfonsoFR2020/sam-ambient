import type { Color } from "./palette";

export type MaterialKind = "lava" | "synthwave";
export interface PaletteChoice {
  readonly seed?: number;
  readonly family?: string;
}
export interface MaterialFamily {
  readonly id: string;
  readonly colors: readonly Color[];
}
const family = (id: string, colors: Color[]): MaterialFamily =>
  Object.freeze({ id, colors: Object.freeze(colors.map((c) => Object.freeze(c))) });
const LAVA = Object.freeze([
  family("basalt-amber", [
    [0.012, 0.008, 0.007],
    [0.32, 0.018, 0.004],
    [0.95, 0.24, 0.012],
    [1, 0.74, 0.25],
  ]),
  family("iron-copper", [
    [0.014, 0.006, 0.012],
    [0.29, 0.012, 0.018],
    [0.85, 0.14, 0.035],
    [1, 0.55, 0.21],
  ]),
  family("sulfur-gold", [
    [0.008, 0.012, 0.01],
    [0.3, 0.035, 0.003],
    [0.93, 0.36, 0.008],
    [1, 0.85, 0.32],
  ]),
]);
const SYNTH = Object.freeze([
  family("neon-dusk", [
    [0.014, 0.006, 0.036],
    [0.32, 0.012, 0.45],
    [0.025, 0.42, 0.63],
    [0.85, 0.035, 0.38],
  ]),
  family("midnight-cyan", [
    [0.006, 0.012, 0.036],
    [0.12, 0.025, 0.44],
    [0.015, 0.62, 0.55],
    [0.65, 0.04, 0.62],
  ]),
  family("sunset-grid", [
    [0.025, 0.005, 0.028],
    [0.4, 0.018, 0.3],
    [0.035, 0.25, 0.7],
    [0.95, 0.14, 0.26],
  ]),
]);
export function materialFamilies(kind: MaterialKind): readonly MaterialFamily[] {
  if (kind !== "lava" && kind !== "synthwave") throw new RangeError("Unsupported palette kind");
  return kind === "lava" ? LAVA : SYNTH;
}
export function selectMaterialFamily(kind: MaterialKind, choice?: PaletteChoice): MaterialFamily {
  const families = materialFamilies(kind);
  if (choice === undefined) return families[0];
  if (
    choice === null ||
    typeof choice !== "object" ||
    Array.isArray(choice) ||
    Object.keys(choice).some((k) => k !== "family" && k !== "seed")
  )
    throw new RangeError("Invalid experimental palette choice");
  if (choice.family !== undefined && choice.seed !== undefined)
    throw new RangeError("Choose explicit family or seed, not both");
  if (choice.family !== undefined) {
    const f = families.find((v) => v.id === choice.family);
    if (!f) throw new RangeError("Unsupported material family");
    return f;
  }
  if (choice.seed === undefined)
    throw new RangeError("Palette choice needs a family or uint32 seed");
  if (!Number.isInteger(choice.seed) || choice.seed < 0 || choice.seed > 0xffffffff)
    throw new RangeError("Palette seed must be uint32");
  let n = choice.seed >>> 0;
  n ^= n << 13;
  n ^= n >>> 17;
  n ^= n << 5;
  return families[(n >>> 0) % families.length];
}
/** Source only, generated at setup, no cache or per-frame family lottery. */
export function paletteGLSL(f: MaterialFamily): string {
  return `const vec3 materialBank[4]=vec3[4](${f.colors.map((c) => `vec3(${c.map((v) => v.toFixed(6)).join(",")})`).join(",")});`;
}
