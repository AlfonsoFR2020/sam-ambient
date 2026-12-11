import { expect, test } from "@playwright/test";

test("Conversation shows confirmed speech health and current voice independently of model state", async ({
  page,
}) => {
  await page.goto("/?transport=browser");
  const emit = async (
    type: string,
    ms: number,
    payload: Record<string, unknown>,
    generation?: string,
  ) => {
    await page.evaluate(
      ({ type, ms, payload, generation }) =>
        window.dispatchEvent(
          new CustomEvent("sam-protocol-event", {
            detail: {
              protocol: 1,
              type,
              monotonic_ms: ms,
              session_id: "speech-test",
              turn_id: generation ? "turn" : undefined,
              generation_id: generation,
              payload,
            },
          }),
        ),
      { type, ms, payload, generation },
    );
  };
  await emit("system.ready", 1, {
    state: "IDLE",
    provider: "local",
    model: "chat",
    stt_status: "ready; recognition language: es",
    tts_backend: "windows-system-speech",
  });
  await page.getByRole("button", { name: "Controls", exact: true }).click();
  const status = page
    .getByRole("region", { name: "Sam controls" })
    .locator(".controls__speech-status");
  await expect(status).toContainText("recognition language: es");
  await expect(status).toContainText("Not selected yet");
  await emit("voice.state_changed", 2, { to: "THINKING" }, "delivery");
  await emit("voice.state_changed", 3, { to: "SPEAKING" }, "delivery");
  await emit(
    "component.health",
    4,
    {
      component: "synthesis",
      state: "healthy",
      reason: "ready",
      tts_selection: { voice: { voice_id: "Helena", locale: "es-ES" }, reason: "female persona" },
    },
    "delivery",
  );
  await expect(status).toContainText("Helena");
  await emit("component.health", 5, {
    component: "stt",
    state: "degraded",
    reason: "Recognizer failed",
  });
  await expect(status).toContainText("Recognizer failed");
  await emit("voice.state_changed", 6, { to: "IDLE" }, "delivery");
  await page.getByPlaceholder("Ask Sam…").fill("Text recovery remains usable");
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeEnabled();
});

test("owner settings keep unavailable profiles and local speech preferences distinct", async ({
  page,
}) => {
  await page.goto("/?transport=browser");
  await page.evaluate(() => {
    const session = "owner-fixture";
    let ms = 10;
    const emit = (type: string, payload: Record<string, unknown>) => {
      window.dispatchEvent(
        new CustomEvent("sam-protocol-event", {
          detail: { protocol: 1, type, monotonic_ms: ++ms, session_id: session, payload },
        }),
      );
    };
    const profile = {
      id: "a".repeat(32),
      name: "Saved Gemma",
      provider: "lm-studio",
      model: "gemma",
    };
    const values = {
      reply_language: "es-ES",
      response_style: "standard",
      persona: "",
      speech_voice: "default",
    };
    window.addEventListener("sam-control-command", (event) => {
      const { type, command_id, payload } = (event as CustomEvent).detail;
      const response: Record<string, unknown> = {
        command_id,
        command_type: type,
        status: "applied",
      };
      if (type === "control.connection_profiles") {
        response.connection_profiles = {
          profiles: [profile],
          persistent: true,
          can_save: true,
          can_activate: true,
          active_id: null,
          attempt:
            payload.operation === "activate" && payload.id === profile.id
              ? {
                  id: profile.id,
                  request_id: command_id,
                  status: "unavailable",
                  message: "Saved endpoint unavailable",
                }
              : null,
        };
      } else if (type.startsWith("control.conversation.preferences.")) {
        if (type.endsWith(".set") && payload.expected_revision === 0) {
          Object.assign(values, payload.changes);
        }
        response.conversation_preferences = {
          effective: values,
          revision: type.endsWith(".set") ? 1 : 0,
          persistent: true,
          sources: {
            reply_language: "saved",
            response_style: "default",
            persona: "default",
            speech_voice: values.speech_voice === "default" ? "default" : "saved",
          },
          speech_voices: { status: "available", voices: [{ id: "Helena", locale: "es-ES" }] },
        };
      } else return;
      emit("control.acknowledged", response);
    });
    emit("system.ready", {
      state: "IDLE",
      provider: "ollama",
      model: "current",
      recognition_language: "en",
    });
  });
  await page.getByRole("button", { name: "Controls", exact: true }).click();
  const controls = page.getByRole("region", { name: "Sam controls" });
  await controls.getByRole("button", { name: "System", exact: true }).click();
  await controls.getByText("Connection profiles", { exact: true }).click();
  await expect(controls.getByLabel("Saved profiles").locator("option")).toHaveCount(2);
  await controls.getByLabel("Saved profiles").selectOption("a".repeat(32));
  await controls.getByRole("button", { name: "Activate profile" }).click();
  await expect(controls.getByText("Saved endpoint unavailable")).toBeVisible();
  await expect(controls.getByText("No saved profile is active.")).toBeVisible();

  await controls.getByRole("button", { name: "Conversation", exact: true }).click();
  await controls.getByText("Reply language, speech voice and persona", { exact: true }).click();
  await controls.getByRole("button", { name: "Load preferences" }).click();
  await expect(controls.getByLabel("Reply language", { exact: true })).toHaveValue("es-ES");
  await controls.getByLabel("Preferred speech voice").selectOption("Helena");
  await controls.getByRole("button", { name: "Save preferences" }).click();
  await expect(controls.getByText("Saved for the next response.")).toBeVisible();
  await expect(controls.getByLabel("Recognition language")).toHaveValue("en");
  await expect(controls.getByLabel("Preferred speech voice")).toHaveValue("Helena");
});
