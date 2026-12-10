import { describe, expect, it } from "vitest";
import { ProtocolClient, VisualizationCoalescer } from "../src/state/client";
import type {
  ProtocolTransport,
  RuntimeScheduler,
  TransportObserver,
  TransportSession,
} from "../src/transport/transport";

class ManualScheduler implements RuntimeScheduler {
  frames: Array<() => void> = [];
  delays: Array<() => void> = [];

  frame(callback: () => void): () => void {
    this.frames.push(callback);
    return () => {
      this.frames = this.frames.filter((candidate) => candidate !== callback);
    };
  }

  delay(callback: () => void): () => void {
    this.delays.push(callback);
    return () => {
      this.delays = this.delays.filter((candidate) => candidate !== callback);
    };
  }

  runFrame(): void {
    this.frames.shift()?.();
  }

  runDelay(): void {
    this.delays.shift()?.();
  }
}

class ControlledTransport implements ProtocolTransport {
  readonly name = "controlled";
  observers: TransportObserver[] = [];
  sent: unknown[] = [];

  async connect(observer: TransportObserver): Promise<TransportSession> {
    this.observers.push(observer);
    return {
      send: (message) => {
        this.sent.push(message);
      },
      close() {},
    };
  }
}

class FailOnceTransport extends ControlledTransport {
  attempts = 0;

  override async connect(observer: TransportObserver): Promise<TransportSession> {
    this.attempts += 1;
    if (this.attempts === 1) throw new Error("Sam core WebSocket connection failed");
    return super.connect(observer);
  }
}

const flushPromises = async () => {
  await Promise.resolve();
  await Promise.resolve();
};

describe("protocol client", () => {
  it("projects typed admission separately from commitment and retires rejected Quit", async () => {
    const transport = new ControlledTransport(),
      scheduler = new ManualScheduler();
    const client = new ProtocolClient(transport, scheduler);
    client.start();
    await flushPromises();
    await client.sendControl({
      protocol: 1,
      type: "control.user_message.submit",
      command_id: "typed",
      monotonic_ms: 1,
      payload: { text: "Hello" },
    });
    expect(client.getSnapshot().pendingUserMessageId).toBe("typed");
    transport.observers[0].onEvent({
      protocol: 1,
      type: "control.acknowledged",
      monotonic_ms: 2,
      payload: { command_type: "control.user_message.submit", command_id: "typed" },
    });
    expect(client.getSnapshot().pendingUserMessageId).toBe("typed");
    transport.observers[0].onEvent({
      protocol: 1,
      type: "turn.committed",
      monotonic_ms: 3,
      turn_id: "turn",
      generation_id: "generation",
      payload: { command_id: "typed", text: "Hello" },
    });
    expect(client.getSnapshot().pendingUserMessageId).toBeUndefined();
    await client.sendControl({
      protocol: 1,
      type: "control.application.quit",
      command_id: "quit",
      monotonic_ms: 4,
      payload: {},
    });
    expect(client.getSnapshot().pendingShutdownId).toBe("quit");
    transport.observers[0].onEvent({
      protocol: 1,
      type: "control.rejected",
      monotonic_ms: 5,
      payload: {
        command_type: "control.application.quit",
        command_id: "quit",
        error: "not applied",
      },
    });
    expect(client.getSnapshot().pendingShutdownId).toBeUndefined();
    expect(client.getSnapshot().applicationStopped).not.toBe(true);
    client.stop();
  });
  it("preserves Memory operation payloads, revisions and separate terminal records", async () => {
    const transport = new ControlledTransport();
    const client = new ProtocolClient(transport, new ManualScheduler());
    client.start();
    await flushPromises();
    const operations: [string, Record<string, unknown>][] = [
      [
        "memory.create",
        { content: "Synthetic owner preference", kind: "preference", scope: "personal" },
      ],
      ["memory.list", { query: "", scope: "all", review: "all", offset: 0 }],
      ["memory.get", { id: "record" }],
      ["memory.approve", { id: "record", revision: 1 }],
      ["memory.correct", { id: "record", revision: 2, content: "Synthetic corrected preference" }],
      ["memory.delete", { id: "record", revision: 3 }],
    ];
    const ids = new Set<string>();
    for (const [index, [capability, args]] of operations.entries()) {
      const id = await client.executeCapability(capability, args);
      expect(id).toBeTruthy();
      ids.add(id as string);
      expect(transport.sent.at(-1)).toMatchObject({
        type: "control.capability.execute",
        command_id: id,
        payload: { capability, arguments: args, sequence: index + 1 },
      });
      transport.observers[0].onEvent({
        protocol: 1,
        type: "capability.state",
        monotonic_ms: index + 1,
        payload: { request_id: id, capability, state: "completed", result: {} },
      });
      expect(client.getAgencySnapshot().find((action) => action.id === id)?.state).toBe(
        "completed",
      );
      expect(client.getSnapshot().pendingCommandIds).toEqual([]);
      expect(client.getSnapshot().transcript).toHaveLength(0);
    }
    expect(ids.size).toBe(operations.length);
    client.stop();
  });

  it("keeps agency terminal results separate and ignores a late rejection", async () => {
    const transport = new ControlledTransport();
    const client = new ProtocolClient(transport, new ManualScheduler());
    client.start();
    await flushPromises();
    await client.executeCapability("files.read", { root: "workspace", path: "note.txt" });
    const id = client.getAgencySnapshot()[0].id;
    transport.observers[0].onEvent({
      protocol: 1,
      type: "capability.state",
      monotonic_ms: 1,
      payload: {
        request_id: id,
        capability: "files.read",
        state: "completed",
        result: { text: "data" },
      },
    });
    expect(client.getSnapshot().pendingCommandIds).toEqual([]);
    transport.observers[0].onEvent({
      protocol: 1,
      type: "control.rejected",
      monotonic_ms: 2,
      payload: { command_id: id, error: "late rejection" },
    });
    expect(client.getAgencySnapshot()[0].state).toBe("completed");
    expect(client.getAgencySnapshot()[0].output).toContain("data");
    expect(client.getSnapshot().protocolError).toBeUndefined();
    expect(client.getSnapshot().transcript).toHaveLength(0);
    client.stop();
  });

  it("bounds console history without evicting a live action", async () => {
    const transport = new ControlledTransport();
    const client = new ProtocolClient(transport, new ManualScheduler());
    client.start();
    await flushPromises();
    await client.executeCapability("files.read", { root: "workspace", path: "slow.txt" });
    const active = client.getAgencySnapshot()[0].id;
    for (let index = 0; index < 70; index++) {
      await client.executeCapability("system.info", {});
      const id = client.getAgencySnapshot().at(-1)?.id;
      transport.observers[0].onEvent({
        protocol: 1,
        type: "capability.state",
        monotonic_ms: index + 1,
        payload: { request_id: id, capability: "system.info", state: "completed", result: {} },
      });
    }
    expect(client.getAgencySnapshot()).toHaveLength(64);
    expect(client.getAgencySnapshot()[0].id).toBe(active);
    expect(client.getAgencySnapshot()[0].state).toBe("queued");
    transport.observers[0].onDisconnect();
    expect(client.getAgencySnapshot()[0].state).toBe("uncertain");
    client.stop();
  });

  it("unconfirmed Console admission remains uncertain without automatic commands", async () => {
    const transport = new ControlledTransport();
    const scheduler = new ManualScheduler();
    const client = new ProtocolClient(transport, scheduler);
    client.start();
    await flushPromises();
    await client.executeCapability("system.info", {});
    scheduler.runDelay();
    expect(client.getAgencySnapshot()[0].state).toBe("uncertain");
    expect(transport.sent).toHaveLength(1);
    client.stop();
    await expect(client.cancelCapability("old")).resolves.toBeUndefined();
  });

  it("clears a transient startup connection error after reconnect succeeds", async () => {
    const transport = new FailOnceTransport();
    const scheduler = new ManualScheduler();
    const client = new ProtocolClient(transport, scheduler, 5);
    client.start();
    await flushPromises();
    expect(client.getSnapshot().protocolError).toContain("WebSocket connection failed");
    scheduler.runDelay();
    await flushPromises();
    expect(client.getSnapshot()).toMatchObject({ connection: "connected" });
    expect(client.getSnapshot().protocolError).toBeUndefined();
    client.stop();
  });
  it("stops reconnecting after acknowledged application shutdown", async () => {
    const transport = new ControlledTransport();
    const scheduler = new ManualScheduler();
    const client = new ProtocolClient(transport, scheduler, 5);
    client.start();
    await flushPromises();
    transport.observers[0]?.onEvent({
      protocol: 1,
      type: "system.ready",
      monotonic_ms: 1,
      session_id: "session",
      payload: {
        state: "IDLE",
        provider: "lm-studio",
        model: "local-model",
        selection_reason: "local priority",
      },
    });
    expect(client.getSnapshot()).toMatchObject({ provider: "lm-studio", model: "local-model" });
    await client.sendControl({
      protocol: 1,
      type: "control.application.quit",
      command_id: "quit",
      monotonic_ms: 2,
      session_id: "session",
      payload: {},
    });
    transport.observers[0]?.onEvent({
      protocol: 1,
      type: "control.acknowledged",
      monotonic_ms: 2,
      session_id: "session",
      payload: {
        command_id: "quit",
        command_type: "control.application.quit",
        application_stopping: true,
      },
    });
    transport.observers[0]?.onDisconnect("closed");
    scheduler.runDelay();
    await flushPromises();
    expect(client.getSnapshot()).toMatchObject({ connection: "offline", applicationStopped: true });
    expect(scheduler.delays).toHaveLength(0);
    expect(transport.observers).toHaveLength(1);
  });
  it("coalesces a high-frequency visualization burst to the newest frame", () => {
    const coalescer = new VisualizationCoalescer();
    for (let index = 0; index < 100; index += 1) {
      coalescer.push({
        protocol: 1,
        type: "voice.level",
        monotonic_ms: index,
        payload: { rms: index / 100 },
      });
    }
    const [latest] = coalescer.flush();
    expect(latest?.monotonic_ms).toBe(99);
    expect(coalescer.dropped).toBe(99);
  });

  it("goes offline and reconnects without accepting callbacks from the old connection", async () => {
    const transport = new ControlledTransport();
    const scheduler = new ManualScheduler();
    const client = new ProtocolClient(transport, scheduler, 5);
    client.start();
    await flushPromises();
    expect(transport.observers).toHaveLength(1);
    expect(client.getSnapshot().connection).toBe("connected");

    transport.observers[0]?.onDisconnect("test");
    expect(client.getSnapshot().conversationalState).toBe("OFFLINE");
    scheduler.runDelay();
    await flushPromises();
    expect(transport.observers).toHaveLength(2);

    transport.observers[0]?.onEvent({
      protocol: 1,
      type: "voice.state_changed",
      monotonic_ms: 99,
      payload: { to: "ERROR" },
    });
    expect(client.getSnapshot().conversationalState).toBe("OFFLINE");
    transport.observers[1]?.onEvent({
      protocol: 1,
      type: "system.ready",
      monotonic_ms: 100,
      payload: { state: "IDLE" },
    });
    expect(client.getSnapshot().conversationalState).toBe("IDLE");
    client.stop();
  });

  it("flushes only the latest metric value on the next visual frame", async () => {
    const transport = new ControlledTransport();
    const scheduler = new ManualScheduler();
    const client = new ProtocolClient(transport, scheduler);
    client.start();
    await flushPromises();
    for (let index = 1; index <= 20; index += 1) {
      transport.observers[0]?.onEvent({
        protocol: 1,
        type: "voice.level",
        monotonic_ms: index,
        payload: { rms: index / 20, peak: 0.5, speech_probability: 0.2 },
      });
    }
    expect(scheduler.frames).toHaveLength(1);
    scheduler.runFrame();
    expect(client.getSnapshot().metrics.rms).toBe(1);
    expect(client.getSnapshot().droppedVisualizationEvents).toBe(19);
    client.stop();
  });

  it("sends emergency control through the active session and clears it on acknowledgement", async () => {
    const transport = new ControlledTransport();
    const scheduler = new ManualScheduler();
    const client = new ProtocolClient(transport, scheduler);
    client.start();
    await flushPromises();
    await client.sendControl({
      protocol: 1,
      type: "control.emergency_stop",
      command_id: "emergency",
      monotonic_ms: 10,
      payload: { targets: ["model_generation", "tts_queue", "playback"] },
    });
    expect(transport.sent).toHaveLength(1);
    expect(client.getSnapshot().pendingCommandIds).toEqual(["emergency"]);
    transport.observers[0]?.onEvent({
      protocol: 1,
      type: "control.acknowledged",
      monotonic_ms: 11,
      payload: { command_id: "emergency", status: "applied" },
    });
    expect(client.getSnapshot().pendingCommandIds).toHaveLength(0);
    client.stop();
  });

  it("retires a text command when its turn event precedes acknowledgement", async () => {
    const transport = new ControlledTransport();
    const scheduler = new ManualScheduler();
    const client = new ProtocolClient(transport, scheduler);
    client.start();
    await flushPromises();
    await client.sendControl({
      protocol: 1,
      type: "control.user_message.submit",
      command_id: "text-command",
      monotonic_ms: 10,
      payload: { text: "Hello" },
    });
    transport.observers[0]?.onEvent({
      protocol: 1,
      type: "transcript.final",
      monotonic_ms: 11,
      session_id: "session",
      turn_id: "turn-1",
      generation_id: "generation-1",
      payload: { role: "user", text: "Hello", command_id: "text-command" },
    });
    expect(client.getSnapshot().pendingCommandIds).toEqual([]);
    scheduler.runDelay();
    expect(client.getSnapshot().protocolError).toBeUndefined();
    transport.observers[0]?.onEvent({
      protocol: 1,
      type: "control.rejected",
      monotonic_ms: 12,
      session_id: "session",
      payload: {
        command_id: "text-command",
        command_type: "control.user_message.submit",
        error: "late acknowledgement",
      },
    });
    expect(client.getSnapshot().protocolError).toBeUndefined();
    expect(client.getSnapshot().turnId).toBe("turn-1");
    client.stop();
  });

  it("retires a cancelled text command before any transcript or acknowledgement", async () => {
    const transport = new ControlledTransport();
    const scheduler = new ManualScheduler();
    const client = new ProtocolClient(transport, scheduler);
    client.start();
    await flushPromises();
    await client.sendControl({
      protocol: 1,
      type: "control.user_message.submit",
      command_id: "cancelled-command",
      monotonic_ms: 1,
      payload: { text: "Superseded" },
    });
    transport.observers[0]?.onEvent({
      protocol: 1,
      type: "model.cancelled",
      monotonic_ms: 2,
      session_id: "session",
      turn_id: "cancelled-turn",
      generation_id: "cancelled-generation",
      payload: { reason: "superseded_by_new_user_turn", command_id: "cancelled-command" },
    });
    expect(client.getSnapshot().pendingCommandIds).toEqual([]);
    expect(client.getSnapshot().conversationalState).toBe("IDLE");
    scheduler.runDelay();
    expect(client.getSnapshot().protocolError).toBeUndefined();
    client.stop();
  });

  it("releases a superseded command even when its terminal is stale for the current turn", async () => {
    const transport = new ControlledTransport();
    const scheduler = new ManualScheduler();
    const client = new ProtocolClient(transport, scheduler);
    client.start();
    await flushPromises();
    await client.sendControl({
      protocol: 1,
      type: "control.user_message.submit",
      command_id: "first-command",
      monotonic_ms: 1,
      payload: { text: "First" },
    });
    await client.sendControl({
      protocol: 1,
      type: "control.user_message.submit",
      command_id: "second-command",
      monotonic_ms: 2,
      payload: { text: "Second" },
    });
    transport.observers[0]?.onEvent({
      protocol: 1,
      type: "transcript.final",
      monotonic_ms: 3,
      session_id: "session",
      turn_id: "second-turn",
      generation_id: "second-generation",
      payload: { role: "user", text: "Second", command_id: "second-command" },
    });
    expect(client.getSnapshot().pendingCommandIds).toEqual(["first-command"]);
    transport.observers[0]?.onEvent({
      protocol: 1,
      type: "model.cancelled",
      monotonic_ms: 4,
      session_id: "session",
      turn_id: "first-turn",
      generation_id: "first-generation",
      payload: {
        reason: "superseded_by_new_user_turn",
        command_id: "first-command",
      },
    });
    expect(client.getSnapshot().turnId).toBe("second-turn");
    expect(client.getSnapshot().pendingCommandIds).toEqual([]);
    scheduler.runDelay();
    expect(client.getSnapshot().protocolError).toBeUndefined();
    client.stop();
  });
});
