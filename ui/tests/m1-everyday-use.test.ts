import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import trace from "../../tests/fixtures/m1_protocol_journey.json";
import { StartupCard, shortcutIntent } from "../src/App";
import { AgencyConsole } from "../src/agency/Console";
import { MemoryManager } from "../src/memory/Manager";
import type { ControlCommand, ProtocolEvent } from "../src/protocol/types";
import { RuntimeStatus } from "../src/RuntimeStatus";
import { ProtocolClient } from "../src/state/client";
import { committedDraftText } from "../src/state/draft";
import { resetUiState } from "../src/state/reducer";
import { statusPresentation } from "../src/status";
import { VisualInputAdapter } from "../src/visual-engine/input";
import { FaultClock, FaultTransport } from "./fixtures/conversation-faults";

function required<T>(value: T | undefined): T {
  if (value === undefined) throw new Error("Expected admitted fixture identity");
  return value;
}

it("describes generic model inventory as advertised with unknown load state", () => {
  const html = renderToStaticMarkup(
    createElement(StartupCard, {
      chooseModel: true,
      state: {
        ...resetUiState(),
        connection: "connected",
        sessionId: "session",
        providerCatalog: [
          {
            id: "openai-compatible",
            running: true,
            models: ["fixture-chat"],
            installedModels: [],
            detail: "advertised",
          },
        ],
      },
    }),
  );
  expect(html).toContain("Advertised · load state unknown");
});

it("M1 replays the actual runtime journey through client, status and owner panels", async () => {
  const transport = new FaultTransport(),
    clock = new FaultClock();
  const sections = trace as unknown as readonly { name: string; events: ProtocolEvent[] }[];
  const client = new ProtocolClient(transport, clock);
  const visual = new VisualInputAdapter();
  let speechStarts = 0;
  const aliases = new Map<string, string>();
  const mapped = (value: unknown): unknown => {
    if (typeof value === "string") return aliases.get(value) ?? value;
    if (Array.isArray(value)) return value.map(mapped);
    if (value && typeof value === "object")
      return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, mapped(v)]));
    return value;
  };
  const replay = (name: string) => {
    const stage = sections.find((s) => s.name === name);
    expect(stage).toBeDefined();
    for (const raw of stage?.events ?? []) {
      const e = mapped(raw) as ProtocolEvent;
      transport.observers.at(-1)?.onEvent(e);
      // Project every admitted lifecycle transition, not only each settled stage.
      const live = visual.ingest(client.getSnapshot(), clock.now);
      if (e.type === "tts.started") {
        speechStarts++;
        expect(live.interaction.speaking).toBe(true);
        expect(live.interaction.floor).toBe("sam");
        expect(client.getSnapshot().playbackGenerationId).toBe(e.generation_id);
      }
      if (e.type === "tts.completed") {
        expect(client.getSnapshot().playbackGenerationId).toBeUndefined();
        // The following correlated voice.state_changed retires SPEAKING, not ACK.
      }
    }
    clock.advance(20); // Explicitly flush coalesced telemetry with the virtual scheduler.
    const projection = visual.ingest(client.getSnapshot(), clock.now);
    expect(Number.isFinite(projection.sequence)).toBe(true);
    expect(projection.streamKey).toBe(client.getSnapshot().sessionId);
    if (name === "unavailable") expect(projection.interaction.availability).toBe("degraded");
    if (["first-answer", "replacement-answer", "recovered-answer"].includes(name))
      expect(projection.interaction.speaking).toBe(false);
    if (name === "memory")
      expect(client.getSnapshot().protocolError).toContain(
        "authenticated owner connection required",
      );
    else expect(client.getSnapshot().protocolError).toBeUndefined();
  };
  const send = async (type: ControlCommand["type"], id: string, payload: Record<string, unknown>) =>
    client.sendControl({
      protocol: 1,
      type,
      command_id: id,
      session_id: "session",
      monotonic_ms: 1,
      payload,
    });
  const summary = () =>
    renderToStaticMarkup(createElement(RuntimeStatus, { state: client.getSnapshot() })).match(
      /<summary>(.*?)<\/summary>/,
    )?.[1];
  client.start();
  await Promise.resolve();
  await Promise.resolve();
  try {
    expect(statusPresentation(client.getSnapshot()).label).toBe("Preparing Sam");
    replay("startup");
    expect(
      renderToStaticMarkup(
        createElement(StartupCard, {
          state: client.getSnapshot(),
          embedded: true,
          dismissed: true,
        }),
      ),
    ).toContain("Local model setup and recovery");
    await send("control.model.select", "select", {
      provider: "lm-studio",
      model: "m1-chat",
      remember: false,
    });
    replay("loading");
    expect(summary()).toBe("Loading m1-chat");
    replay("selected");
    expect(summary()).toBe("lm-studio · m1-chat");
    const selected = client.getSnapshot();
    transport.emit("provider.discovery", 1000, {
      state: "ready",
      request_id: "stale-select",
      provider: "foreign",
      model: "wrong",
      catalog: [],
    });
    expect(client.getSnapshot()).toBe(selected);
    await send("control.user_message.submit", "first", { text: "First request" });
    replay("first-answer");
    expect(
      committedDraftText(
        client.getSnapshot(),
        {
          commandId: "first",
          sessionId: "session",
          raw: "First request",
        },
        "First request",
      ),
    ).toBe("");
    expect(client.getSnapshot().transcript.map((t) => t.text)).toEqual([
      "First request",
      "Committed answer.",
    ]);
    await send("control.providers.rescan", "scan-race", {});
    await send("control.user_message.submit", "slow", { text: "Slow request" });
    replay("scan-during-turn");
    expect(client.getSnapshot().model).toBe("m1-chat");
    expect(statusPresentation(client.getSnapshot()).label).toBe("Thinking");
    // Model failure and conversation activity are different surfaces.
    expect(summary()).toBe("Model check failed");
    await send("control.user_message.submit", "replacement", { text: "New request" });
    replay("replacement-answer");
    const committed = client.getSnapshot();
    const old = sections
      .find((s) => s.name === "scan-during-turn")
      ?.events.find((e) => e.type === "transcript.final");
    transport.emit(
      "model.completed",
      1100,
      { text: "STALE ANSWER" },
      { turn_id: old?.turn_id, generation_id: old?.generation_id },
    );
    expect(client.getSnapshot()).toBe(committed);
    aliases.set(
      "console",
      required(
        await client.executeCapability("files.read", { root: "workspace", path: "notes.txt" }),
      ),
    );
    replay("console");
    const html = renderToStaticMarkup(
      createElement(AgencyConsole, { client, connected: true, open: true }),
    );
    expect(html).toContain("Synthetic owner file");
    const sent = transport.sent.length;
    const history = client.getSnapshot().transcript;
    renderToStaticMarkup(createElement(MemoryManager, { client, connected: true, open: true }));
    expect(transport.sent).toHaveLength(sent); // Rendering/navigation is not mutation authority.
    expect(
      shortcutIntent(
        { key: "Escape", ctrlKey: false, metaKey: false, shiftKey: false, isComposing: true },
        true,
      ),
    ).toBeNull();
    aliases.set(
      "memory-create",
      required(
        await client.executeCapability("memory.create", {
          kind: "preference",
          scope: "personal",
          content: "Use concise replies",
        }),
      ),
    );
    const memoryResult = sections
      .find((s) => s.name === "memory")
      ?.events.find(
        (e) =>
          e.type === "capability.state" &&
          e.payload.capability === "memory.create" &&
          e.payload.state === "completed",
      )?.payload.result as { record: { id: string } };
    aliases.set(
      "memory-stale",
      required(
        await client.executeCapability("memory.correct", {
          id: memoryResult.record.id,
          revision: 99,
          content: "Wrong revision",
        }),
      ),
    );
    aliases.set("memory-list", required(await client.executeCapability("memory.list", {})));
    replay("memory");
    expect(
      client.getAgencySnapshot().find((a) => a.id === aliases.get("memory-stale"))?.state,
    ).toBe("failed");
    expect(
      client.getAgencySnapshot().find((a) => a.id === aliases.get("memory-list"))?.result?.records,
    ).toBeDefined();
    expect(client.getSnapshot().transcript).toEqual(history);
    expect(client.getSnapshot().sessionId).toBe("session");
    await send("control.providers.rescan", "failure", {});
    replay("unavailable");
    expect(client.getSnapshot().model).toBeUndefined();
    expect(statusPresentation(client.getSnapshot()).label).not.toBe("Ready");
    await send("control.providers.rescan", "recover", {});
    await send("control.user_message.submit", "after-recovery", { text: "Continue" });
    replay("recovered-answer");
    expect(client.getSnapshot().model).toBe("m1-chat");
    expect(client.getSnapshot().transcript).toHaveLength(history.length + 2);
    expect(client.getSnapshot().transcript.some((t) => t.text.includes("STALE"))).toBe(false);
    expect(client.getSnapshot().pendingCommandIds).toEqual([]);
    expect(speechStarts).toBe(3);
    const beforeReconnect = client.getSnapshot().transcript;
    const oldSocket = required(transport.observers.at(-1));
    oldSocket.onDisconnect();
    expect(statusPresentation(client.getSnapshot()).label).toBe("Reconnecting");
    clock.advance(600);
    await Promise.resolve();
    await Promise.resolve();
    replay("reattach");
    expect(client.getSnapshot().transcript.map((t) => [t.role, t.text])).toEqual(
      beforeReconnect.map((t) => [t.role, t.text]),
    );
    expect(summary()).toBe("lm-studio · m1-chat");
    const reattached = client.getSnapshot();
    expect(reattached.conversation?.incompleteTurns).toBe(1);
    oldSocket.onEvent({
      protocol: 1,
      type: "provider.discovery",
      session_id: "session",
      monotonic_ms: 2000,
      payload: { state: "failed", catalog: [] },
    });
    expect(client.getSnapshot()).toBe(reattached);
  } finally {
    client.stop();
  }
});
