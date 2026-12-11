import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { ConversationControls } from "../src/ConversationControls";
import {
  audioControlUnavailable,
  configuredVisualBudget,
  isGainCommitKey,
} from "../src/controls/model";
import { DEFAULT_VISUAL_ENGINE_SETTINGS } from "../src/visual-engine/types";
import { faultClient, typedCommand } from "./fixtures/conversation-faults";

const settings = [
  ["microphone", "microphone_enabled", true, "microphoneEnabled"],
  ["tts_output", "tts_output_enabled", false, "ttsOutputEnabled"],
  ["recognition_language", "recognition_language", "es", "recognitionLanguage"],
  ["interruption_policy", "interruption_policy", "explicit_only", "interruptionPolicy"],
  ["audio_settings", "audio_settings", { input_gain: 1.2, output_gain: 0.8 }, "audioSettings"],
  [
    "lifecycle_settings",
    "lifecycle_settings",
    { model_on_exit: "keep", provider_on_exit: "keep" },
    "lifecycleSettings",
  ],
] as const;

it.each(settings)(
  "R4-G %s admits matching ACK only, rejects stale session and duplicate values",
  async (name, field, value, key) => {
    const { client, transport } = await faultClient();
    try {
      transport.emit("system.ready", 1, {
        state: "IDLE",
        microphone_enabled: false,
        tts_output_enabled: true,
        recognition_language: "auto",
        interruption_policy: "standard",
      });
      await client.sendControl({
        ...typedCommand("current"),
        type: `control.${name}.set`,
        payload: {},
      });
      const before = client.getSnapshot()[key];
      transport.emit(
        "control.acknowledged",
        2,
        { command_id: "current", [field]: value },
        { session_id: "old-session" },
      );
      expect(client.getSnapshot()[key]).toEqual(before);
      expect(client.getSnapshot().pendingCommandIds).toContain("current");
      transport.emit("control.acknowledged", 3, { command_id: "current", [field]: value });
      const accepted = client.getSnapshot()[key];
      expect(accepted).toEqual(
        key === "audioSettings"
          ? { inputGain: 1.2, outputGain: 0.8 }
          : key === "lifecycleSettings"
            ? { modelOnExit: "keep", providerOnExit: "keep" }
            : value,
      );
      transport.emit("control.acknowledged", 4, { command_id: "current", [field]: null });
      expect(client.getSnapshot()[key]).toEqual(accepted);
      expect(client.getSnapshot().pendingCommandIds).toEqual([]);
    } finally {
      client.stop();
    }
  },
);

it("R4-I only range-editing keys can commit gain; Tab/Escape/modifiers cannot", () => {
  expect(
    ["ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown"].every(isGainCommitKey),
  ).toBe(true);
  expect(["Tab", "Escape", "Shift", "Control", "a", "Enter"].some(isGainCommitKey)).toBe(false);
});

it.each(["low", "medium", "high"] as const)(
  "R4-E %s budget explanation uses real configuration and preserves profile caps",
  (quality) => {
    const summary = configuredVisualBudget({
      ...DEFAULT_VISUAL_ENGINE_SETTINGS,
      quality,
      deviceProfile: "high_end",
    });
    expect(summary).toContain(`at most ${{ low: 12, medium: 24, high: 88 }[quality]} particles`);
    expect(
      configuredVisualBudget({
        ...DEFAULT_VISUAL_ENGINE_SETTINGS,
        quality,
        deviceProfile: "low_power",
      }),
    ).toContain("starting budget: low");
  },
);

it("R4-K connected settings/Console/reconnect journey retains text session and never auto repeats", async () => {
  const { client, transport, clock } = await faultClient();
  try {
    transport.emit("system.ready", 1, {
      state: "IDLE",
      model: "exact-model",
      microphone_enabled: false,
      audio_settings: { input_gain: 1, output_gain: 1 },
    });
    expect(audioControlUnavailable(client.getSnapshot())).toBeUndefined();
    const id = await client.executeCapability("files.read", { path: "synthetic.txt" });
    clock.advance(30_000);
    expect(client.getAgencySnapshot()[0].state).toBe("uncertain");
    transport.emit("capability.state", 2, {
      request_id: id,
      state: "completed",
      capability: "files.read",
      result: { text: "<script>inert</script>" },
    });
    expect(client.getAgencySnapshot()[0].state).toBe("completed");
    const beforeNavigation = transport.sent.length;
    const html = renderToStaticMarkup(
      createElement(ConversationControls, {
        state: client.getSnapshot(),
        act: () => {
          throw Error("navigation is inert");
        },
      }),
    );
    expect(html).toContain("Current conversation");
    expect(transport.sent).toHaveLength(beforeNavigation);
    const old = transport.observers.at(-1);
    old?.onDisconnect();
    expect(audioControlUnavailable(client.getSnapshot())).toContain("Reconnect");
    clock.advance(600);
    await Promise.resolve();
    await Promise.resolve();
    transport.emit("system.ready", 10, {
      state: "IDLE",
      model: "exact-model",
      microphone_enabled: false,
      audio_settings: { input_gain: 1, output_gain: 1 },
    });
    old?.onEvent({
      protocol: 1,
      type: "control.acknowledged",
      monotonic_ms: 11,
      payload: { microphone_enabled: true },
    });
    expect(client.getSnapshot().model).toBe("exact-model");
    expect(client.getSnapshot().microphoneEnabled).toBe(false);
    expect(transport.sent).toHaveLength(beforeNavigation);
  } finally {
    client.stop();
  }
});
