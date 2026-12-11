import type { ProtocolEvent, TranscriptEntry, UiState } from "../protocol/types";

const object = (v: unknown): Record<string, unknown> | undefined =>
  v !== null && typeof v === "object" && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : undefined;
const id = (v: unknown): v is string =>
  typeof v === "string" && v.length > 0 && v.length <= 128 && v.trim() === v;

export function memorySupplied(value: unknown): TranscriptEntry["memorySupplied"] {
  const supplied = object(value);
  if (!supplied) return;
  const { supplied: count, current_ids: ids } = supplied;
  if (
    typeof count !== "number" ||
    !Number.isInteger(count) ||
    count < 1 ||
    count > 6 ||
    !Array.isArray(ids) ||
    ids.length > count ||
    !ids.every(
      (value) =>
        typeof value === "string" && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value),
    ) ||
    new Set(ids).size !== ids.length
  )
    return;
  return { count, currentIds: ids };
}
export function reduceHistoryReply(state: UiState, event: ProtocolEvent): UiState {
  const read = state.historyRead;
  if (
    !read ||
    read.status !== "pending" ||
    state.connection !== "connected" ||
    event.session_id !== state.sessionId ||
    event.payload.command_id !== read.requestId ||
    event.payload.command_type !== "control.conversation.history.read" ||
    read.revision !== state.conversation?.revision ||
    read.runtimeId !== state.conversation.runtimeId
  )
    return state;
  const fail = () => ({
    ...state,
    pendingCommandIds: state.pendingCommandIds.filter((v) => v !== read.requestId),
    historyRead: { ...read, status: "failed" as const },
  });
  if (event.type === "control.rejected") return fail();
  const page = object(event.payload.history_page);
  if (
    !page ||
    page.request_id !== read.requestId ||
    page.target_session_id !== read.targetSessionId ||
    page.runtime_id !== read.runtimeId ||
    page.revision !== read.revision
  )
    return state;
  if (
    !Array.isArray(page.messages) ||
    page.messages.length > 25 ||
    typeof page.has_more !== "boolean" ||
    (page.has_more
      ? typeof page.next_cursor !== "string" ||
        !page.next_cursor.length ||
        page.next_cursor.length > 512 ||
        !page.messages.length
      : page.next_cursor !== null)
  )
    return fail();
  const entries: TranscriptEntry[] = [];
  const turns = new Set<string>();
  let last = 0,
    budget = 48000;
  for (const raw of page.messages) {
    const r = object(raw);
    if (
      !r ||
      !Number.isSafeInteger(r.sequence) ||
      typeof r.sequence !== "number" ||
      r.sequence <= last ||
      !id(r.turn_id) ||
      (r.role !== "user" && r.role !== "assistant") ||
      typeof r.text !== "string" ||
      typeof r.truncated !== "boolean" ||
      typeof r.committed_at_ms !== "number" ||
      !Number.isSafeInteger(r.committed_at_ms) ||
      r.committed_at_ms < 0
    )
      return fail();
    let points = 0;
    for (const _point of r.text) points++;
    budget -= points;
    const key = `${r.turn_id}:${r.role}`;
    if (points > 16384 || budget < 0 || turns.has(key)) return fail();
    turns.add(key);
    last = r.sequence;
    entries.push({
      id: `saved:${read.targetSessionId}:${r.sequence}`,
      turnId: r.turn_id,
      role: r.role,
      text: r.text,
      monotonicMs: event.monotonic_ms,
      interrupted: false,
      recovered: true,
      truncated: r.truncated,
      ...(r.workspace_context_excluded === true ? { workspaceContextExcluded: true } : {}),
      ...(r.role === "assistant" && r.memory_supplied
        ? { memorySupplied: memorySupplied(r.memory_supplied) }
        : {}),
    });
  }
  return {
    ...state,
    pendingCommandIds: state.pendingCommandIds.filter((v) => v !== read.requestId),
    historyRead: {
      ...read,
      status: "loaded",
      page: { entries, nextCursor: page.next_cursor as string | null, hasMore: page.has_more },
    },
  };
}
