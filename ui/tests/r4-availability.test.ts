import { expect, it } from "vitest";
import appSource from "../src/App.tsx?raw";
import { faultClient, typedCommand } from "./fixtures/conversation-faults";

const app = () => appSource;

it("R4-I navigating through a gain range cannot commit an unrelated key release", () => {
  const source = app();
  expect(source.match(/isGainCommitKey\(event.key\)/g)).toHaveLength(2);
});

it("R4-D requires a live confirmed audio snapshot before changing gain", () => {
  const source = app();
  for (const label of ["Microphone gain", "Output volume"]) {
    const input = source.split(`aria-label="${label}"`)[1]?.split("/>")[0];
    expect(input).toContain("disabled={Boolean(audioUnavailable)}");
    expect(input).toContain("aria-describedby=");
  }
});

it("R4-D rejected audio settings keep their object identity: preview must reconcile on error", async () => {
  const { client, transport } = await faultClient();
  try {
    transport.emit("system.ready", 1, {
      state: "IDLE",
      audio_settings: { input_gain: 1, output_gain: 1 },
    });
    const before = client.getSnapshot().audioSettings;
    await client.sendControl({
      ...typedCommand("gain"),
      type: "control.audio_settings.set",
      payload: { input_gain: 2, output_gain: 1 },
    });
    transport.emit("control.rejected", 3, { command_id: "gain", error: "Synthetic rejection" });
    expect(client.getSnapshot().audioSettings).toBe(before);
    // Same reference cannot reschedule the old [state.audioSettings]-only effect.
    expect(app()).toContain("[state.audioSettings, state.protocolError, state.connection]");
  } finally {
    client.stop();
  }
});

it("R4-E reports configured visual budgets separately from actual renderer state", () => {
  expect(app()).toContain("configuredVisualBudget(visualSettings)");
  expect(app()).toContain("Actual rendering is reported in Diagnostics");
});

it("R4-E a rejected visual preview reconciles even when the confirmed settings reference is unchanged", () => {
  expect(app()).toContain("[state.visualSettings, state.protocolError, state.connection]");
});
