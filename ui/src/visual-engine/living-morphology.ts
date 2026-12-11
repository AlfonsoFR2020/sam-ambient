import type { MotionFrame } from "./motion";
import { type SkinVector, skinCross, skinNormalize } from "./skin-domain";

const TAU = Math.PI * 2;
const SUPPORT = 0.91;
const SATURATION = 0.72;
export const MAX_MORPH_HEIGHT = 0.165;
export const MORPH_LOBE_COUNT = 6;

const unit = (x: number): number => Math.min(1, Math.max(0, Number.isFinite(x) ? x : 0));
const ease = (lo: number, hi: number, value: number): number => {
  const t = unit((value - lo) / (hi - lo));
  return t * t * t * (t * (6 * t - 15) + 10);
};

export function sampleMorphCycle(
  progress: number,
  sample = { envelope: 0, separation: 0 },
): { envelope: number; separation: number } {
  const p = ((progress % 1) + 1) % 1;
  // Two nascent shoulders approach, share one crest, then develop a saddle.
  const apart = 1 - ease(0.16, 0.36, p) + ease(0.51, 0.74, p);
  sample.envelope = ease(0.035, 0.24, p) * (1 - ease(0.76, 0.99, p));
  sample.separation = 0.03 + 0.46 * apart;
  return sample;
}

/** Travel in one direction through the visible cycle and return as the lobe recedes. */
export function sampleMorphTravel(progress: number): number {
  const p = ((progress % 1) + 1) % 1;
  return 1 - 2 * ease(0.055, 0.79, p) + 2 * ease(0.82, 0.995, p);
}

interface Region {
  readonly center: SkinVector;
  readonly tangent: SkinVector;
  readonly side: SkinVector;
}

type MorphFrame = Pick<
  MotionFrame,
  "morphologyPhases" | "ripplePhase" | "reactivity" | "reasoningCue" | "reducedMotion"
>;

const AXES: readonly SkinVector[] = [
  [0.22, 0.34, 0.91],
  [0.82, -0.46, -0.33],
  [-0.81, -0.38, -0.44],
];

export class LivingMorphology {
  /** Fixed slots preserve region identities across frames and quality changes. */
  readonly lobes = new Float32Array(MORPH_LOBE_COUNT * 4);
  private readonly regions: readonly Region[];
  private readonly sample = { envelope: 0, separation: 0 };

  constructor(
    seed: number,
    private readonly directional = false,
  ) {
    const angle = ((seed >>> 0) / 0x1_0000_0000) * TAU + 0.27;
    this.regions = AXES.map(([x, y, z]) => {
      const center = skinNormalize([
        x * Math.cos(angle) + z * Math.sin(angle),
        y,
        z * Math.cos(angle) - x * Math.sin(angle),
      ]);
      const tangent = skinNormalize(skinCross([0, 1, 0], center));
      return { center, tangent, side: skinCross(center, tangent) };
    });
  }

  update(frame: MorphFrame, strength: number): void {
    const amount = unit(strength);
    const ear = frame.reducedMotion ? 0 : unit(frame.reactivity.inputPresence);
    const voice = frame.reducedMotion ? 0 : unit(frame.reactivity.outputPulse);
    const work = frame.reducedMotion ? 0 : unit(frame.reasoningCue);

    for (let index = 0; index < this.regions.length; index++) {
      const { center, tangent, side } = this.regions[index];
      const phase = frame.morphologyPhases[index];
      const { envelope, separation } = sampleMorphCycle(phase / TAU, this.sample);
      const fine = Math.sin(frame.ripplePhase + (TAU * index) / 3);
      // Most of the visible cycle travels from one end of the arc to the
      // other. The curved return closes through the shallow and dormant phases.
      const stroke = this.directional ? sampleMorphTravel(phase / TAU) : -Math.sin(phase);
      const travel = (0.58 + 0.045 * index + 0.06 * work) * stroke;
      const excursion = 0.16 * Math.cos(phase) + 0.035 * fine * (0.3 + ear);
      for (let child = 0; child < 2; child++) {
        const sign = child === 0 ? -1 : 1;
        const spread = sign * separation;
        const longitude = travel + spread * (1 + 0.08 * fine * ear);
        const latitude = excursion + 0.25 * spread * Math.sin(phase + index);
        const alongCenter = Math.cos(longitude) * Math.cos(latitude);
        const alongTangent = Math.sin(longitude) * Math.cos(latitude);
        const alongSide = Math.sin(latitude);
        const at = (index * 2 + child) * 4;
        this.lobes[at] = center[0] * alongCenter + tangent[0] * alongTangent + side[0] * alongSide;
        this.lobes[at + 1] =
          center[1] * alongCenter + tangent[1] * alongTangent + side[1] * alongSide;
        this.lobes[at + 2] =
          center[2] * alongCenter + tangent[2] * alongTangent + side[2] * alongSide;
        const local = 0.9 + sign * (0.08 * fine + 0.06 * voice);
        this.lobes[at + 3] =
          amount * envelope * local * (0.67 + 0.1 * work + 0.08 * ear + 0.15 * voice);
      }
    }
  }
}

/** Evaluate the same scalar field on the CPU for the mathematical fixtures. */
export function morphHeight(direction: SkinVector, lobes: Float32Array): number {
  let sum = 0;
  for (let at = 0; at < lobes.length; at += 4) {
    const similarity =
      direction[0] * lobes[at] + direction[1] * lobes[at + 1] + direction[2] * lobes[at + 2];
    const support = unit((similarity - SUPPORT) / (1 - SUPPORT));
    sum += lobes[at + 3] * support * support * support;
  }
  return (MAX_MORPH_HEIGHT * sum) / (SATURATION + sum);
}

export const MORPH_FIELD_GLSL = `
uniform highp vec4 u_morph_lobes[${MORPH_LOBE_COUNT}];
float livingMorphHeight(vec3 direction) {
  float sum=0.;
  for(int i=0;i<${MORPH_LOBE_COUNT};i++) {
    vec4 lobe=u_morph_lobes[i];
    float support=clamp((dot(direction,lobe.xyz)-${SUPPORT})/(1.-${SUPPORT}),0.,1.);
    sum+=lobe.w*support*support*support;
  }
  return ${MAX_MORPH_HEIGHT}*sum/(${SATURATION}+sum);
}
`;
