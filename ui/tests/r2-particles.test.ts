import { expect, it } from "vitest";
import { VisualInputAdapter } from "../src/visual-engine/input";
import { particleVisibilityOptics } from "../src/visual-engine/particles";
import { faultClient } from "./fixtures/conversation-faults";

it("keeps baseline optics at zero and below High, with bounded gain on the opt-in High path", () => {
  const baseline = { size: 1, opacity: 1 };
  expect(particleVisibilityOptics(false, "high", 1)).toEqual(baseline);
  expect(particleVisibilityOptics(true, "high", 0)).toEqual(baseline);
  for (const tier of ["low", "medium"] as const)
    expect(particleVisibilityOptics(true, tier, 1)).toEqual(baseline);
  for (const density of [0.25, 0.5, 1]) {
    const optics = particleVisibilityOptics(true, "high", density);
    expect(optics.size).toBeGreaterThan(1);
    expect(optics.size ** 2).toBeLessThan(1.7);
    expect(optics.opacity).toBeGreaterThan(1);
    expect(optics.opacity).toBeLessThanOrEqual(1.25);
  }
});

it("retires measured input on disconnect and does not revive it without a new frame", async () => {
  const { client, transport, clock } = await faultClient();
  const adapter = new VisualInputAdapter();
  try {
    transport.emit("voice.level", 1, { rms: 0.8, peak: 0.9, speech_probability: 0.8 });
    clock.advance(20);
    expect(adapter.ingest(client.getSnapshot(), clock.now).audio.input).toBeDefined();
    transport.observers.at(-1)?.onDisconnect();
    expect(adapter.ingest(client.getSnapshot(), clock.now + 1).audio.input).toBeUndefined();
    clock.advance(600);
    await Promise.resolve();
    await Promise.resolve();
    transport.emit("system.ready", 1000, {
      state: "IDLE",
      provider: "local",
      model: "exact-model",
    });
    expect(adapter.ingest(client.getSnapshot(), clock.now + 2).audio.input).toBeUndefined();
  } finally {
    client.stop();
  }
});
