import type { UiState } from "../protocol/types";

export interface SubmittedDraft {
  commandId: string;
  sessionId?: string;
  raw: string;
  workspaceResultIds?: readonly string[];
}

export const composerNeedsReview = (
  session: string | undefined,
  draftSession: string | undefined,
  text: string,
): boolean => text.length > 0 && session !== draftSession;

export const isRepeatedPendingDraft = (
  state: UiState,
  submitted: SubmittedDraft | null,
  current: string,
): boolean =>
  submitted !== null &&
  state.sessionId === submitted.sessionId &&
  state.pendingUserMessageId === submitted.commandId &&
  current.trim() === submitted.raw.trim();

export function draftRecoveryNotice(
  state: UiState,
  submitted: SubmittedDraft | null,
  current: string,
): string | undefined {
  if (!submitted || committedDraftText(state, submitted, current) !== undefined) return;
  if (state.pendingUserMessageId === submitted.commandId)
    return "Request submitted; waiting for committed text. Acknowledgment alone is not commitment.";
  return "Submission outcome not confirmed. Inspect the intended conversation history and current status before deliberately sending again. Nothing is resent automatically.";
}

/** ACKs and transport reconnection are not proof of a committed user turn. */
export function committedDraftText(
  state: UiState,
  submitted: SubmittedDraft,
  current: string,
): string | undefined {
  if (
    state.sessionId !== submitted.sessionId ||
    !state.transcript.some(
      (entry) => entry.role === "user" && entry.commandId === submitted.commandId,
    )
  )
    return undefined;
  return current === submitted.raw ? "" : current;
}
