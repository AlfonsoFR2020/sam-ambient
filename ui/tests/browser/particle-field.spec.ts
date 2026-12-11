import { expect, test } from "@playwright/test";

const process = (globalThis as unknown as { process: { env: Record<string, string> } }).process;
const requireRtx = process.env.SAM_PARTICLE_RTX === "1";
if (requireRtx) {
  test.use({
    launchOptions: { args: ["--use-angle=d3d11", "--enable-gpu", "--disable-software-rasterizer"] },
  });
}

test("particle field reaches beyond the Orb, respects depth, and stays world anchored", async ({
  page,
}, info) => {
  await page.goto("/?transport=demo");
  const { captures, ...result } = await page.evaluate(async (captureDepth) => {
    const [
      { INITIAL_UI_STATE },
      { createParticleGeometry, particleParameters },
      { VisualInputAdapter },
      { MotionEvaluator },
      { particlePosition },
      { RENDER_BUDGETS },
      { DEFAULT_VISUAL_ENGINE_SETTINGS },
      { WebGLBackend },
    ] = await Promise.all([
      import("../../src/protocol/types"),
      import("../../src/visual-engine/geometry"),
      import("../../src/visual-engine/input"),
      import("../../src/visual-engine/motion"),
      import("../../src/visual-engine/particles"),
      import("../../src/visual-engine/quality"),
      import("../../src/visual-engine/types"),
      import("../../src/visual-engine/webgl"),
    ]);
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2", { antialias: false, preserveDrawingBuffer: true });
    if (!gl) throw new Error("WebGL2 is required for the particle depth regression");
    const identity = gl.getExtension("WEBGL_debug_renderer_info");
    const renderer = identity ? String(gl.getParameter(identity.UNMASKED_RENDERER_WEBGL)) : null;
    const seed = 0x5a17;
    const input = new VisualInputAdapter().ingest(
      { ...INITIAL_UI_STATE, connection: "connected", provider: "demo", model: "demo" },
      0,
    );
    const motion = new MotionEvaluator(seed);
    const base = {
      ...motion.evaluate(input, 0, DEFAULT_VISUAL_ENGINE_SETTINGS, RENDER_BUDGETS.high),
    };
    let current = base;
    const supplied = { evaluate: () => current } as unknown as InstanceType<typeof MotionEvaluator>;
    const settings = { ...DEFAULT_VISUAL_ENGINE_SETTINGS, particleDensity: 1 };
    const bare = new WebGLBackend(
      canvas,
      gl,
      { ...RENDER_BUDGETS.high, particles: 0 },
      settings,
      seed,
      supplied,
    );
    const full = new WebGLBackend(canvas, gl, RENDER_BUDGETS.high, settings, seed, supplied);
    bare.update(input);
    full.update(input);
    bare.resize(480, 480, 1);
    full.resize(480, 480, 1);
    const read = (backend: InstanceType<typeof WebGLBackend>) => {
      backend.render(0);
      const pixels = new Uint8Array(480 * 480 * 4);
      gl.readPixels(0, 0, 480, 480, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
      return pixels;
    };
    const noParticles = read(bare);
    const particles = read(full);
    const captures: { name: string; png: string }[] = [];
    const capture = (name: string) => {
      if (captureDepth) captures.push({ name, png: canvas.toDataURL("image/png").split(",")[1] });
    };
    capture("all-particles");
    const drawArrays = gl.drawArrays;
    const readParticle = (index: number) => {
      // Draw the same production sprite with its original attributes and the body's depth buffer.
      gl.drawArrays = (mode, first, count) =>
        mode === gl.POINTS
          ? drawArrays.call(gl, mode, index, 1)
          : drawArrays.call(gl, mode, first, count);
      try {
        return read(full);
      } finally {
        gl.drawArrays = drawArrays;
      }
    };
    const deltaAt = (a: Uint8Array, b: Uint8Array, x: number, y: number) => {
      let maximum = 0;
      for (let oy = -3; oy <= 3; oy++) {
        for (let ox = -3; ox <= 3; ox++) {
          const px = x + ox,
            py = y + oy;
          if (px < 0 || py < 0 || px >= 480 || py >= 480) continue;
          const at = (py * 480 + px) * 4;
          maximum = Math.max(
            maximum,
            Math.abs(a[at] - b[at]) +
              Math.abs(a[at + 1] - b[at + 1]) +
              Math.abs(a[at + 2] - b[at + 2]),
          );
        }
      }
      return maximum;
    };
    const geometry = createParticleGeometry(RENDER_BUDGETS.high.particles, seed);
    const rearDepthSamples = [];
    let farVisible = 0;
    let rearOutsideVisible = 0;
    for (let index = 0; index < geometry.count; index++) {
      const position = particlePosition(
        particleParameters(geometry.vertices, index),
        base.particlePhase,
        base.particleDriftPhase,
      ).map((value) => value * base.radius);
      const x = Math.round(240 + position[0] * 0.56 * 240);
      const y = Math.round(240 + position[1] * 0.56 * 240);
      if (x < 8 || y < 8 || x >= 472 || y >= 472) continue;
      const projected = Math.hypot(x - 240, y - 240) / (0.56 * 240 * base.radius);
      const changed = deltaAt(noParticles, particles, x, y) > 12;
      if (projected > 1.55 && changed) farVisible++;
      if (position[2] < 0 && projected > 1.35 && changed) {
        if (deltaAt(noParticles, readParticle(index), x, y) > 12) rearOutsideVisible++;
      }
      if (position[2] < 0 && projected < 1) {
        const fieldDelta = deltaAt(noParticles, particles, x, y);
        const isolated = readParticle(index);
        const isolatedDelta = deltaAt(noParticles, isolated, x, y);
        const sameAsBody = isolated.every((value, i) => value === noParticles[i]);
        if (changed || isolatedDelta > 12) capture(`rear-particle-${index}`);
        full.configure({ ...settings, strongerParticles: true });
        const strongerDelta = deltaAt(noParticles, readParticle(index), x, y);
        full.configure(settings);
        rearDepthSamples.push({
          index,
          x,
          y,
          projected,
          depth: position[2],
          fieldDelta,
          isolatedDelta,
          strongerDelta,
          sameAsBody,
        });
      }
    }
    read(bare);
    capture("body-only");
    const rotated = new Float32Array([0, 0, -1, 0, 1, 0, 1, 0, 0]);
    bare.setObjectOrientation(rotated);
    full.setObjectOrientation(rotated);
    const rotatedBare = read(bare);
    const rotatedFull = read(full);
    let exteriorDifference = 0;
    for (let y = 0; y < 480; y++) {
      for (let x = 0; x < 480; x++) {
        if (Math.hypot(x - 240, y - 240) < 1.55 * 0.56 * 240 * base.radius) continue;
        const at = (y * 480 + x) * 4;
        for (let channel = 0; channel < 3; channel++)
          exteriorDifference += Math.abs(
            particles[at + channel] -
              noParticles[at + channel] -
              (rotatedFull[at + channel] - rotatedBare[at + channel]),
          );
      }
    }
    current = {
      ...base,
      reactivity: { ...base.reactivity, particleSpread: 0.14, particleOpacity: 0.26 },
    };
    const excited = read(full);
    let excitedDifference = 0;
    for (let at = 0; at < particles.length; at += 4)
      excitedDifference += Math.abs(excited[at] - rotatedFull[at]);
    const opticalFootprint = (clear: Uint8Array, pixels: Uint8Array) => {
      let visiblePixels = 0;
      for (let at = 0; at < pixels.length; at += 4) {
        if (Math.max(...[0, 1, 2, 3].map((c) => Math.abs(pixels[at + c] - clear[at + c]))) >= 12)
          visiblePixels++;
      }
      return visiblePixels;
    };
    const opticalSamples = [0, 0.6].flatMap((travel) => {
      current = { ...base, particlePhase: base.particlePhase + travel };
      full.configure({ ...settings, particleDensity: 0 });
      const clear = read(full);
      return [0, 0.5, 1].map((density) => {
        full.configure({ ...settings, particleDensity: density, strongerParticles: false });
        const standard = read(full);
        full.configure({ ...settings, particleDensity: density, strongerParticles: true });
        const stronger = read(full);
        return {
          density,
          travel,
          changed: stronger.some((value, index) => value !== standard[index]),
          standardPixels: opticalFootprint(clear, standard),
          strongerPixels: opticalFootprint(clear, stronger),
        };
      });
    });
    const errors = [gl.getError()];
    bare.dispose();
    full.dispose();
    const belowHighMatches = [];
    for (const budget of [RENDER_BUDGETS.low, RENDER_BUDGETS.medium]) {
      const backend = new WebGLBackend(canvas, gl, budget, settings, seed, supplied);
      backend.update(input);
      backend.resize(480, 480, 1);
      const standard = read(backend);
      backend.configure({ ...settings, strongerParticles: true });
      belowHighMatches.push(read(backend).every((value, index) => value === standard[index]));
      errors.push(gl.getError());
      backend.dispose();
    }
    return {
      renderer,
      seed,
      viewport: { width: canvas.width, height: canvas.height, dpr: 1 },
      farVisible,
      rearOutsideVisible,
      rearDepthSamples,
      exteriorDifference,
      excitedDifference,
      opticalSamples,
      belowHighMatches,
      errors,
      captures,
    };
  }, requireRtx);
  if (captures.length) {
    const fsModule = "node:fs/promises";
    const fs = (await import(fsModule)) as {
      writeFile(path: string, value: Uint8Array): Promise<void>;
    };
    for (const { name, png } of captures) {
      const path = info.outputPath(`${name}.png`);
      const bytes = Uint8Array.from(atob(png), (value) => value.charCodeAt(0));
      await fs.writeFile(path, bytes);
      await info.attach(name, { path, contentType: "image/png" });
    }
  }
  await info.attach("particle-optics", {
    body: JSON.stringify(result, null, 2),
    contentType: "application/json",
  });
  if (requireRtx) expect(result.renderer).toMatch(/NVIDIA.*RTX/i);
  console.info("Isolated particle depth/coverage:", result);
  expect(result.errors).toEqual([0, 0, 0]);
  expect(result.farVisible).toBeGreaterThan(0);
  expect(result.rearOutsideVisible).toBeGreaterThan(0);
  expect(result.rearDepthSamples.length).toBeGreaterThan(0);
  expect(
    result.rearDepthSamples.filter(
      ({ isolatedDelta, strongerDelta }) => Math.max(isolatedDelta, strongerDelta) > 12,
    ),
  ).toEqual([]);
  expect(result.exteriorDifference).toBe(0);
  expect(result.excitedDifference).toBeGreaterThan(100);
  expect(result.belowHighMatches).toEqual([true, true]);
  for (const sample of result.opticalSamples) {
    if (sample.density === 0) expect(sample.changed).toBe(false);
    else {
      expect(sample.changed).toBe(true);
      expect(sample.strongerPixels).toBeGreaterThan(sample.standardPixels);
    }
  }
});
