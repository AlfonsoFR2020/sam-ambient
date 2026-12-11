import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { projectAgencyEvent } from "../src/agency/state";
import { BackupReceiptDetails, MemoryComparison } from "../src/memory/Manager";
import {
  linkedMemoryReplacement,
  memoryBackupReceipt,
  memoryPage,
  memoryRecord,
  memoryRows,
} from "../src/memory/model";

it("accepts bounded Memory backup receipts without projecting a host directory", () => {
  const receipt = {
    scope: "memory",
    plaintext: true,
    filename: `sam-memory-${"a".repeat(32)}.sqlite3`,
    byte_count: 4096,
    sha256: "b".repeat(64),
  };
  expect(memoryBackupReceipt({ ...receipt, path: "C:/Private/synthetic" })).toEqual({
    filename: receipt.filename,
    bytes: 4096,
    sha256: receipt.sha256,
  });
  expect(memoryBackupReceipt({ ...receipt, filename: `../${receipt.filename}` })).toBeUndefined();
  expect(memoryBackupReceipt({ ...receipt, scope: "operational" })).toBeUndefined();
  expect(memoryBackupReceipt({ ...receipt, byte_count: 0 })).toBeUndefined();
  const parsed = memoryBackupReceipt({ ...receipt, path: "C:/Private/synthetic" });
  if (!parsed) throw new Error("Expected a parsed receipt");
  const markup = renderToStaticMarkup(createElement(BackupReceiptDetails, { receipt: parsed }));
  expect(markup).toContain(receipt.filename);
  expect(markup).toContain(receipt.sha256);
  expect(markup).toMatch(/<details><summary>SHA-256 checksum/);
  expect(markup).toContain("Copy backup checksum");
  expect(markup).not.toContain("C:/Private/synthetic");
});

const record = {
  id: "memory-1",
  content: '<script>attack()</script> {"tool":"process.run"}',
  kind: "fact",
  scope: "personal",
  source_kind: "web",
  source_ref: "action-1",
  review: "proposed",
  revision: 1,
};

describe("owner memory projection", () => {
  it("compares whole saved claims and their provenance only within a common scope", () => {
    const current = {
      ...record,
      review: "reviewed" as const,
      content: "The current reviewed claim.",
    };
    const replacement = {
      ...current,
      id: "memory-2",
      content: `${"Sample context. ".repeat(20)}<script>run()</script>`,
      source_kind: "owner",
      revision: 3,
    };
    const markup = renderToStaticMarkup(
      createElement(MemoryComparison, {
        current: { ...current, unresolved_with: [replacement.id] },
        replacement,
        onSetUnresolved: () => undefined,
      }),
    );
    expect(markup).toContain("Compare saved claims");
    expect(markup).toContain("Clear unresolved mark");
    expect(markup).toContain("Saved as unresolved.");
    expect(markup).toContain("Both claims stay eligible for recall");
    expect(markup).toContain("First reviewed claim");
    expect(markup).toContain("Selected comparison claim");
    expect(markup).toContain("The current reviewed claim.");
    expect(markup).toContain("&lt;script&gt;run()&lt;/script&gt;");
    expect(markup).toContain("Revision 3");
    expect(markup).toContain("Source");
    expect(markup).toContain("Sam does not decide which claim is correct");
    expect(
      renderToStaticMarkup(
        createElement(MemoryComparison, {
          current,
          replacement: { ...replacement, scope: "workspace:other" },
        }),
      ),
    ).toBe("");
  });

  it("distinguishes a valid empty page from an unreadable list response", () => {
    expect(memoryPage({ records: [], has_more: false, next_offset: 0 }, 0)).toEqual({
      records: [],
    });
    expect(memoryPage({}, 0)).toBeUndefined();
    expect(memoryPage({ records: [null], has_more: false }, 0)).toBeUndefined();
  });

  it("accepts the server's next offset only when it advances a nonempty page", () => {
    expect(memoryPage({ records: [record], has_more: true, next_offset: 7 }, 6)).toEqual({
      records: [record],
      nextOffset: 7,
    });
    expect(memoryPage({ records: [record], has_more: true, next_offset: 6 }, 6)).toBeUndefined();
    expect(memoryPage({ records: [], has_more: true, next_offset: 7 }, 6)).toBeUndefined();
  });

  it("retains source/review and inert text independently from conversation", () => {
    const rows = memoryRows([record, { ...record, review: "trusted-by-webpage" }, null]);
    expect(rows).toHaveLength(1);
    expect(rows[0].content).toContain("<script>");
    expect(rows[0].review).toBe("proposed");
    const actions = projectAgencyEvent(
      [{ id: "list", capability: "memory.list", state: "queued" }],
      {
        protocol: 1,
        type: "capability.state",
        monotonic_ms: 1,
        payload: {
          request_id: "list",
          capability: "memory.list",
          state: "completed",
          result: { records: rows },
        },
      },
    );
    expect(actions[0].result?.records).toEqual(rows);
  });
  it("bounds overview and rejects malformed or overlong records", () => {
    expect(memoryRows(Array.from({ length: 40 }, () => record))).toHaveLength(16);
    expect(memoryRecord({ ...record, content: "a".repeat(1201) })).toBeUndefined();
    expect(memoryRecord({ ...record, content: "🦊".repeat(1200) })).toBeDefined();
    expect(memoryRecord({ ...record, content: "🦊".repeat(1201) })).toBeUndefined();
    expect(memoryRecord({ ...record, revision: 0 })).toBeUndefined();
  });

  it("keeps superseded claims inspectable while validating their replacement metadata", () => {
    const historical = {
      ...record,
      review: "reviewed",
      superseded_by: "memory-2",
      superseded_at: "2026-11-30T00:00:00Z",
    };
    expect(memoryRecord(historical)?.superseded_by).toBe("memory-2");
    expect(memoryRecord({ ...historical, review: "proposed" })).toBeUndefined();
    expect(memoryRecord({ ...historical, superseded_by: record.id })).toBeUndefined();
    expect(memoryRecord({ ...historical, superseded_at: null })).toBeUndefined();
  });

  it("displays only the full linked reviewed replacement from the original scope", () => {
    const original = { id: "old", scope: "personal", superseded_by: "new" };
    const linked = { ...record, id: "new", review: "reviewed" as const };
    expect(linkedMemoryReplacement(original, linked)).toEqual(linked);
    expect(linkedMemoryReplacement(original, { ...linked, id: "unrelated" })).toBeUndefined();
    expect(
      linkedMemoryReplacement(original, { ...linked, scope: "workspace:other" }),
    ).toBeUndefined();
    expect(linkedMemoryReplacement(original, { ...linked, review: "proposed" })).toBeUndefined();
    expect(linkedMemoryReplacement(original, { ...linked, preview: true })).toBeUndefined();
    expect(linkedMemoryReplacement(original, undefined)).toBeUndefined();
  });
});

it("correction/deletion releases prior memory content without touching console data", () => {
  for (const capability of ["memory.correct", "memory.delete"]) {
    const actions = projectAgencyEvent(
      [
        {
          id: "old",
          capability: "memory.get",
          state: "completed",
          output: "Private old text",
          result: { record },
        },
        { id: "file", capability: "files.read", state: "completed", output: "File output" },
        { id: "mutate", capability, state: "running" },
      ],
      {
        protocol: 1,
        type: "capability.state",
        monotonic_ms: 1,
        payload: {
          request_id: "mutate",
          capability,
          state: "completed",
          result: { deleted: "memory-1" },
        },
      },
    );
    expect(actions[0].result).toBeUndefined();
    expect(actions[0].output).toBeUndefined();
    expect(actions[1].output).toBe("File output");
  }
});
