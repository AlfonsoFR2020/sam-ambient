import { createParticleGeometry, particleParameters } from "../../src/visual-engine/geometry";
import type { MotionEvaluator } from "../../src/visual-engine/motion";
import { particleIsVisible } from "../../src/visual-engine/particles";
import { RENDER_BUDGETS } from "../../src/visual-engine/quality";
import { WebGLBackend } from "../../src/visual-engine/webgl";
import {
  baseMs,
  comparisonIdle,
  comparisonSettings,
  dpr,
  pixelDelta,
  seed,
  size,
} from "./s24-visual-comparison";
import { replaceOnce, smooth } from "./s41-continuous-skin";
import { visualInput } from "./visual-identity-II";

const multiplier = 37;
const offset = 13;
const bits = 7;
const slots = 2 ** bits;
const fade = 0.035;

/** Use a tier-stable low-discrepancy sequence independent of position and phase. */
export function s42DensityRank(index: number): number {
  let word = (index * multiplier + offset) & (slots - 1);
  let reversed = 0;
  for (let bit = 0; bit < bits; bit++) {
    reversed = (reversed << 1) | (word & 1);
    word >>= 1;
  }
  return (reversed + 0.5) / slots;
}

export function s42ParticleWeight(index: number, density: number): number {
  const rank = s42DensityRank(index);
  return smooth(
    Math.max(0, rank - fade),
    Math.min(1, rank + fade),
    Number.isFinite(density) ? density : 0,
  );
}

const balancedWeight = `  int word=(gl_VertexID*${multiplier}+${offset}) & ${slots - 1};
  int reversed=0;
  for(int bit=0;bit<${bits};bit++) {
    reversed=(reversed << 1) | (word & 1);
    word=word >> 1;
  }
  float densityRank=(float(reversed)+.5)/${slots}.;
  float visible=smoothstep(max(0.,densityRank-${fade}),min(1.,densityRank+${fade}),u_density);`;

export function captureS42Particles() {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2", {
    alpha: true,
    antialias: true,
    depth: true,
    premultipliedAlpha: true,
    preserveDrawingBuffer: true,
  });
  if (!gl) throw new Error("S42 particle comparison requires WebGL2");
  const frame = comparisonIdle();
  const motion = { evaluate: () => frame } as unknown as MotionEvaluator;
  const baseline = new Map<string, Uint8Array>();
  const samples = [];
  const shots: { name: string; png: string }[] = [];
  const readPixels = () => {
    const pixels = new Uint8Array(size * size * 4);
    gl.readPixels(0, 0, size, size, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
    return pixels;
  };
  let renderer: string | undefined;
  for (const quality of ["low", "high"] as const) {
    const budget = { ...RENDER_BUDGETS[quality], peels: 0 };
    if (budget.particles > slots) throw new Error("S42 experiment exceeds its ordinal domain");
    const population = createParticleGeometry(budget.particles, seed);
    for (const treatment of ["phase-threshold", "balanced-fade"] as const) {
      const shaderSource = gl.shaderSource;
      let patched = 0;
      if (treatment === "balanced-fade") {
        gl.shaderSource = (shader, source) => {
          const anchor = "  float visible=step(rank,u_density)*step(.0001,u_density);";
          if (source.includes(anchor)) {
            source = replaceOnce(source, anchor, balancedWeight);
            patched++;
          }
          shaderSource.call(gl, shader, source);
        };
      }
      const backend = (() => {
        try {
          return new WebGLBackend(canvas, gl, budget, comparisonSettings, seed, motion);
        } finally {
          gl.shaderSource = shaderSource;
        }
      })();
      try {
        if (patched !== Number(treatment === "balanced-fade"))
          throw new Error("S42 particle shader anchor changed");
        renderer = backend.browserRenderer;
        backend.resize(size, size, dpr);
        backend.update(visualInput(baseMs));
        for (const density of [0, 0.1, 0.25, 0.5, 1]) {
          backend.configure({ ...comparisonSettings, particleDensity: density });
          backend.render(baseMs);
          const key = `${quality}-${density}`;
          const image = readPixels();
          const effectiveWeight = Array.from({ length: budget.particles }, (_, index) =>
            treatment === "balanced-fade"
              ? s42ParticleWeight(index, density)
              : Number(
                  particleIsVisible(particleParameters(population.vertices, index).phase, density),
                ),
          ).reduce((a, b) => a + b, 0);
          if (treatment === "phase-threshold") baseline.set(key, image);
          const control = baseline.get(key);
          if (!control) throw new Error(`Missing S42 particle reference ${key}`);
          samples.push({
            treatment,
            quality,
            density,
            budget: budget.particles,
            effectiveWeight,
            ...pixelDelta(control, image),
          });
          if (density === 0.25 || (quality === "high" && density === 0.5))
            shots.push({ name: `${treatment}-${key}`, png: canvas.toDataURL() });
        }
        const error = gl.getError();
        if (gl.isContextLost() || error !== gl.NO_ERROR)
          throw new Error(`S42 ${treatment}: WebGL error ${error}`);
      } finally {
        backend.dispose();
      }
    }
  }
  return {
    metadata: {
      renderer,
      seed,
      size,
      dpr,
      samples,
      effectiveWeightCaveat: "Sum of activation weights before occlusion, size and base opacity",
    },
    shots,
  };
}
