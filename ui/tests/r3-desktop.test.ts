import { expect, it } from "vitest";
import trace from "../../tests/fixtures/m1_protocol_journey.json";
import type { ProtocolEvent } from "../src/protocol/types";
import { conversationBlockReason } from "../src/state/conversations";
import { reduceProtocolEvent, resetUiState, withConnection } from "../src/state/reducer";

it("permits deliberate text-only session actions without claiming capture readiness", () => {
  const event = trace[0].events[0] as unknown as ProtocolEvent;
  const state = reduceProtocolEvent(withConnection(resetUiState(), "connected"), event);
  expect(state.voiceInput?.state).toBe("unavailable");
  const voice = state.voiceInput;
  if (!voice) throw new Error("Expected the actual text-only input snapshot");
  expect(conversationBlockReason(state)).toBeUndefined();
  expect(conversationBlockReason({ ...state, generationId: "busy" })).toContain("Finish");
  expect(
    conversationBlockReason({ ...state, voiceInput: { ...voice, state: "capturing" } }),
  ).toContain("capture cleanup");
});
