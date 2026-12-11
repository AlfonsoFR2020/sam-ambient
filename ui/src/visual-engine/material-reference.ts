import type { Color } from "./palette";
export type MaterialPoint = readonly [number, number, number];
export const materialClamp = (x: number) => Math.max(0, Math.min(1, x));
export const materialSmooth = (a: number, b: number, x: number) => {
  const t = materialClamp((x - a) / (b - a));
  return t * t * (3 - 2 * t);
};
export const materialMix = (a: Color, b: Color, t: number): Color =>
  a.map((v, i) => v + (b[i] - v) * t) as unknown as Color;
export function materialInputs(p: MaterialPoint, phase: number, activity: number): number {
  if (
    p.length !== 3 ||
    !p.every((v) => Number.isFinite(v) && Math.abs(v) <= 1.000001) ||
    !Number.isFinite(phase) ||
    !Number.isFinite(activity)
  )
    throw new RangeError("Finite unit-object material inputs required");
  return ((phase % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI);
}
/** Mathematical reference only: not executed GLSL/driver parity. */
export function lavaFissure(p: MaterialPoint, phase: number): number {
  const t = materialInputs(p, phase, 0);
  const distance = Math.abs(
    Math.sin(3.8 * p[0] + 0.35 * Math.sin(2.7 * p[1] + t)) + 0.55 * Math.sin(3.1 * p[2] - t),
  );
  return 1 - materialSmooth(0.035, 0.16, distance);
}
export function lavaReference(
  p: MaterialPoint,
  phase: number,
  activity: number,
  bank: readonly Color[],
) {
  materialInputs(p, phase, activity);
  const fissure = lavaFissure(p, phase),
    hot = materialSmooth(0, 0.65, fissure),
    a = materialClamp(activity);
  const albedo = materialMix(bank[0], bank[1], hot);
  const emission = materialMix(bank[2], bank[3], fissure).map(
    (v) => v * fissure * (0.28 + 0.3 * a),
  ) as unknown as Color;
  return { fissure, albedo, emission };
}
export function synthPosterize(value: number): number {
  if (!Number.isFinite(value)) throw new RangeError("Finite shade required");
  const scaled = materialClamp(value) * 4,
    base = Math.floor(scaled);
  return (base + materialSmooth(0.35, 0.65, scaled - base)) / 4;
}
export function synthContour(p: MaterialPoint, phase: number): number {
  const t = materialInputs(p, phase, 0);
  return (
    1 -
    materialSmooth(
      0.04,
      0.18,
      Math.abs(Math.sin(8 * p[1] + 0.5 * Math.sin(3 * p[0]) + 0.12 * Math.sin(t))),
    )
  );
}
export function synthReference(
  p: MaterialPoint,
  phase: number,
  activity: number,
  shade: number,
  bank: readonly Color[],
) {
  materialInputs(p, phase, activity);
  const contour = synthContour(p, phase),
    quantized = synthPosterize(shade);
  const albedo = materialMix(bank[0], bank[1], 0.25 + 0.75 * quantized);
  const emission = materialMix(bank[2], bank[3], 0.5 + 0.5 * p[0]).map(
    (v) => v * contour * (0.18 + 0.14 * materialClamp(activity)),
  ) as unknown as Color;
  return { contour, quantized, albedo, emission };
}
