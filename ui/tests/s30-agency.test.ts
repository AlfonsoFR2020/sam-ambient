import { describe, expect, it } from "vitest";
import {
  parseWorkspaceProposal,
  projectAgencyEvent,
  workspaceInspectionSteps,
  workspaceSearchMatches,
} from "../src/agency/state";
import { commandForAction } from "../src/controls/model";
import { INITIAL_UI_STATE, type ProtocolEvent } from "../src/protocol/types";
import { reduceProtocolEvent, withConnection } from "../src/state/reducer";

const read = {
  capability: "files.read",
  arguments: {
    root: "workspace",
    path: "notes.txt",
    start_line: 2,
    max_lines: 40,
    max_bytes: 4096,
  },
};
const proposal = { authority_epoch: 3, steps: [read] };

describe("review-only workspace proposals", () => {
  it("keeps a selected match bound to its own observation and exact line", () => {
    const first = {
      path: "first.txt",
      line: 2,
      column: 1,
      excerpt: "first",
      observation: "a".repeat(64),
    };
    const second = {
      path: "second.txt",
      line: 57,
      column: 1,
      excerpt: "second",
      observation: "b".repeat(64),
    };
    const matches = workspaceSearchMatches({ root: "workspace", matches: [first, second] });
    const steps = workspaceInspectionSteps(matches?.slice(1) ?? []);
    expect(steps.map((step) => step.capability)).toEqual(["files.stat", "files.read"]);
    expect(steps[0].arguments).toMatchObject({
      path: "second.txt",
      observation: second.observation,
    });
    expect(steps[1].arguments).toMatchObject({
      path: "second.txt",
      start_line: 57,
      observation: second.observation,
    });
  });

  it("preserves the legacy single-reference command and uses ordered IDs for a batch", () => {
    const state = { ...INITIAL_UI_STATE, connection: "connected" as const, sessionId: "session" };
    const single = commandForAction(
      { type: "user_message.submit", text: "Review", workspaceResultIds: ["one"] },
      state,
    );
    const batch = commandForAction(
      { type: "user_message.submit", text: "Compare", workspaceResultIds: ["two", "one"] },
      state,
    );
    expect(single?.payload).toEqual({ text: "Review", workspace_result_id: "one" });
    expect(batch?.payload).toEqual({ text: "Compare", workspace_result_ids: ["two", "one"] });
  });
  it("accepts only the bounded shape and rejects untrusted additions", () => {
    expect(parseWorkspaceProposal(proposal, "generation")?.steps[0].arguments).toEqual(
      read.arguments,
    );
    for (const arguments_ of [
      { ...read.arguments, path: "../secret" },
      { ...read.arguments, max_bytes: 1_000_000 },
      { ...read.arguments, observation: "forged" },
    ]) {
      expect(
        parseWorkspaceProposal(
          { ...proposal, steps: [{ ...read, arguments: arguments_ }] },
          "generation",
        ),
      ).toBeUndefined();
    }
    expect(
      parseWorkspaceProposal({ ...proposal, steps: Array(4).fill(read) }, "generation"),
    ).toBeUndefined();
  });

  it("shows the committed generation proposal and drops it on disconnect", () => {
    const state = {
      ...INITIAL_UI_STATE,
      connection: "connected" as const,
      sessionId: "session",
      generationId: "generation",
      turnId: "turn",
      capabilityAuthorityEpoch: 3,
    };
    const event: ProtocolEvent = {
      protocol: 1,
      type: "model.completed",
      session_id: "session",
      turn_id: "turn",
      generation_id: "generation",
      monotonic_ms: 10,
      payload: { text: "Review in Console", workspace_proposal: proposal },
    };
    expect(reduceProtocolEvent(state, event).workspaceProposal?.id).toBe("generation");
    expect(
      reduceProtocolEvent(state, { ...event, generation_id: "retired" }).workspaceProposal,
    ).toBeUndefined();
    expect(
      reduceProtocolEvent({ ...state, capabilityAuthorityEpoch: 4 }, event).workspaceProposal,
    ).toBeUndefined();
    expect(
      withConnection(reduceProtocolEvent(state, event), "offline").workspaceProposal,
    ).toBeUndefined();
  });

  it("projects an attachment only for the matching completed read", () => {
    const event: ProtocolEvent = {
      protocol: 1,
      type: "capability.state",
      monotonic_ms: 1,
      payload: {
        request_id: "read",
        capability: "files.read",
        state: "completed",
        workspace_attachment: { path: "notes.txt", provider: "local", model: "model" },
      },
    };
    const actions = [{ id: "read", capability: "files.read", state: "queued" }];
    expect(projectAgencyEvent(actions, event)[0].attachment?.path).toBe("notes.txt");
    expect(
      projectAgencyEvent(actions, { ...event, payload: { ...event.payload, state: "failed" } })[0]
        .attachment,
    ).toBeUndefined();
    expect(
      projectAgencyEvent([{ ...actions[0], retired: true }], event)[0].attachment,
    ).toBeUndefined();
  });
});
