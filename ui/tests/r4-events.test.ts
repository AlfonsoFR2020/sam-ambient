import { expect, it } from "vitest";
import { faultClient, typedCommand } from "./fixtures/conversation-faults";

it.each([undefined, "foreign"])(
  "R4 ignores identity-free/foreign settings ACK (%s)",
  async (id) => {
    const { client, transport } = await faultClient();
    try {
      transport.emit("system.ready", 1, { state: "IDLE", microphone_enabled: false });
      await client.sendControl({
        ...typedCommand("gain"),
        type: "control.audio_settings.set",
        payload: { input_gain: 1, output_gain: 1 },
      });
      transport.emit("control.acknowledged", 2, {
        command_id: id,
        microphone_enabled: true,
        audio_settings: { input_gain: 2, output_gain: 2 },
      });
      expect(client.getSnapshot().microphoneEnabled).toBe(false);
      expect(client.getSnapshot().pendingCommandIds).toContain("gain");
    } finally {
      client.stop();
    }
  },
);

it.each(["application_stopping", "application_restarting"])(
  "R4 foreign ACK cannot establish %s",
  async (flag) => {
    const { client, transport } = await faultClient();
    try {
      await client.sendControl({
        ...typedCommand("own"),
        type: "control.microphone.set",
        payload: { enabled: false },
      });
      const before = client.getSnapshot();
      transport.emit("control.acknowledged", 3, { command_id: "old", [flag]: true });
      expect(client.getSnapshot().applicationStopped).toBe(false);
      expect(client.getSnapshot().startupLifecycle).toBe(before.startupLifecycle);
      expect(client.getSnapshot().connection).toBe("connected");
    } finally {
      client.stop();
    }
  },
);

it("R4 model ACK is not readiness and unrelated discovery cannot replace the route", async () => {
  const { client, transport } = await faultClient();
  try {
    await client.sendControl({
      ...typedCommand("select"),
      type: "control.model.select",
      payload: { provider: "local", model: "new", remember: false },
    });
    transport.emit("control.acknowledged", 2, {
      command_id: "select",
      command_type: "control.model.select",
      model: "new",
    });
    expect(client.getSnapshot().model).toBe("exact-model");
    transport.emit("provider.discovery", 3, {
      state: "ready",
      request_id: "old",
      provider: "local",
      model: "wrong",
    });
    expect(client.getSnapshot().model).toBe("exact-model");
    transport.emit("provider.discovery", 4, {
      state: "ready",
      request_id: "select",
      provider: "local",
      model: "new",
    });
    expect(client.getSnapshot().model).toBe("new");
  } finally {
    client.stop();
  }
});
