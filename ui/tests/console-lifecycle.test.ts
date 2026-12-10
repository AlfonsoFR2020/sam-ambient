import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { AgencyConsole } from "../src/agency/Console";
import { actionStatus } from "../src/agency/state";
import { MemoryManager } from "../src/memory/Manager";
import { committedDraftText } from "../src/state/draft";
import expectedTrace from "./fixtures/console-lifecycle-trace.json";
import { faultClient } from "./fixtures/conversation-faults";

it("rejects a stale workspace plan before sending a follow-up", async () => {
  const { client, transport } = await faultClient();
  try {
    transport.emit("system.ready", 1, {
      state: "IDLE",
      capability_authority_epoch: 3,
      capability_authority_active: true,
    });
    const context = client.getAgencyReviewContext();
    expect(context).toBeDefined();
    await client.executeCapability("files.search", { root: "workspace", query: "needle" }, context);
    expect(client.getAgencySnapshot()[0].reviewContext).toBe(context);
    transport.emit("system.ready", 2, {
      state: "IDLE",
      capability_authority_epoch: 4,
      capability_authority_active: true,
    });
    expect(client.getAgencyReviewContext()).not.toBe(context);
    expect(
      await client.executeCapability(
        "files.read",
        { root: "workspace", path: "note.txt" },
        context,
      ),
    ).toBeUndefined();
    expect(transport.sent).toHaveLength(1);
  } finally {
    client.stop();
  }
});

it("stages and reviews the opt-in simulation with an exact one-time decision", async () => {
  const { client, transport } = await faultClient();
  const capability = "console.git_status_preview";
  const html = () =>
    renderToStaticMarkup(
      createElement(AgencyConsole, {
        client,
        runtime: client.getSnapshot(),
        connected: client.getSnapshot().connection === "connected",
        open: true,
      }),
    );
  try {
    expect(html()).not.toContain("Simulate Git status");
    expect(await client.executeCapability(capability, {})).toBeUndefined();
    expect(transport.sent).toHaveLength(0);
    transport.emit("system.ready", 1, { state: "IDLE", console_git_status_preview: true });
    expect(html()).toContain("Simulate Git status");

    const id = await client.executeCapability(capability, {});
    expect(id).toBeDefined();
    await client.reviewConsoleCapability(String(id), true);
    expect(transport.sent).toHaveLength(1);
    expect(html()).not.toContain("Approve simulation");
    const reviewId = "a".repeat(32);
    const approval = {
      id: reviewId,
      mode: "simulation",
      workspace: "workspace",
      cwd: "C:\\Workspace\\Approved Repo",
      argv: ["git", "status", "--porcelain=v1", "--untracked-files=no"],
    };
    transport.emit("capability.state", 2, {
      request_id: "different-action",
      capability,
      state: "awaiting_review",
      approval,
    });
    expect(html()).not.toContain("Approve simulation");
    transport.emit("capability.state", 3, {
      request_id: id,
      capability,
      state: "awaiting_review",
      approval,
    });
    expect(html()).toContain("Awaiting review");
    expect(html()).toContain(approval.cwd);
    expect(html()).toContain("Git execution is disabled");
    expect(html()).toContain("Reject simulation");
    expect(transport.sent).toHaveLength(1);
    await client.reviewConsoleCapability(String(id), true);
    await client.reviewConsoleCapability(String(id), false);
    expect(transport.sent).toHaveLength(2);
    expect(transport.sent[1]).toMatchObject({
      type: "control.capability.review",
      payload: { request_id: id, review_id: reviewId, approved: true },
    });
    transport.emit("capability.state", 4, {
      request_id: id,
      capability,
      state: "completed",
      result: { mode: "simulation", process_started: true, workspace_inspected: true },
    });
    expect(html()).not.toContain("Simulation complete");
    transport.emit("capability.state", 5, {
      request_id: id,
      capability,
      state: "completed",
      result: { mode: "simulation", process_started: false, workspace_inspected: false },
    });
    expect(html()).toContain("Simulation complete");
    expect(html()).not.toContain("Approve simulation");
  } finally {
    client.stop();
  }
});

it("does not let an unrelated capability terminal retire the request timer", async () => {
  const { client, transport, clock } = await faultClient();
  try {
    const id = await client.executeCapability("system.info", {});
    transport.emit("capability.state", 1, {
      request_id: id,
      capability: "files.read",
      state: "completed",
    });
    clock.advance(30_000);
    expect(client.getAgencySnapshot()[0].state).toBe("uncertain");
  } finally {
    client.stop();
  }
});

it("distinguishes an acknowledged Console request from its completion", async () => {
  const { client, transport } = await faultClient();
  try {
    const id = await client.executeCapability("system.info", {});
    transport.emit("control.ack", 1, { command_id: id });
    expect(client.getAgencySnapshot()[0]).toMatchObject({ state: "queued", acknowledged: true });
    expect(client.getAgencySnapshot()[0].result).toBeUndefined();
  } finally {
    client.stop();
  }
});

it("marks connection loss as uncertain rather than claiming cancellation", async () => {
  const { client, transport } = await faultClient();
  try {
    await client.executeCapability("system.info", {});
    transport.observers.at(-1)?.onDisconnect();
    expect(client.getAgencySnapshot()[0]).toMatchObject({ state: "uncertain", retired: true });
    expect(client.getAgencySnapshot()[0].output).toContain("not confirmed");
  } finally {
    client.stop();
  }
});

it("keeps admission timeout uncertain without automatic Console commands", async () => {
  const { client, transport, clock } = await faultClient();
  try {
    await client.executeCapability("system.info", {});
    clock.advance(30_000);
    expect(client.getAgencySnapshot()[0].state).toBe("uncertain");
    expect(transport.sent).toHaveLength(1);
  } finally {
    client.stop();
  }
});

it("connects overlapping actions, safe errors, explicit repetition and reconnect retirement", async () => {
  const { client, transport, clock } = await faultClient();
  const trace: { phase: string; states: string[]; sent: number }[] = [];
  const step = (phase: string) =>
    trace.push({
      phase,
      states: client.getAgencySnapshot().map(actionStatus),
      sent: transport.sent.length,
    });
  const result = (id: string | undefined, capability: string, state: string, extra = {}) =>
    transport.emit("capability.state", clock.now, { request_id: id, capability, state, ...extra });
  const html = () =>
    renderToStaticMarkup(
      createElement(AgencyConsole, {
        client,
        connected: client.getSnapshot().connection === "connected",
        open: true,
      }),
    );
  try {
    const draft = { commandId: "unsubmitted", sessionId: "session", raw: "Keep this draft" };
    const transcript = client.getSnapshot().transcript;
    const first = await client.executeCapability("system.info", {});
    expect(html()).toContain("Submitted — awaiting acknowledgment");
    step("submitted");
    const second = await client.executeCapability("files.read", {
      root: "workspace",
      path: "synthetic.txt",
    });
    transport.emit("control.ack", 1, { command_id: first });
    expect(html()).toContain("Accepted — awaiting result");
    expect(client.getAgencySnapshot()[0].result).toBeUndefined();
    step("accepted-overlapping");
    result(second, "files.read", "running");
    result(first, "system.info", "completed", { result: { text: "<script>doNotRun()</script>" } });
    expect(html()).toContain("&lt;script&gt;");
    expect(html()).not.toContain("<script>");
    result(second, "files.read", "failed", { error: "SECRET_TOKEN=synthetic-never-display" });
    expect(html()).toContain("could not complete");
    expect(html()).not.toContain("SECRET_TOKEN");
    step("completed-and-failed");
    const repeated = await client.executeCapability("files.read", {
      root: "workspace",
      path: "synthetic.txt",
    });
    expect(repeated).not.toBe(second);
    result(second, "files.read", "completed", { result: { text: "late failure replacement" } });
    expect(client.getAgencySnapshot().find((a) => a.id === repeated)?.state).toBe("queued");
    transport.emit("control.rejected", 2, {
      command_id: repeated,
      error: "SECRET_TOKEN=synthetic",
    });
    expect(html()).toContain("Rejected");
    expect(html()).not.toContain("SECRET_TOKEN");
    step("explicit-repeat-rejected");
    const unresolved = await client.executeCapability("system.info", {});
    transport.emit("control.ack", 3, { command_id: unresolved });
    const before = transport.sent.length;
    const old = transport.observers.at(-1);
    old?.onDisconnect();
    step("disconnected");
    clock.advance(600);
    await Promise.resolve();
    await Promise.resolve();
    transport.emit("system.ready", clock.now, {
      state: "IDLE",
      provider: "local",
      model: "exact-model",
    });
    old?.onEvent({
      protocol: 1,
      type: "capability.state",
      monotonic_ms: 900,
      payload: {
        request_id: unresolved,
        capability: "system.info",
        state: "completed",
        result: { text: "OLD SOCKET" },
      },
    });
    result(unresolved, "system.info", "completed", { result: { text: "RETIRED ID" } });
    expect(client.getAgencySnapshot().find((a) => a.id === unresolved)?.state).toBe("uncertain");
    expect(transport.sent).toHaveLength(before);
    renderToStaticMarkup(createElement(MemoryManager, { client, connected: true, open: true }));
    html();
    expect(transport.sent).toHaveLength(before);
    expect(client.getSnapshot().transcript).toEqual(transcript);
    expect(client.getSnapshot().sessionId).toBe("session");
    expect(committedDraftText(client.getSnapshot(), draft, draft.raw)).toBeUndefined();
    step("reattached-no-replay-navigation");
    expect(trace).toEqual(expectedTrace);
  } finally {
    client.stop();
  }
});

it("admits a same-socket late terminal after local timeout, without replay", async () => {
  const { client, transport, clock } = await faultClient();
  try {
    const id = await client.executeCapability("system.info", {});
    clock.advance(30_000);
    transport.emit("capability.state", 30_001, {
      request_id: id,
      capability: "system.info",
      state: "completed",
      result: { text: "confirmed late" },
    });
    expect(client.getAgencySnapshot()[0].state).toBe("completed");
    expect(transport.sent).toHaveLength(1);
  } finally {
    client.stop();
  }
});

it("a late same-socket rejection resolves uncertainty and notifies the UI", async () => {
  const { client, transport, clock } = await faultClient();
  try {
    const id = await client.executeCapability("system.info", {});
    clock.advance(30_000);
    let notifications = 0;
    const unsubscribe = client.subscribe(() => {
      notifications++;
    });
    transport.emit("control.rejected", 30_001, { command_id: id, error: "synthetic denial" });
    expect(client.getAgencySnapshot()[0].state).toBe("denied");
    expect(notifications).toBeGreaterThan(0);
    unsubscribe();
  } finally {
    client.stop();
  }
});

it("cancellation ACK is only a request; terminal evidence establishes cancellation", async () => {
  const { client, transport } = await faultClient();
  try {
    const id = await client.executeCapability("system.info", {});
    transport.emit("capability.state", 1, {
      request_id: id,
      capability: "system.info",
      state: "running",
    });
    await client.cancelCapability(id ?? "missing");
    transport.emit("control.ack", 2, { command_id: transport.sent.at(-1)?.command_id });
    expect(client.getAgencySnapshot()[0].state).toBe("running");
    transport.emit("capability.state", 3, {
      request_id: id,
      capability: "system.info",
      state: "cancelled",
    });
    expect(client.getAgencySnapshot()[0].state).toBe("cancelled");
  } finally {
    client.stop();
  }
});
