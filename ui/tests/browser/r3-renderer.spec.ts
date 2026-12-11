import { expect, test } from "@playwright/test";
import type { UiState } from "../../src/protocol/types";
import { writeR3 } from "./r3-evidence";

test("R3 actual WebGL lifecycle and particle ownership", async ({ page }) => {
  await page.goto("/tests/fixtures/visual-identity.html");
  const result = await page.evaluate(async () => {
    const [{ VisualEngine }, { VisualInputAdapter }, { resetUiState }] = await Promise.all([
      import("../../src/visual-engine/engine"),
      import("../../src/visual-engine/input"),
      import("../../src/state/reducer"),
    ]);
    const frames = async (count = 3) => {
      for (let i = 0; i < count; i++)
        await new Promise<number>((resolve) => requestAnimationFrame(resolve));
    };
    const owned = new Map<string, Set<unknown>>();
    const contexts: WebGL2RenderingContext[] = [];
    const pending = new Set<number>();
    const callbacks: FrameRequestCallback[] = [];
    const pointCounts = new Set<number>();
    let draws = 0,
      maxPending = 0;
    const host = document.createElement("div");
    host.style.cssText = "width:480px;height:480px;position:relative";
    document.body.append(host);
    const engine = new VisualEngine({
      seed: 0x5a17,
      settings: { quality: "low", deviceProfile: "high_end", reducedMotion: "off" },
      requestFrame(callback) {
        callbacks.push(callback);
        const id = requestAnimationFrame((now) => {
          pending.delete(id);
          callback(now);
        });
        pending.add(id);
        maxPending = Math.max(maxPending, pending.size);
        return id;
      },
      cancelFrame(id) {
        pending.delete(id);
        cancelAnimationFrame(id);
      },
      createCanvas() {
        const canvas = document.createElement("canvas");
        const original = canvas.getContext.bind(canvas);
        canvas.getContext = ((kind: string, options?: unknown) => {
          const context = original(kind as "webgl2", options);
          if (
            kind === "webgl2" &&
            context instanceof WebGL2RenderingContext &&
            !contexts.includes(context)
          ) {
            const gl = context;
            contexts.push(gl);
            const api = gl as unknown as Record<string, (...args: unknown[]) => unknown>;
            for (const type of [
              "Buffer",
              "Program",
              "Shader",
              "VertexArray",
              "Texture",
              "Framebuffer",
            ]) {
              const live = owned.get(type) ?? new Set<unknown>();
              owned.set(type, live);
              const create = api[`create${type}`].bind(gl),
                retire = api[`delete${type}`].bind(gl);
              api[`create${type}`] = (...args) => {
                const item = create(...args);
                if (item) live.add(item);
                return item;
              };
              api[`delete${type}`] = (item) => {
                if (item) live.delete(item);
                return retire(item);
              };
            }
            for (const method of ["drawArrays", "drawElements"]) {
              const draw = api[method].bind(gl);
              api[method] = (...args) => {
                draws++;
                if (method === "drawArrays" && args[0] === gl.POINTS)
                  pointCounts.add(Number(args[2]));
                return draw(...args);
              };
            }
          }
          return context;
        }) as typeof canvas.getContext;
        return canvas;
      },
    });
    const adapter = new VisualInputAdapter();
    let stamp = 0;
    const base: UiState = {
      ...resetUiState(),
      connection: "connected",
      sessionId: "r3-renderer",
      provider: "fake",
      model: "synthetic",
      generationId: "generation",
    };
    const update = (state: UiState) => {
      const input = adapter.ingest(state, performance.now());
      engine.update(input);
      return input;
    };
    update(base);
    engine.mount(host);
    const tiers = [],
      states = [];
    try {
      for (const quality of ["low", "medium", "high"] as const) {
        engine.configure({ quality });
        await frames();
        tiers.push({
          requestedQuality: quality,
          ...engine.diagnosticSnapshot(),
          liveResources: Object.fromEntries([...owned].map(([key, value]) => [key, value.size])),
        });
      }
      for (const state of ["IDLE", "LISTENING", "THINKING", "SPEAKING"] as const) {
        update({
          ...base,
          conversationalState: state,
          microphoneEnabled: state === "LISTENING",
          ttsOutputEnabled: true,
          playbackGenerationId: state === "SPEAKING" ? "generation" : undefined,
          lastMonotonicByType: { "voice.level": ++stamp, "tts.level": ++stamp },
          metrics: { rms: 0.5, peak: 0.6, speechProbability: 0.9, playbackEnvelope: 0.55 },
        });
        await frames();
        states.push({ state, foreground: engine.diagnosticSnapshot().foreground });
      }
      const disconnected = update({ ...base, connection: "offline", microphoneEnabled: true });
      const disconnectedAudioEmpty = !disconnected.audio.input && !disconnected.audio.output;
      engine.setVisible(false);
      const hiddenStart = draws;
      await frames();
      const hiddenDraws = draws - hiddenStart;
      engine.setVisible(true);
      update(base);
      engine.configure({ reducedMotion: "on" });
      // The existing contract permits a 200-ms settling transition. Wait on
      // actual callback retirement, bounded by 60 display frames, not a sleep.
      for (let i = 0; i < 60 && pending.size; i++) await frames(1);
      const reducedSettled = pending.size === 0;
      const reducedStart = draws;
      await frames();
      const reducedDraws = draws - reducedStart;
      engine.configure({ reducedMotion: "off" });
      const priorContexts = contexts.length;
      const gl = contexts.at(-1);
      if (!gl) throw new Error("Actual WebGL2 required");
      const extension = gl.getExtension("WEBGL_lose_context");
      let restored = false;
      if (extension) {
        const lost = new Promise((resolve) =>
          gl.canvas.addEventListener("webglcontextlost", resolve, { once: true }),
        );
        extension.loseContext();
        await lost;
        await frames(5);
        restored = engine.rendererKind === "webgl2" && contexts.length > priorContexts;
      }
      engine.dispose();
      engine.mount(host);
      const afterMount = draws;
      callbacks[0]?.(performance.now());
      const staleCallbackDraws = draws - afterMount;
      await frames();
      const current = contexts.at(-1);
      if (!current) throw new Error("No current GL context");
      const debug = current.getExtension("WEBGL_debug_renderer_info");
      const renderer = debug
        ? current.getParameter(debug.UNMASKED_RENDERER_WEBGL)
        : current.getParameter(current.RENDERER);
      const error = current.getError();
      engine.dispose();
      await frames();
      return {
        tiers,
        states,
        disconnectedAudioEmpty,
        hiddenDraws,
        reducedDraws,
        reducedSettled,
        pointCounts: [...pointCounts].sort((a, b) => a - b),
        contextLossSupported: Boolean(extension),
        restored,
        staleCallbackDraws,
        maxPending,
        pendingAfterDispose: pending.size,
        remainingResources: Object.fromEntries([...owned].map(([key, value]) => [key, value.size])),
        renderer,
        browser: navigator.userAgent,
        error,
        contextsCreated: contexts.length,
        scope:
          "actual WebGL objects and calls; normalized synthetic state, no audio, no VRAM claim",
      };
    } finally {
      engine.dispose();
      for (const gl of contexts) gl.getExtension("WEBGL_lose_context")?.loseContext();
      host.remove();
    }
  });
  await writeR3("renderer/lifecycle.json", result);
  expect(result.tiers.map((tier) => tier.particleBudget)).toEqual([12, 24, 64]);
  expect(result.tiers.every((tier) => tier.renderer === "webgl2")).toBe(true);
  expect(result.disconnectedAudioEmpty).toBe(true);
  expect(result.hiddenDraws).toBe(0);
  expect(result.reducedDraws).toBe(0);
  expect(result.reducedSettled).toBe(true);
  expect(result.pointCounts).toEqual([12, 24, 64]);
  expect(result.pendingAfterDispose).toBe(0);
  expect(Object.values(result.remainingResources).every((count) => count === 0)).toBe(true);
  expect(result.staleCallbackDraws).toBe(0);
  expect(result.maxPending).toBeLessThanOrEqual(2);
  expect(result.error).toBe(0);
  if (result.contextLossSupported) expect(result.restored).toBe(true);
});
