import type { LivingPreview } from "../../src/visual-engine/living-preview";
import { MotionEvaluator, type MotionFrame } from "../../src/visual-engine/motion";
import { RENDER_BUDGETS, type ResolvedQuality } from "../../src/visual-engine/quality";
import {
  DEFAULT_VISUAL_ENGINE_SETTINGS,
  type LivingPreviewTuning,
  DEFAULT_LIVING_PREVIEW_TUNING as tuning,
} from "../../src/visual-engine/types";
import { WebGLBackend } from "../../src/visual-engine/webgl";
import {
  baseMs,
  comparisonFrame,
  comparisonIdle,
  comparisonSettings,
  dpr,
  orientation,
  periodsMs,
  pixelDelta,
  seed,
  size,
  stills,
  type View,
  viewNames,
  views,
} from "./s24-visual-comparison";
import { behaviorFrameAt, visualInput } from "./visual-identity-II";

const captureTiers = ["low", "medium", "high"] as const;
const activityStates = ["idle", "listening", "thinking", "speaking", "interrupted"] as const;
const activityTimes = [180, 240, 420, 760, 1080, 1600];
const atmosphereValues = [0, 0.25, 0.5, 0.75, 1];
const tileSize = 256;
const columns = 6;
const rows = 5;
const checkGl = (gl: WebGL2RenderingContext, label: string) => {
  const error = gl.getError();
  if (gl.isContextLost() || error !== gl.NO_ERROR)
    throw new Error(`${label}: WebGL error ${error}`);
};

function progressDiagnostics(gl: WebGL2RenderingContext) {
  const shaderSource = gl.shaderSource.bind(gl);
  const fragment = "color=vec4(pow(linear,vec3(1.0/2.2))*alpha,alpha);";
  let changed = 0;
  gl.shaderSource = (shader, source) => {
    if (source.includes(fragment)) changed++;
    shaderSource(
      shader,
      source.replace(
        fragment,
        `${fragment}
  float root=1.-smoothstep(.18,.38,v_radial);
  float diagnosticTip=smoothstep(.67,.89,v_radial);
  vec3 marker=vec3(1.,.70,.12)*root+vec3(.12,.86,1.)*diagnosticTip+vec3(.60,.26,.73)*(1.-root-diagnosticTip);
  color.rgb=mix(color.rgb,marker*alpha,.92);`,
      ),
    );
  };
  return () => {
    gl.shaderSource = shaderSource;
    if (changed !== 1) throw new Error(`Expected one film progress shader, found ${changed}`);
  };
}

export function captureS27VisualComparison(rootedComparison: boolean | "s39" | "s48b" = false) {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2", {
    alpha: true,
    antialias: true,
    depth: true,
    premultipliedAlpha: true,
    preserveDrawingBuffer: true,
  });
  if (!gl) throw new Error("S27 comparison requires WebGL2");
  const context = gl;
  const idle = comparisonIdle();
  const shots: { name: string; png: string }[] = [];
  const sequences: { name: string; frames: readonly number[]; pages: number }[] = [];
  const renderers: { variant: LivingPreview; quality: ResolvedQuality; renderer?: string }[] = [];
  const shot = (name: string, source = canvas) => {
    shots.push({ name, png: source.toDataURL("image/png") });
  };
  const grab = () => {
    const pixels = new Uint8Array(size * size * 4);
    context.readPixels(0, 0, size, size, context.RGBA, context.UNSIGNED_BYTE, pixels);
    checkGl(context, "Reading comparison pixels");
    return pixels;
  };

  type Draw = (
    view: View,
    phaseMs: number,
    overrides?: Partial<LivingPreviewTuning>,
    motionFrame?: MotionFrame,
  ) => void;
  function withBackend<Result>(
    variant: LivingPreview,
    quality: ResolvedQuality,
    capture: (draw: Draw) => Result,
    options: { bodyOnly?: boolean; progress?: boolean } = {},
  ): Result {
    const budget = RENDER_BUDGETS[quality];
    let current = idle;
    const motion = new MotionEvaluator(seed);
    motion.evaluate = () => current;
    const restore = options.progress ? progressDiagnostics(context) : undefined;
    const backend = new WebGLBackend(
      canvas,
      context,
      options.bodyOnly ? { ...budget, peels: 0 } : budget,
      comparisonSettings,
      seed,
      motion,
      "living-connected",
      undefined,
      variant,
    );
    try {
      restore?.();
      renderers.push({ variant, quality, renderer: backend.browserRenderer });
      backend.resize(size, size, dpr);
      backend.update(visualInput(baseMs));
      return capture((view, phaseMs, overrides = {}, motionFrame = idle) => {
        current = comparisonFrame(motionFrame, phaseMs);
        backend.configure({ ...comparisonSettings, previewTuning: { ...tuning, ...overrides } });
        backend.setObjectOrientation(orientation(view));
        backend.render(baseMs);
        checkGl(context, `${variant}/${quality}/${view}/${phaseMs}`);
      });
    } finally {
      backend.dispose();
      checkGl(context, `Disposing ${variant}/${quality}`);
    }
  }

  function sequence(name: string, frames: readonly number[], draw: (ms: number) => void) {
    const sheet = document.createElement("canvas");
    sheet.width = columns * tileSize;
    sheet.height = rows * tileSize;
    const collage = sheet.getContext("2d");
    if (!collage) throw new Error("Unable to create the sequence contact sheet");
    const perPage = columns * rows;
    let page = 0;
    for (const [index, ms] of frames.entries()) {
      const cell = index % perPage;
      draw(ms);
      collage.drawImage(
        canvas,
        (cell % columns) * tileSize,
        Math.floor(cell / columns) * tileSize,
        tileSize,
        tileSize,
      );
      if (cell === perPage - 1 || index === frames.length - 1) {
        shot(`${name}-${String(++page).padStart(2, "0")}`, sheet);
        collage.clearRect(0, 0, sheet.width, sheet.height);
      }
    }
    sequences.push({ name, frames, pages: page });
  }

  if (rootedComparison) {
    const suspendedComparison = rootedComparison === "s48b";
    const phases = rootedComparison === "s39" ? stills : [stills[1], stills[2], stills[3]];
    const variants: readonly LivingPreview[] = suspendedComparison
      ? ["seamed-films", "suspended-films"]
      : rootedComparison === "s39"
        ? ["lifted-mist", "rooted-films", "seamed-films"]
        : ["lifted-mist", "rooted-films"];
    const settings = suspendedComparison
      ? { atmosphere: 0, diffusion: 1, lift: 0.86, translucency: 0.68, bulges: 0.86 }
      : { atmosphere: 0 };
    const atmosphereChecks: {
      variant: LivingPreview;
      zeroRepeat: ReturnType<typeof pixelDelta>;
      zeroDiffusion: ReturnType<typeof pixelDelta>;
      activeMist: ReturnType<typeof pixelDelta>;
    }[] = [];
    function bodySamples(variant: LivingPreview) {
      return withBackend(
        variant,
        "high",
        (draw) =>
          new Map(
            viewNames.flatMap((view) =>
              phases.map(({ phase, ms }) => {
                draw(view, ms, settings);
                if (rootedComparison === "s39" && view === "rim") shot(`${variant}-body-${phase}`);
                return [`${view}-${phase}`, grab()] as const;
              }),
            ),
          ),
        { bodyOnly: true },
      );
    }
    const body = bodySamples(suspendedComparison ? "seamed-films" : "lifted-mist");
    const directionalBody = rootedComparison === "s39" ? bodySamples("seamed-films") : body;
    const samples = variants.flatMap((variant) => {
      const renders = withBackend(variant, "high", (draw) =>
        viewNames.flatMap((view) =>
          phases.map(({ phase, ms }) => {
            const label = `${view}-${phase}` as const;
            draw(view, ms, settings);
            if (!suspendedComparison || phase === "merger") shot(`${variant}-${label}`);
            const skin = (variant === "seamed-films" ? directionalBody : body).get(label);
            if (!skin) throw new Error(`Missing matched body for ${label}`);
            const film = grab();
            let onBody = 0;
            let beyondBody = 0;
            let detachedPixels = 0;
            for (let i = 0; i < skin.length; i += 4) {
              if (skin[i + 3] < 250) {
                if (film[i + 3] - skin[i + 3] >= 12) {
                  beyondBody++;
                  if (rootedComparison === "s39" || suspendedComparison) {
                    const x = (i / 4) % size,
                      y = Math.floor(i / (4 * size));
                    let nearBody = false;
                    // A small projected neighborhood estimates separation. It does not
                    // classify connected components or establish physical attachment.
                    for (let dy = -8; dy <= 8 && !nearBody; dy += 2) {
                      for (let dx = -8; dx <= 8; dx += 2) {
                        if (
                          dx * dx + dy * dy > 64 ||
                          x + dx < 0 ||
                          x + dx >= size ||
                          y + dy < 0 ||
                          y + dy >= size
                        )
                          continue;
                        if (skin[4 * ((y + dy) * size + x + dx) + 3] >= 250) {
                          nearBody = true;
                          break;
                        }
                      }
                    }
                    if (!nearBody) detachedPixels++;
                  }
                }
              } else if (
                Math.max(...[0, 1, 2].map((c) => Math.abs(film[i + c] - skin[i + c]))) >= 12
              ) {
                onBody++;
              }
            }
            return { variant, view, phase, ms, onBody, beyondBody, detachedPixels };
          }),
        ),
      );
      withBackend(
        variant,
        "high",
        (draw) => {
          for (const view of suspendedComparison ? (["front"] as const) : viewNames) {
            draw(view, stills[2].ms, settings);
            shot(`${variant}-progress-${view}`);
          }
        },
        { progress: true },
      );
      atmosphereChecks.push(
        withBackend(variant, "high", (draw) => {
          draw("south", stills[2].ms, settings);
          const zero = grab();
          draw("south", stills[2].ms, settings);
          const zeroRepeat = pixelDelta(zero, grab());
          draw("south", stills[2].ms, { ...settings, diffusion: suspendedComparison ? 0 : 1 });
          const zeroDiffusion = pixelDelta(zero, grab());
          if (rootedComparison !== "s39" && zeroDiffusion.changedPixels !== 0)
            throw new Error(`${variant}: diffusion changed zero mist`);
          draw("south", stills[2].ms, { ...settings, atmosphere: suspendedComparison ? 1 : 0.65 });
          shot(`${variant}-south-mist`);
          const activeMist = pixelDelta(zero, grab());
          if (
            activeMist.changedPixels <=
            Math.max(zeroRepeat.changedPixels, zeroDiffusion.changedPixels)
          )
            throw new Error(`${variant}: mist had no effect`);
          return { variant, zeroRepeat, zeroDiffusion, activeMist };
        }),
      );
      if (rootedComparison === "s39" || suspendedComparison) {
        const times = suspendedComparison
          ? Array.from({ length: 25 }, (_, index) => index * 425)
          : Array.from({ length: 82 }, (_, index) => index * 200);
        withBackend(variant, "high", (draw) =>
          sequence(`${variant}-rim`, times, (ms) => draw("rim", ms, settings)),
        );
      }
      return renders;
    });
    const morphologyChanges =
      rootedComparison === "s39"
        ? [...directionalBody].map(([label, after]) => {
            const before = body.get(label);
            if (!before) throw new Error(`Missing morphology comparator: ${label}`);
            return { label, ...pixelDelta(before, after) };
          })
        : [];
    return {
      shots,
      metadata: {
        seed,
        size,
        dpr,
        views,
        renderers,
        samples,
        sequences,
        atmosphereChecks,
        settings,
        morphologyChanges,
        sweeps: [],
      },
    };
  }

  const cycle = Array.from({ length: periodsMs[2] / 100 + 1 }, (_, index) => index * 100);
  withBackend("reference", "high", (draw) => {
    for (const view of viewNames) {
      draw(view, stills[2].ms);
      shot(`reference-${view}`);
    }
  });
  withBackend("thin-peels", "high", (draw) => {
    for (const view of viewNames) sequence(`film-${view}`, cycle, (ms) => draw(view, ms));
    for (const view of ["rim", "south"] as const) {
      for (const { phase, ms } of stills) {
        const window = Array.from({ length: 19 }, (_, index) => ms + (index - 9) * 33);
        sequence(`film-${view}-${phase}`, window, (time) => draw(view, time));
      }
    }
    for (const { phase, ms } of stills) {
      for (const view of viewNames) {
        draw(view, ms);
        shot(`film-original-${view}-${phase}`);
      }
    }
  });
  withBackend(
    "thin-peels",
    "high",
    (draw) => {
      sequence("body-front", cycle, (ms) => draw("front", ms));
    },
    { bodyOnly: true },
  );
  withBackend(
    "thin-peels",
    "high",
    (draw) => {
      for (const { phase, ms } of stills) {
        for (const view of viewNames) {
          draw(view, ms);
          shot(`film-progress-${view}-${phase}`);
        }
      }
    },
    { progress: true },
  );

  const atmosphereMs = stills[2].ms;
  const sweeps = captureTiers.flatMap((quality) =>
    withBackend("lifted-mist", quality, (draw) =>
      viewNames.flatMap((view) => {
        const ranges = [
          { control: "atmosphere", fixed: { diffusion: tuning.diffusion } },
          { control: "diffusion", fixed: { atmosphere: tuning.atmosphere } },
          { control: "diffusion", fixed: { atmosphere: 0 } },
        ] as const;
        return ranges.map(({ control, fixed }) => {
          let first: Uint8Array | undefined;
          let previous: Uint8Array | undefined;
          const samples = atmosphereValues.map((value) => {
            draw(view, atmosphereMs, { ...fixed, [control]: value });
            const pixels = grab();
            first ??= pixels;
            const sample = {
              value,
              fromFirst: pixelDelta(first, pixels),
              fromPrevious: pixelDelta(previous ?? pixels, pixels),
            };
            previous = pixels;
            if (quality === "high" && !("atmosphere" in fixed && fixed.atmosphere === 0))
              shot(`mist-${view}-${control}-${value}`);
            return sample;
          });
          return { quality, view, control, fixed, samples };
        });
      }),
    ),
  );

  withBackend("lifted-mist", "high", (draw) => {
    for (const view of ["front", "south"] as const) {
      for (const state of activityStates) {
        sequence(`activity-${view}-${state}`, activityTimes, (ms) =>
          draw(view, atmosphereMs, {}, behaviorFrameAt(ms, state)),
        );
      }
    }
  });
  return {
    shots,
    metadata: {
      seed,
      width: canvas.width,
      height: canvas.height,
      dpr,
      contextAttributes: context.getContextAttributes(),
      baseMs,
      views,
      periodsMs,
      stills,
      tuning,
      atmosphereMs,
      sweeps,
      activityStates,
      activityTimes,
      contactSheet: { tileSize, columns, rows },
      sequences,
      renderers,
    },
  };
}

/** Hold all visual inputs except the four regional material clocks fixed. */
export function captureS40MaterialFlow() {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2", {
    alpha: true,
    antialias: true,
    depth: true,
    premultipliedAlpha: true,
    preserveDrawingBuffer: true,
  });
  if (!gl) throw new Error("S40 comparison requires WebGL2");
  const budget = { ...RENDER_BUDGETS.high, peels: 0 };
  const idle = comparisonIdle();
  let pose = idle;
  const heldMotion = new MotionEvaluator(seed);
  heldMotion.evaluate = () => pose;
  // The field normally drives a small displacement too. Pin that one vertex
  // sample in this isolated experiment so alpha masks test a fixed geometry.
  const shaderSource = gl.shaderSource.bind(gl);
  let pinnedDisplacement = 0;
  gl.shaderSource = (shader, source) => {
    const anchor = "float broad = sampleBroadDensity(n);";
    if (source.includes(anchor)) {
      pinnedDisplacement++;
      source = source.replace(anchor, "float broad = .5;");
    }
    shaderSource(shader, source);
  };
  let backend: WebGLBackend;
  try {
    backend = new WebGLBackend(canvas, gl, budget, comparisonSettings, seed, heldMotion);
  } finally {
    gl.shaderSource = shaderSource;
  }
  const shots: { name: string; png: string }[] = [];
  const flows = [0, 0.6, 1];
  const intervals = [0, 1000, 2000];
  const grab = () => {
    const data = new Uint8Array(size * size * 4);
    gl.readPixels(0, 0, size, size, gl.RGBA, gl.UNSIGNED_BYTE, data);
    return data;
  };
  try {
    if (pinnedDisplacement === 0) throw new Error("S40 could not pin the geometry field sample");
    backend.resize(size, size, dpr);
    backend.update(visualInput(baseMs));
    backend.setObjectOrientation(orientation("front"));
    const samples = flows.flatMap((surfaceFlow) =>
      [false, true].flatMap((strongSurfaceFlow) => {
        const settings = { ...comparisonSettings, surfaceFlow, strongSurfaceFlow };
        const evaluator = new MotionEvaluator(seed);
        const profile = strongSurfaceFlow ? "stronger" : "standard";
        let initial: Uint8Array | undefined;
        let tick = 0;
        return intervals.map((ms) => {
          for (; tick <= ms; tick += 25)
            evaluator.evaluate(visualInput(tick), tick, settings, budget);
          const { fieldPhase1, fieldPhase2, fieldTwist1, fieldTwist2 } = evaluator.currentFrame;
          pose = { ...idle, fieldPhase1, fieldPhase2, fieldTwist1, fieldTwist2 };
          backend.render(baseMs);
          checkGl(gl, `${profile} flow ${surfaceFlow} at ${ms} ms`);
          const rendered = grab();
          initial ??= rendered;
          if (ms === 0 || ms === intervals[intervals.length - 1]) {
            shots.push({
              name: `flow-${Math.round(surfaceFlow * 100)}-${profile}-${ms}`,
              png: canvas.toDataURL("image/png"),
            });
          }
          let warmward = 0;
          let coolward = 0;
          let visible = 0;
          let absoluteChange = 0;
          let signedChange = 0;
          for (let i = 0; i < rendered.length; i += 4) {
            if (rendered[i + 3] < 250 || initial[i + 3] < 250) continue;
            visible++;
            // Signed R−B is a regional warm/cool contrast proxy, not a hue
            // measurement. Record changes in both directions inside the skin.
            const difference = rendered[i] - rendered[i + 2] - initial[i] + initial[i + 2];
            absoluteChange += Math.abs(difference);
            signedChange += difference;
            if (difference >= 12) warmward++;
            if (difference <= -12) coolward++;
          }
          return {
            surfaceFlow,
            profile,
            ms,
            warmward,
            coolward,
            meanAbsoluteRedMinusBlueChange: absoluteChange / visible,
            meanSignedRedMinusBlueChange: signedChange / visible,
            fieldPhase1,
            fieldPhase2,
            fieldTwist1,
            fieldTwist2,
            ...pixelDelta(initial, rendered),
          };
        });
      }),
    );
    return {
      metadata: {
        renderer: backend.browserRenderer,
        intervals,
        seed,
        size,
        dpr,
        flows,
        view: "front",
        contextAttributes: gl.getContextAttributes(),
        pinnedDisplacement,
        samples,
      },
      shots,
    };
  } finally {
    backend.dispose();
  }
}

interface TimerQueryExtension {
  TIME_ELAPSED_EXT: number;
  GPU_DISJOINT_EXT: number;
}

const nextFrame = () => new Promise<number>((resolve) => requestAnimationFrame(resolve));

function timings(values: readonly number[]) {
  const sorted = [...values].sort((a, b) => a - b);
  const percentile = (p: number) => sorted[Math.ceil(sorted.length * p) - 1];
  return sorted.length
    ? {
        count: sorted.length,
        p50: percentile(0.5),
        p95: percentile(0.95),
        p99: percentile(0.99),
        max: sorted.at(-1),
      }
    : undefined;
}

export async function sampleS27FrameTimes(
  sustained = false,
  rootedComparison: boolean | "s39" | "s40" | "s48b" = false,
  skin?: typeof import("./s41-continuous-skin"),
  openSkin?: typeof import("./s42-open-skin"),
) {
  const canvas = document.createElement("canvas");
  const width = 768;
  const height = 768;
  canvas.style.width = `${width}px`;
  canvas.style.height = `${height}px`;
  document.body.replaceChildren(canvas);
  const warmup = 14;
  const measured = sustained ? 240 : 45;
  const waitFrames = 8;
  const samples = [];
  const settings = skin?.s41Settings ?? {
    ...DEFAULT_VISUAL_ENGINE_SETTINGS,
    reducedMotion: "off" as const,
  };
  const cases: readonly {
    variant: LivingPreview;
    quality: ResolvedQuality;
    strongSurfaceFlow?: boolean;
    treatment?: "ribbon" | "continuous" | "shared-open";
  }[] = skin
    ? (openSkin
        ? (["ribbon", "shared-open", "shared-open", "ribbon"] as const)
        : (["ribbon", "continuous", "continuous", "ribbon"] as const)
      ).map((treatment) => ({
        variant: "seamed-films" as const,
        quality: "high" as const,
        treatment,
      }))
    : rootedComparison === "s40"
      ? [false, true, true, false].map((strongSurfaceFlow) => ({
          variant: "reference" as const,
          quality: "high" as const,
          strongSurfaceFlow,
        }))
      : rootedComparison === "s48b"
        ? (["seamed-films", "suspended-films", "suspended-films", "seamed-films"] as const).map(
            (variant) => ({ variant, quality: "high" as const }),
          )
        : rootedComparison === "s39"
          ? (
              [
                "lifted-mist",
                "rooted-films",
                "seamed-films",
                "seamed-films",
                "rooted-films",
                "lifted-mist",
              ] as const
            ).map((variant) => ({ variant, quality: "high" as const }))
          : rootedComparison
            ? [
                { variant: "lifted-mist", quality: "high" },
                { variant: "rooted-films", quality: "high" },
                { variant: "rooted-films", quality: "high" },
                { variant: "lifted-mist", quality: "high" },
              ]
            : [
                { variant: "reference", quality: "high" },
                { variant: "thin-peels", quality: "high" },
                ...captureTiers.map((quality) => ({ variant: "lifted-mist" as const, quality })),
              ];
  const gl = canvas.getContext("webgl2", {
    alpha: true,
    antialias: true,
    depth: true,
    premultipliedAlpha: true,
  });
  if (!gl) throw new Error("S27 timing requires WebGL2");
  const timer = gl.getExtension("EXT_disjoint_timer_query_webgl2") as TimerQueryExtension | null;
  const contextAttributes = gl.getContextAttributes();
  try {
    for (const { variant, quality, strongSurfaceFlow, treatment } of cases) {
      const sampleSettings =
        strongSurfaceFlow === undefined
          ? settings
          : {
              ...settings,
              surfaceFlow: 1,
              strongSurfaceFlow,
            };
      const motion = new MotionEvaluator(seed);
      const backend =
        openSkin && treatment
          ? openSkin.createS42SkinBackend(canvas, gl, sampleSettings, motion, treatment)
          : skin && treatment && treatment !== "shared-open"
            ? skin.createS41SkinBackend(canvas, gl, sampleSettings, motion, treatment)
            : new WebGLBackend(
                canvas,
                gl,
                RENDER_BUDGETS[quality],
                sampleSettings,
                seed,
                motion,
                "living-connected",
                undefined,
                variant,
              );
      const intervals: number[] = [];
      const submissions: number[] = [];
      const queries: WebGLQuery[] = [];
      try {
        backend.resize(width, height, dpr);
        backend.setObjectOrientation(orientation(treatment ? "rim" : "south"));
        const start = await nextFrame();
        let previous = start;
        let disjoint = false;
        for (let frame = 0; frame < warmup + measured; frame++) {
          const now = await nextFrame();
          const measuredFrame = frame >= warmup;
          const query = measuredFrame && timer ? gl.createQuery() : null;
          if (query && timer) {
            queries.push(query);
            gl.beginQuery(timer.TIME_ELAPSED_EXT, query);
          }
          const before = performance.now();
          const elapsed = Math.round(now - start);
          backend.update(visualInput(elapsed, "speaking", 0.15 + 0.12 * Math.sin(elapsed / 80)));
          backend.render(elapsed);
          if (measuredFrame) {
            submissions.push(performance.now() - before);
            intervals.push(now - previous);
          }
          previous = now;
          if (query && timer) gl.endQuery(timer.TIME_ELAPSED_EXT);
        }
        if (timer) {
          for (let frame = 0; frame < waitFrames; frame++) {
            disjoint ||= Boolean(gl.getParameter(timer.GPU_DISJOINT_EXT));
            if (
              disjoint ||
              queries.every((query) => gl.getQueryParameter(query, gl.QUERY_RESULT_AVAILABLE))
            )
              break;
            await nextFrame();
          }
          disjoint ||= Boolean(gl.getParameter(timer.GPU_DISJOINT_EXT));
        }
        const gpu = disjoint
          ? []
          : queries.flatMap((query) =>
              gl.getQueryParameter(query, gl.QUERY_RESULT_AVAILABLE)
                ? [Number(gl.getQueryParameter(query, gl.QUERY_RESULT)) / 1_000_000]
                : [],
            );
        checkGl(gl, `Timing ${variant}/${quality}`);
        const cadence = timings(intervals);
        samples.push({
          variant,
          quality,
          ...(treatment && { treatment }),
          ...(strongSurfaceFlow !== undefined && {
            strongSurfaceFlow,
            surfaceFlow: sampleSettings.surfaceFlow,
          }),
          renderer: backend.browserRenderer,
          rafIntervalMs: cadence,
          elapsedSampleMs: intervals.reduce((total, interval) => total + interval, 0),
          intervalsOverTwiceMedian: cadence
            ? intervals.filter((interval) => interval > 2 * cadence.p50).length
            : 0,
          cpuSubmissionMs: timings(submissions),
          gpuDrawMs: timings(gpu),
          gpuStatus: !timer
            ? "unavailable"
            : disjoint
              ? "disjoint"
              : gpu.length === measured
                ? "complete"
                : "incomplete",
          intervals,
          submissions,
          gpu,
        });
      } finally {
        for (const query of queries) gl.deleteQuery(query);
        backend.dispose();
      }
    }
  } finally {
    canvas.remove();
  }
  return {
    seed,
    width,
    height,
    dpr,
    warmup,
    sustained,
    measured,
    waitFrames,
    contextAttributes,
    settings,
    samples,
  };
}
