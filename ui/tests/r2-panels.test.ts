import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { WorkspacePanelHeader } from "../src/components/WorkspaceTool";
import { MemoryManager, memoryRequestStatus } from "../src/memory/Manager";
import { faultClient } from "./fixtures/conversation-faults";

it("redacts cached Memory and retires unfinished Console on authority loss", async () => {
  const { client, transport } = await faultClient();
  try {
    const id = await client.executeCapability("memory.list", {});
    transport.emit("capability.state", 1, {
      request_id: id,
      capability: "memory.list",
      state: "completed",
      result: { records: [{ content: "PRIVATE SYNTHETIC" }] },
    });
    await client.executeCapability("system.info", {});
    transport.emit("capability.authority_changed", 2, { epoch: 1, active: false });
    expect(client.getAgencySnapshot()[0].result).toBeUndefined();
    expect(client.getAgencySnapshot()[1].state).toBe("uncertain");
    expect(client.getSnapshot().pendingCommandIds).toEqual([]);
  } finally {
    client.stop();
  }
});

it("describes Memory submission, ACK and running without inventing completion", () => {
  expect(memoryRequestStatus([], "admitting")).toContain("submitting");
  expect(
    memoryRequestStatus(
      [{ id: "x", capability: "memory.list", state: "queued", acknowledged: true }],
      "x",
    ),
  ).toContain("awaiting result");
  expect(
    memoryRequestStatus([{ id: "x", capability: "memory.list", state: "running" }], "x"),
  ).toContain("Running");
});

it.each(["Sam Console", "Sam Memory"])("names the Close action for %s", (title) => {
  const html = renderToStaticMarkup(
    createElement(WorkspacePanelHeader, { title, description: "synthetic", onClose: () => {} }),
  );
  expect(html).toContain(`aria-label="Close ${title}"`);
});

it("does not label timed-out Memory admission as a confirmed failed mutation", async () => {
  const { client, transport, clock } = await faultClient();
  try {
    await client.executeCapability("memory.create", {
      content: "Synthetic preference",
      kind: "preference",
      scope: "personal",
    });
    clock.advance(30_000);
    expect(client.getAgencySnapshot()[0].state).toBe("uncertain");
    expect(client.getAgencySnapshot()[0].output).toContain("Refresh");
    expect(transport.sent).toHaveLength(2);
    expect(transport.sent[1].type).toBe("control.capability.cancel");
  } finally {
    client.stop();
  }
});

it("does not claim Memory is empty before its first completed read", async () => {
  const { client } = await faultClient();
  try {
    const html = renderToStaticMarkup(
      createElement(MemoryManager, { client, connected: true, open: true }),
    );
    expect(html).not.toContain("No memories on this page.");
    expect(html).toContain("Refresh to load memory");
  } finally {
    client.stop();
  }
});
