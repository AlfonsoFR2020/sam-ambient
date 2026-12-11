import { expect, test } from "@playwright/test";
import { writeR3 } from "./r3-evidence";

test("R3 bounded hardware renderer cost sample", async ({ page, browser, context }) => {
  test.setTimeout(90_000);
  await page.goto("/tests/fixtures/visual-identity.html");
  const cdp = await context.newCDPSession(page);
  await cdp.send("Performance.enable");
  const browserCdp = await browser.newBrowserCDPSession();
  const before = {
    metrics: await cdp.send("Performance.getMetrics"),
    processes: await browserCdp.send("SystemInfo.getProcessInfo"),
  };
  const result = await page.evaluate(async () => {
    const [{ VisualEngine }, { createWebGLBackend }, { VisualInputAdapter }, { resetUiState }] =
      await Promise.all([
        import("../../src/visual-engine/engine"),
        import("../../src/visual-engine/webgl"),
        import("../../src/visual-engine/input"),
        import("../../src/state/reducer"),
      ]);
    const host = document.createElement("div");
    host.style.cssText = "width:480px;height:480px;position:relative";
    document.body.append(host);
    const contexts: WebGL2RenderingContext[] = [];
    const queryOwners: { gl: WebGL2RenderingContext; query: WebGLQuery; mode: string }[] = [];
    const samples: { mode: string; at: number; submissionMs: number }[] = [];
    let mode = "warmup",
      measured = false,
      renderCount = 0,
      pending = 0,
      maximumPending = 0,
      timerSupported = false;
    const engine = new VisualEngine({
      seed: 0x5a17,
      settings: { quality: "high", deviceProfile: "high_end", reducedMotion: "off" },
      requestFrame(callback) {
        pending++;
        maximumPending = Math.max(maximumPending, pending);
        return requestAnimationFrame((now) => {
          pending--;
          callback(now);
        });
      },
      cancelFrame(handle) {
        pending--;
        cancelAnimationFrame(handle);
      },
      backendFactory(canvas, kind, budget, settings, seed, motion) {
        if (kind !== "webgl2") throw new Error("Actual WebGL required");
        const backend = createWebGLBackend(canvas, budget, settings, seed, motion);
        const gl = canvas.getContext("webgl2");
        if (!backend || !gl) throw new Error("Actual WebGL required");
        contexts.push(gl);
        const ext = gl.getExtension("EXT_disjoint_timer_query_webgl2");
        timerSupported ||= Boolean(ext);
        const render = backend.render.bind(backend);
        backend.render = (now) => {
          const query = measured && ext && renderCount % 6 === 0 ? gl.createQuery() : null;
          if (query) gl.beginQuery(ext.TIME_ELAPSED_EXT, query);
          const started = performance.now();
          render(now);
          const elapsed = performance.now() - started;
          if (query) {
            gl.endQuery(ext.TIME_ELAPSED_EXT);
            queryOwners.push({ gl, query, mode });
          }
          if (measured) samples.push({ mode, at: now, submissionMs: elapsed });
          renderCount++;
        };
        return backend;
      },
    });
    const adapter = new VisualInputAdapter();
    const base = {
      ...resetUiState(),
      connection: "connected" as const,
      sessionId: "r3-cost",
      generationId: "r3-generation",
      provider: "fake",
      model: "synthetic",
    };
    const updateState = (now: number, state: string, index = 0) => {
      const speaking = state === "SPEAKING";
      engine.update(
        adapter.ingest(
          {
            ...base,
            conversationalState: state as typeof base.conversationalState,
            ttsOutputEnabled: true,
            playbackGenerationId: speaking ? "r3-generation" : undefined,
            lastMonotonicByType: { "tts.level": now },
            metrics: {
              rms: 0,
              peak: 0,
              speechProbability: 0,
              playbackEnvelope: speaking ? 0.2 + 0.3 * Math.sin(index * 0.37) ** 2 : 0,
            },
          },
          now,
        ),
      );
    };
    const displayFrames = async (count: number, state = "IDLE") => {
      for (let i = 0; i < count; i++) {
        const now = await new Promise<number>((resolve) => requestAnimationFrame(resolve));
        // Only fake speech publishes continuous meter events. Static idle/reduced
        // samples must not inject a new authoritative snapshot every display frame.
        if (state === "SPEAKING") updateState(now, state, i);
      }
    };
    const runs = [];
    const modes = [
      { name: "low-idle", quality: "low", state: "IDLE" },
      { name: "medium-idle", quality: "medium", state: "IDLE" },
      { name: "high-idle", quality: "high", state: "IDLE" },
      { name: "high-thinking", quality: "high", state: "THINKING" },
      { name: "high-fake-speaking", quality: "high", state: "SPEAKING" },
      { name: "high-reduced", quality: "high", state: "IDLE", reduced: true },
      { name: "high-hidden", quality: "high", state: "IDLE", hidden: true },
    ] as const;
    engine.update(adapter.ingest(base, performance.now()));
    engine.mount(host);
    try {
      for (let repeat = 0; repeat < 2; repeat++) {
        for (const item of modes) {
          measured = false;
          engine.setVisible(!("hidden" in item));
          engine.configure({
            quality: item.quality,
            reducedMotion: "reduced" in item ? "on" : "off",
          });
          updateState(performance.now(), item.state);
          await displayFrames(20, item.state);
          // This display runs above 120 Hz: twenty frames can be shorter than the
          // real 200-ms settling allowance. Observe callback retirement instead.
          if ("reduced" in item)
            for (let frame = 0; frame < 120 && pending; frame++) await displayFrames(1);
          mode = `${item.name}-${repeat}`;
          measured = true;
          const start = performance.now();
          await displayFrames(50, item.state);
          measured = false;
          runs.push({
            name: mode,
            durationMs: performance.now() - start,
            ...engine.diagnosticSnapshot(),
          });
        }
      }
      const gpuSamples: { mode: string; gpuMs: number }[] = [];
      let disjointContexts = 0;
      for (const gl of contexts) {
        const ext = gl.getExtension("EXT_disjoint_timer_query_webgl2");
        const disjoint = ext ? Boolean(gl.getParameter(ext.GPU_DISJOINT_EXT)) : true;
        if (disjoint) disjointContexts++;
        for (const owner of queryOwners.filter((q) => q.gl === gl)) {
          if (!disjoint && gl.getQueryParameter(owner.query, gl.QUERY_RESULT_AVAILABLE))
            gpuSamples.push({
              mode: owner.mode,
              gpuMs: gl.getQueryParameter(owner.query, gl.QUERY_RESULT) / 1e6,
            });
          gl.deleteQuery(owner.query);
        }
      }
      const remount = [];
      for (let i = 0; i < 3; i++) {
        engine.dispose();
        remount.push({ cycle: i, pendingAfterDispose: pending });
        host.style.width = `${360 + i * 80}px`;
        host.style.height = `${400 + i * 40}px`;
        engine.mount(host);
        engine.setVisible(true);
        engine.configure({ quality: "low", reducedMotion: "off" });
        await displayFrames(3);
      }
      const gl = contexts.at(-1);
      if (!gl) throw new Error("No GL");
      const debug = gl.getExtension("WEBGL_debug_renderer_info");
      const renderer = debug
        ? gl.getParameter(debug.UNMASKED_RENDERER_WEBGL)
        : gl.getParameter(gl.RENDERER);
      engine.dispose();
      return {
        runs,
        samples,
        gpuSamples,
        timerSupported,
        disjointContexts,
        remount,
        maximumPending,
        pendingAfterDispose: pending,
        renderer,
        error: gl.getError(),
        warmupDisplayFrames: 20,
        measuredDisplayFrames: 50,
        repeats: 2,
        cssSize: [480, 480],
        scope:
          "RAF-paced actual engine; JS submission and available disjoint-checked GPU queries. No VRAM or model coexistence measurement.",
      };
    } finally {
      engine.dispose();
      for (const gl of contexts) gl.getExtension("WEBGL_lose_context")?.loseContext();
      host.remove();
    }
  });
  const after = {
    metrics: await cdp.send("Performance.getMetrics"),
    processes: await browserCdp.send("SystemInfo.getProcessInfo"),
  };
  await writeR3("renderer/performance.json", {
    ...result,
    before,
    after,
    browser: browser.version(),
    limits:
      "CDP CPUTime belongs to this test browser; JS heap is not process memory or VRAM. Timings include scheduling and instrumentation. No portable FPS gate.",
  });
  expect(result.error).toBe(0);
  expect(result.pendingAfterDispose).toBe(0);
  expect(result.remount.every((cycle) => cycle.pendingAfterDispose === 0)).toBe(true);
  expect(result.maximumPending).toBeLessThanOrEqual(2);
  for (const run of result.runs.filter((item) => /hidden|reduced/.test(item.name)))
    expect(result.samples.filter((sample) => sample.mode === run.name)).toHaveLength(0);
});
