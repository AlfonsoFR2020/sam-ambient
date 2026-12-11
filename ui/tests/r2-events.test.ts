import { expect, it } from "vitest";
import { faultClient } from "./fixtures/conversation-faults";

it.each(["control.rejected", "control.acknowledged"])(
  "%s cannot apply rejected or foreign preference fields",
  async (type) => {
    const { client, transport } = await faultClient();
    try {
      transport.emit("system.ready", 1, {
        state: "IDLE",
        microphone_enabled: false,
        tts_output_enabled: false,
        audio_settings: { input_gain: 1, output_gain: 1 },
      });
      await client.sendControl({
        protocol: 1,
        type: "control.audio_settings.set",
        command_id: "gain",
        monotonic_ms: 2,
        session_id: "session",
        payload: { input_gain: 1.2, output_gain: 1 },
      });
      transport.emit(type, 3, {
        command_id: type === "control.rejected" ? "gain" : "foreign",
        microphone_enabled: true,
        tts_output_enabled: true,
        audio_settings: { input_gain: 2, output_gain: 2 },
        error: "synthetic rejection",
      });
      expect(client.getSnapshot().microphoneEnabled).toBe(false);
      expect(client.getSnapshot().ttsOutputEnabled).toBe(false);
      expect(client.getSnapshot().audioSettings?.inputGain).toBe(1);
    } finally {
      client.stop();
    }
  },
);
