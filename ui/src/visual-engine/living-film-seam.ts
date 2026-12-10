const seamStart = 0.06;
const seamEnd = 0.82;
const shoulder = 0.63;
const freeEdgeStart = 0.12;
const attachmentFraction = 0.045;
const widthFloor = 0.04;

const smooth = (lo: number, hi: number, x: number): number => {
  const t = Math.max(0, Math.min(1, (x - lo) / (hi - lo)));
  return t * t * (3 - 2 * t);
};

/** Fraction of available lift above the shared displaced surface. Across runs seam to free edge. */
export function seamOpening(progress: number, across: number): number {
  const rise = smooth(seamStart, shoulder, progress);
  const tipRelease = smooth(shoulder, seamEnd, progress);
  const opening = smooth(freeEdgeStart, 1, across);
  return rise * (1 - 0.48 * tipRelease) * (attachmentFraction + (1 - attachmentFraction) * opening);
}

export function seamWidthScale(progress: number): number {
  const spread = smooth(0.03, 0.35, progress) * (1 - smooth(0.5, 1, progress));
  return (0.6 + 0.89 * spread) * (1 - (1 - widthFloor) * smooth(0.58, 1, progress));
}

/** Localized longitudinal attachment with gentle cross-film curvature. */
export function suspendedFilmOpening(progress: number, flank: number, wave: number): number {
  const rise = smooth(0.06, 0.53, progress);
  const tip = 1 - 0.32 * smooth(0.68, 1, progress);
  return rise * tip * (1 + 0.12 * flank * flank + 0.09 * flank * wave);
}

export const FILM_SEAM_GLSL = `
float seamOpening(float progress,float across) {
  float rise=smoothstep(${seamStart},${shoulder},progress);
  float tipRelease=smoothstep(${shoulder},${seamEnd},progress);
  float opening=smoothstep(${freeEdgeStart},1.,across);
  return rise*(1.-.48*tipRelease)*(${attachmentFraction}+(1.-${attachmentFraction})*opening);
}
float seamWidthScale(float s,float spread) {
  return (.60+.89*spread)*mix(1.,${widthFloor},smoothstep(.58,1.,s));
}
`;

export const SUSPENDED_FILM_GLSL = `
float suspendedFilmOpening(float s,float t,float wave) {
  float rise=smoothstep(.06,.53,s);
  float tip=1.-.32*smoothstep(.68,1.,s);
  return rise*tip*(1.+.12*t*t+.09*t*wave);
}
`;
