import type { ProtocolEvent } from "../../src/protocol/types";

export function savedSession(session = "shared-prefix-one", revision = 0, ms = 1): ProtocolEvent {
  return {
    protocol: 1,
    type: "system.ready",
    session_id: session,
    monotonic_ms: ms,
    payload: {
      state: "IDLE",
      microphone_enabled: false,
      conversation: {
        runtime_id: "r5-core",
        session_id: session,
        revision,
        persistent: true,
        launch_policy: "resume",
        history: [],
        incomplete_turns: [],
        history_limited: false,
        draft: null,
        retained: [
          { session_id: session, message_count: 0, updated_at_ms: 1000 },
          { session_id: "shared-prefix-two", message_count: 2, updated_at_ms: 2000 },
        ],
      },
    },
  };
}
