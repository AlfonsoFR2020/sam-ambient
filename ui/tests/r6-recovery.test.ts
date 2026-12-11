import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { StartupCard } from "../src/App";
import { ConversationControls } from "../src/ConversationControls";
import { audioControlUnavailable } from "../src/controls/model";
import { ProtocolClient } from "../src/state/client";
import { reduceProtocolEvent, resetUiState, withConnection } from "../src/state/reducer";
import { FaultClock, FaultTransport } from "./fixtures/conversation-faults";
import { savedSession } from "./fixtures/r5-continuity";

it("R6-C replacement transport cannot enable retained Controls or accept pre-snapshot state", async () => {
  const transport = new FaultTransport();
  const clock = new FaultClock();
  const client = new ProtocolClient(transport, clock);
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  const ready = savedSession("r6-session");
  ready.payload.model = "exact-old";
  ready.payload.provider = "local";
  ready.payload.audio_settings = { input_gain: 1, output_gain: 1 };
  transport.observers[0].onEvent(ready);
  try {
    transport.observers[0].onDisconnect();
    clock.advance(600);
    await Promise.resolve();
    await Promise.resolve();
    expect(client.getSnapshot().connection).toBe("connecting");
    expect(audioControlUnavailable(client.getSnapshot())).toContain("Reconnect");
    expect(
      renderToStaticMarkup(
        createElement(ConversationControls, { state: client.getSnapshot(), act: () => {} }),
      ),
    ).toContain("Reconnect before changing conversations");
    const before = client.getSnapshot();
    transport.observers.at(-1)?.onEvent({
      protocol: 1,
      type: "provider.discovery",
      monotonic_ms: 50,
      session_id: "r6-session",
      payload: { state: "ready", model: "unconfirmed", provider: "other", request_id: "retired" },
    });
    expect(client.getSnapshot()).toBe(before);
    await expect(
      client.sendControl({
        protocol: 1,
        type: "control.user_message.submit",
        command_id: "too-early",
        monotonic_ms: 50,
        session_id: "r6-session",
        payload: { text: "Synthetic request" },
      }),
    ).rejects.toThrow();
    expect(transport.sent).toHaveLength(0);
    transport.observers.at(-1)?.onEvent({ ...ready, monotonic_ms: 100 });
    expect(client.getSnapshot().connection).toBe("connected");
    expect(client.getSnapshot().model).toBe("exact-old");
  } finally {
    client.stop();
  }
});

it("R6-C startup speech facts explicitly mark retained availability after connection loss", () => {
  const ready = savedSession();
  ready.payload.stt_status = "ready";
  ready.payload.tts_backend = "windows-system-speech";
  const state = reduceProtocolEvent(resetUiState(), ready);
  const html = renderToStaticMarkup(
    createElement(StartupCard, { state: withConnection(state, "offline"), embedded: true }),
  );
  expect(html).toMatch(/Speech input<\/dt><dd>Available \(last known\)<\/dd>/);
  expect(html).toMatch(/Spoken output<\/dt><dd>Available \(last known\)<\/dd>/);
  expect(html).toContain("Reconnect to Sam");
});

it("R6-D queued telemetry cannot restore an old audio envelope after disconnect", async () => {
  const transport = new FaultTransport();
  const clock = new FaultClock();
  const client = new ProtocolClient(transport, clock);
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  transport.observers[0].onEvent(savedSession("r6-session"));
  transport.emit(
    "voice.level",
    2,
    { rms: 0.9, peak: 1, speech_probability: 0.9 },
    { session_id: "r6-session" },
  );
  expect(client.getSnapshot().metrics.rms).toBe(0);
  transport.observers[0].onDisconnect();
  clock.advance(16);
  expect(client.getSnapshot().connection).toBe("offline");
  expect(client.getSnapshot().metrics.rms).toBe(0);
  client.stop();
});

it("R6-D an obsolete animation callback cannot flush or retire a new connection's frame", async () => {
  class CapturingClock extends FaultClock {
    callbacks: (() => void)[] = [];
    override frame(callback: () => void) {
      this.callbacks.push(callback);
      return super.frame(callback);
    }
  }
  const clock = new CapturingClock();
  const transport = new FaultTransport();
  const client = new ProtocolClient(transport, clock);
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  const ready = savedSession("r6-session");
  transport.observers[0].onEvent(ready);
  transport.emit("voice.level", 2, { rms: 0.9 }, { session_id: "r6-session" });
  const old = clock.callbacks[0];
  transport.observers[0].onDisconnect();
  clock.advance(600);
  await Promise.resolve();
  await Promise.resolve();
  transport.observers.at(-1)?.onEvent({ ...ready, monotonic_ms: 100 });
  transport.emit("voice.level", 101, { rms: 0.4 }, { session_id: "r6-session" });
  old();
  expect(client.getSnapshot().metrics.rms).toBe(0);
  clock.advance(16);
  expect(client.getSnapshot().metrics.rms).toBe(0.4);
  client.stop();
  clock.callbacks.at(-1)?.();
  expect(client.getSnapshot().metrics.rms).toBe(0);
});
