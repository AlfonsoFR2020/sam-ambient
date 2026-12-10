import { expect, it } from "vitest";
import { resetUiState } from "../src/state/reducer";
import type { RendererBackend } from "../src/visual-engine/backend";
import { VisualEngine } from "../src/visual-engine/engine";
import { VisualInputAdapter } from "../src/visual-engine/input";

function fixture() {
  const jobs = new Map<number, FrameRequestCallback>();
  const canvases: { listeners: Map<string, EventListener> }[] = [];
  let serial = 0,
    renders = 0,
    created = 0,
    disposed = 0;
  const host = {
    dataset: {},
    classList: { add() {}, remove() {} },
    appendChild() {},
    getBoundingClientRect: () => ({ width: 320, height: 480 }),
  } as unknown as HTMLElement;
  const engine = new VisualEngine({
    requestFrame: (cb) => {
      jobs.set(++serial, cb);
      return serial;
    },
    cancelFrame: (id) => {
      jobs.delete(id);
    },
    createCanvas: () => {
      const listeners = new Map<string, EventListener>();
      const canvas = {
        listeners,
        dataset: {},
        style: {},
        setAttribute() {},
        remove() {},
        addEventListener: (key: string, cb: EventListener) => listeners.set(key, cb),
        removeEventListener: (key: string) => listeners.delete(key),
      };
      canvases.push(canvas);
      return canvas as unknown as HTMLCanvasElement;
    },
    backendFactory: (_canvas, kind) => {
      created++;
      return {
        kind,
        update() {},
        configure() {},
        resize() {},
        setObjectOrientation() {},
        render() {
          renders++;
        },
        dispose() {
          disposed++;
        },
      } as RendererBackend;
    },
  });
  engine.update(
    new VisualInputAdapter().ingest(
      {
        ...resetUiState(),
        connection: "connected",
        provider: "local",
        model: "chat",
        sessionId: "session",
      },
      0,
    ),
  );
  engine.mount(host);
  return { engine, host, jobs, canvases, stats: () => ({ renders, created, disposed }) };
}

it.each(["hide", "remount"])("fences obsolete animation callbacks after %s", (mode) => {
  const f = fixture();
  const stale = [...f.jobs.values()][0];
  if (mode === "hide") {
    f.engine.setVisible(false);
    f.engine.setVisible(true);
  } else {
    f.engine.dispose();
    f.engine.mount(f.host);
  }
  const before = f.stats().renders;
  stale(1000);
  expect(f.stats().renders).toBe(before);
  expect(f.jobs.size).toBe(1);
  f.engine.dispose();
  expect(f.jobs.size).toBe(0);
  expect(f.stats().created).toBe(f.stats().disposed);
});

it.each(["remount", "disable"])("cannot restore a retired context after %s", (mode) => {
  const f = fixture();
  f.canvases[0].listeners.get("webglcontextlost")?.({ preventDefault() {} } as Event);
  const stale = [...f.jobs.values()].at(-1);
  if (!stale) throw new Error("Expected a bounded restoration attempt");
  if (mode === "remount") {
    f.engine.dispose();
    f.engine.mount(f.host);
  } else {
    f.engine.configure({ enabled: false });
    f.engine.configure({ enabled: true });
  }
  const before = f.stats().created;
  stale(1000);
  expect(f.stats().created).toBe(before);
  f.engine.dispose();
  expect(f.jobs.size).toBe(0);
  expect(f.stats().created).toBe(f.stats().disposed);
});
