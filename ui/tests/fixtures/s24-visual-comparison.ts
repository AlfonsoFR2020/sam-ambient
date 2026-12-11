import type { LivingPreview } from "../../src/visual-engine/living-preview";
import { MotionEvaluator, type MotionFrame } from "../../src/visual-engine/motion";
import { RENDER_BUDGETS, type ResolvedQuality } from "../../src/visual-engine/quality";
import {
  DEFAULT_LIVING_PREVIEW_TUNING,
  DEFAULT_VISUAL_ENGINE_SETTINGS,
  type LivingPreviewTuning,
} from "../../src/visual-engine/types";
import { WebGLBackend } from "../../src/visual-engine/webgl";
import { visualInput } from "./visual-identity-II";

export const seed = 0x5a17;
export const size = 512;
export const dpr = 1;
export const baseMs = 6000;
const tau = Math.PI * 2;
export const periodsMs = [10_200, 13_200, 16_200] as const;
export const views = {
  front: { yaw: 0, pitch: 0 },
  rim: { yaw: Math.PI / 2, pitch: 0 },
  south: { yaw: 0.2, pitch: -1.3 },
};
export type View = keyof typeof views;
export const viewNames = ["front", "rim", "south"] as const satisfies readonly View[];
export const stills = [
  { phase: "emergence", ms: 1632 },
  { phase: "migration", ms: 2549 },
  { phase: "merger", ms: 4488 },
  { phase: "division", ms: 7650 },
  { phase: "reabsorption", ms: 10_047 },
] as const;

export function orientation(view: View): Float32Array {
  const { yaw, pitch } = views[view];
  const c = Math.cos(yaw);
  const s = Math.sin(yaw);
  const p = Math.cos(pitch);
  const q = Math.sin(pitch);
  return new Float32Array([c, q * s, -p * s, 0, p, q, s, -q * c, p * c]);
}

export function pixelDelta(a: Uint8Array, b: Uint8Array) {
  let changedPixels = 0;
  let outsideChangedPixels = 0;
  let opaqueMaskChanges = 0;
  for (let i = 0; i < a.length; i += 4) {
    const changed =
      a[i] !== b[i] || a[i + 1] !== b[i + 1] || a[i + 2] !== b[i + 2] || a[i + 3] !== b[i + 3];
    if (changed) changedPixels++;
    if (changed && a[i + 3] < 5) outsideChangedPixels++;
    if (a[i + 3] >= 250 !== b[i + 3] >= 250) opaqueMaskChanges++;
  }
  return { changedPixels, outsideChangedPixels, opaqueMaskChanges };
}

export const comparisonSettings = {
  ...DEFAULT_VISUAL_ENGINE_SETTINGS,
  motionIntensity: 0,
  surfaceFlow: 0,
  particleDensity: 0,
  glowIntensity: 0,
  reducedMotion: "off" as const,
};

export function comparisonFrame(frame: MotionFrame, ms: number): MotionFrame {
  // S24A reads peelTravel. S24B also reads the three independent clocks.
  const morphologyPhases = [
    tau * (ms / periodsMs[0]),
    tau * (ms / periodsMs[1] + 1 / 3),
    tau * (ms / periodsMs[2] + 2 / 3),
  ] as const;
  const sampled = { ...frame, peelTravel: morphologyPhases[0], morphologyPhases };
  return sampled;
}

export function comparisonIdle(): MotionFrame {
  const motion = new MotionEvaluator(seed);
  for (let ms = 0; ms <= baseMs; ms += 25)
    motion.evaluate(visualInput(ms), ms, comparisonSettings, RENDER_BUDGETS.high);
  return { ...motion.currentFrame, reactivity: { ...motion.currentFrame.reactivity } };
}

export function captureS24VisualComparison() {
  const canvas = document.createElement("canvas");
  const context = canvas.getContext("webgl2", {
    alpha: true,
    antialias: true,
    depth: true,
    premultipliedAlpha: true,
    preserveDrawingBuffer: true,
  });
  if (!context) throw new Error("S24 comparison requires WebGL2");
  const gl = context;
  const settings = comparisonSettings;
  const idle = comparisonIdle();
  let current: MotionFrame = idle;
  const fixedMotion = { evaluate: () => current } as unknown as MotionEvaluator;
  const tuning = DEFAULT_LIVING_PREVIEW_TUNING;
  const shots: { name: string; png: string }[] = [];
  const renderers: {
    variant: LivingPreview;
    quality: ResolvedQuality;
    bodyOnly: boolean;
    kind: string;
    renderer?: string;
  }[] = [];

  function grab() {
    const pixels = new Uint8Array(size * size * 4);
    gl.readPixels(0, 0, size, size, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
    return pixels;
  }

  function withBackend<Result>(
    variant: LivingPreview,
    quality: ResolvedQuality,
    bodyOnly: boolean,
    capture: (
      draw: (
        view: View,
        ms: number,
        overrides?: Partial<LivingPreviewTuning>,
        name?: string,
      ) => void,
    ) => Result,
  ) {
    const budget = RENDER_BUDGETS[quality];
    const backend = new WebGLBackend(
      canvas,
      gl,
      bodyOnly ? { ...budget, peels: 0 } : budget,
      settings,
      seed,
      fixedMotion,
      "living-connected",
      undefined,
      variant,
    );
    renderers.push({
      variant,
      quality,
      bodyOnly,
      kind: backend.kind,
      renderer: backend.browserRenderer,
    });
    let result: Result;
    try {
      backend.update(visualInput(baseMs));
      backend.resize(size, size, dpr);
      result = capture((view, ms, overrides = {}, name) => {
        current = comparisonFrame(idle, ms);
        backend.configure({ ...settings, previewTuning: { ...tuning, ...overrides } });
        backend.setObjectOrientation(orientation(view));
        backend.render(baseMs);
        const error = gl.getError();
        if (gl.isContextLost() || error !== gl.NO_ERROR)
          throw new Error(`S24 render failed (${variant}/${quality}/${view}/${ms}): GL ${error}`);
        if (name) shots.push({ name, png: canvas.toDataURL("image/png") });
      });
    } finally {
      backend.dispose();
    }
    const error = gl.getError();
    if (gl.isContextLost() || error !== gl.NO_ERROR)
      throw new Error(`S24 renderer cleanup failed (${variant}/${quality}): GL ${error}`);
    return result;
  }

  withBackend("reference", "high", false, (draw) => {
    for (const view of viewNames) draw(view, stills[2].ms, {}, `reference-${view}`);
  });
  withBackend("thin-peels", "high", false, (draw) => {
    for (const { phase, ms } of stills) {
      for (const view of viewNames) draw(view, ms, {}, `ribbons-${view}-${phase}`);
    }
  });

  const clip = { stepMs: 600, endMs: periodsMs[2] };
  const bodyDelta = withBackend("thin-peels", "high", true, (draw) => {
    let start: Uint8Array | undefined;
    let delta: ReturnType<typeof pixelDelta> | undefined;
    for (let ms = 0; ms <= clip.endMs; ms += clip.stepMs) {
      draw("front", ms, {}, `body-front-${String(ms).padStart(5, "0")}`);
      if (ms === 0) start = grab();
      if (ms === 7800 && start) delta = pixelDelta(start, grab());
    }
    return delta;
  });

  const atmosphereMs = stills[2].ms;
  const atmosphere = {
    "density-zero": { atmosphere: 0 },
    "density-default": { atmosphere: tuning.atmosphere },
    "density-max": { atmosphere: 1 },
    "diffusion-min": { diffusion: 0 },
    "diffusion-max": { diffusion: 1 },
  } satisfies Record<string, Partial<LivingPreviewTuning>>;
  const controls = (["low", "medium", "high"] as const).flatMap((quality) =>
    withBackend("lifted-mist", quality, false, (draw) =>
      viewNames.map((view) => {
        const pixels = new Map<string, Uint8Array>();
        for (const [name, overrides] of Object.entries(atmosphere)) {
          draw(
            view,
            atmosphereMs,
            overrides,
            quality === "high" ? `mist-${view}-${name}` : undefined,
          );
          pixels.set(name, grab());
        }
        // Changing diffusion with no extinction must have no visual effect.
        draw(view, atmosphereMs, { atmosphere: 0, diffusion: 1 });
        pixels.set("no-density-wide", grab());
        const compare = (a: string, b: string) => {
          const before = pixels.get(a);
          const after = pixels.get(b);
          if (!before || !after) throw new Error(`Missing atmosphere captures (${a}, ${b})`);
          return pixelDelta(before, after);
        };
        return {
          quality,
          view,
          densityDefault: compare("density-zero", "density-default"),
          density: compare("density-zero", "density-max"),
          diffusion: compare("diffusion-min", "diffusion-max"),
          diffusionWithZeroDensity: compare("density-zero", "no-density-wide"),
        };
      }),
    ),
  );

  return {
    shots,
    metadata: {
      seed,
      width: canvas.width,
      height: canvas.height,
      dpr,
      contextAttributes: gl.getContextAttributes(),
      baseMs,
      views,
      stills,
      periodsMs,
      clip,
      bodyDelta,
      atmosphereMs,
      tuning,
      renderers,
      controls,
    },
  };
}
