export interface MemoryRecord {
  id: string;
  kind: string;
  scope: string;
  content: string;
  source_kind: string;
  source_ref: string;
  review: "reviewed" | "proposed";
  revision: number;
  preview?: boolean;
  created_at?: string;
  updated_at?: string;
  update_ref?: string | null;
  superseded_by?: string | null;
  superseded_at?: string | null;
  unresolved_with?: string[];
}

export function memoryRecord(value: unknown): MemoryRecord | undefined {
  if (!value || typeof value !== "object" || Array.isArray(value)) return;
  const row = value as Record<string, unknown>;
  if (
    typeof row.id !== "string" ||
    !row.id ||
    row.id.length > 64 ||
    typeof row.content !== "string" ||
    Array.from(row.content).length > 1200 ||
    typeof row.scope !== "string" ||
    typeof row.source_kind !== "string" ||
    typeof row.source_ref !== "string" ||
    typeof row.kind !== "string" ||
    (row.review !== "reviewed" && row.review !== "proposed") ||
    !Number.isSafeInteger(row.revision) ||
    Number(row.revision) < 1 ||
    (row.preview !== undefined && typeof row.preview !== "boolean") ||
    (row.created_at !== undefined && typeof row.created_at !== "string") ||
    (row.updated_at !== undefined && typeof row.updated_at !== "string") ||
    (row.update_ref != null && typeof row.update_ref !== "string") ||
    (row.superseded_by != null &&
      (typeof row.superseded_by !== "string" ||
        !row.superseded_by ||
        row.superseded_by.length > 64 ||
        row.superseded_by === row.id ||
        row.review !== "reviewed" ||
        typeof row.superseded_at !== "string")) ||
    (row.superseded_by == null && row.superseded_at != null) ||
    (row.unresolved_with !== undefined &&
      (!Array.isArray(row.unresolved_with) ||
        row.unresolved_with.length > 8 ||
        row.review !== "reviewed" ||
        row.superseded_by != null ||
        row.unresolved_with.some(
          (id) => typeof id !== "string" || !id || id.length > 64 || id === row.id,
        ) ||
        new Set(row.unresolved_with).size !== row.unresolved_with.length))
  )
    return;
  return row as unknown as MemoryRecord;
}

export function memoryRows(value: unknown): MemoryRecord[] {
  if (!Array.isArray(value)) return [];
  return value.slice(0, 16).flatMap((row) => {
    const record = memoryRecord(row);
    return record ? [record] : [];
  });
}

export function linkedMemoryReplacement(
  original: Pick<MemoryRecord, "id" | "scope" | "superseded_by">,
  value: unknown,
): MemoryRecord | undefined {
  const record = memoryRecord(value);
  if (
    record &&
    record.id !== original.id &&
    record.id === original.superseded_by &&
    record.scope === original.scope &&
    record.review === "reviewed" &&
    !record.preview
  )
    return record;
}

export function memoryPage(
  result: Record<string, unknown> | undefined,
  offset: number,
): { records: MemoryRecord[]; nextOffset?: number } | undefined {
  if (!Array.isArray(result?.records) || typeof result.has_more !== "boolean") return;
  const records = memoryRows(result.records);
  if (records.length !== result.records.length) return;
  if (!result.has_more) return { records };
  const nextOffset = result.next_offset;
  if (
    !records.length ||
    typeof nextOffset !== "number" ||
    !Number.isSafeInteger(nextOffset) ||
    nextOffset <= offset ||
    nextOffset > 100_000
  )
    return;
  return { records, nextOffset };
}

export function memoryBackupReceipt(value: unknown) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return;
  const result = value as Record<string, unknown>;
  if (
    result.scope !== "memory" ||
    result.plaintext !== true ||
    typeof result.filename !== "string" ||
    !/^sam-memory-[a-f0-9]{32}\.sqlite3$/.test(result.filename) ||
    typeof result.byte_count !== "number" ||
    !Number.isSafeInteger(result.byte_count) ||
    result.byte_count < 1 ||
    result.byte_count > 64 * 1024 * 1024 ||
    typeof result.sha256 !== "string" ||
    !/^[a-f0-9]{64}$/.test(result.sha256)
  )
    return;
  return { filename: result.filename, bytes: result.byte_count, sha256: result.sha256 };
}
