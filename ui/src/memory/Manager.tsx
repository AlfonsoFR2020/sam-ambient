import { useCallback, useEffect, useId, useRef, useState, useSyncExternalStore } from "react";
import { type AgencyAction, actionStatus, TERMINAL_ACTION_STATES } from "../agency/state";
import { CopyText } from "../components/CopyText";
import {
  WorkspacePanelHeader,
  WorkspacePlacement,
  WorkspaceToolButton,
} from "../components/WorkspaceTool";
import type { ProtocolClient } from "../state/client";
import {
  linkedMemoryReplacement,
  type MemoryRecord,
  memoryBackupReceipt,
  memoryPage,
  memoryRecord,
} from "./model";

export function memoryRequestStatus(
  actions: readonly AgencyAction[],
  request?: string,
): string | undefined {
  if (!request) return undefined;
  const action = actions.find((item) => item.id === request);
  return action ? actionStatus(action) : "Request submitting; waiting for confirmation.";
}

type Scope = "all" | "personal" | "workspace";
type Review = MemoryRecord["review"];
type Operation =
  | { name: "list"; selection: PageSelection; saved?: string }
  | {
      name: "get";
      recordId: string;
      replacementFor?: Pick<MemoryRecord, "id" | "scope"> & { reviewContext: string };
      comparisonFor?: Pick<MemoryRecord, "id" | "scope"> & { reviewContext: string };
    }
  | { name: "create" }
  | { name: "refresh_semantic"; reviewContext: string }
  | { name: "backup"; reviewContext: string }
  | { name: "verify_backup"; filename: string; reviewContext: string }
  | { name: "approve"; recordId: string }
  | { name: "correct" | "delete"; recordId: string; review: Review }
  | { name: "supersede"; recordId: string; replacementId: string }
  | {
      name: "dispute";
      recordId: string;
      peerId: string;
      unresolved: boolean;
      reviewContext: string;
    };

interface PageSelection {
  query: string;
  scope: Scope;
  review: Review;
  offset: number;
  previous: readonly number[];
}

interface PageView {
  selection: PageSelection;
  records?: MemoryRecord[];
  nextOffset?: number;
  recall?: string;
  semanticRefresh?: { route: SemanticRoute; reviewContext: string };
  backup?: {
    state: "ready" | "disabled" | "unavailable";
    reviewContext: string;
    latest?: ReturnType<typeof memoryBackupReceipt>;
  };
}

interface SemanticRoute {
  provider: string;
  model: string;
  version: string;
  dimensions: number;
}

function parseSemanticRoute(value: unknown): SemanticRoute | undefined {
  if (!value || typeof value !== "object") return;
  const { provider, model, version, dimensions } = value as Partial<SemanticRoute>;
  if (
    !provider ||
    !model ||
    !version ||
    ![provider, model, version].every((part) => typeof part === "string" && part.length <= 128) ||
    typeof dimensions !== "number" ||
    !Number.isInteger(dimensions) ||
    dimensions < 1 ||
    dimensions > 1024
  )
    return;
  return { provider, model, version, dimensions };
}

const recallStatuses = {
  lexical: "Keyword recall. Semantic recall is off.",
  current:
    "Local semantic snapshot matched at last refresh. Queries can still fall back to keyword recall.",
  empty: "The local semantic snapshot is empty. Recall uses keywords.",
  unbuilt: "No local semantic snapshot has been built in this session. Recall uses keywords.",
  unavailable:
    "The configured embedding adapter is unavailable for local use. Recall uses keywords.",
  fallback:
    "The local semantic snapshot was stale or unavailable at last refresh. Recall falls back to keywords.",
} as const;

const FIRST_PAGE: PageSelection = {
  query: "",
  scope: "all",
  review: "reviewed",
  offset: 0,
  previous: [],
};
const MAX_CONTENT = 1200;
const PROGRESS = {
  list: "Loading memory",
  get: "Opening entry",
  refresh_semantic: "Refreshing the local semantic index",
  backup: "Backing up Memory",
  verify_backup: "Verifying Memory backup",
  create: "Saving memory",
  correct: "Saving correction",
  approve: "Approving proposal",
  delete: "Deleting memory",
  supersede: "Recording replacement",
  dispute: "Saving claim relationship",
};
const SAVED = {
  create: "Memory saved.",
  correct: "Correction saved.",
  approve: "Proposal approved and saved.",
  delete: "Memory deleted.",
  supersede: "Memory superseded and removed from automatic recall.",
  dispute: "Claim relationship updated.",
};
const KIND_LABELS: Record<string, string> = {
  fact: "Fact",
  preference: "Preference",
  project: "Project context",
};
const SOURCE_LABELS: Record<string, string> = {
  owner: "Owner",
  model: "Sam suggestion",
  conversation: "Conversation",
  tool: "Tool result",
  web: "Web page",
};

function contentTooLong(content: string) {
  return Array.from(content).length > MAX_CONTENT;
}

function MemoryTime({ value }: { value?: string }) {
  if (!value) return "Unavailable";
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? (
    <time dateTime={value} title={value}>
      {date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
    </time>
  ) : (
    "Unavailable"
  );
}

function EntryMetadata({ row, inspected }: { row: MemoryRecord; inspected: boolean }) {
  return (
    <dl className="memory-manager__metadata">
      <div>
        <dt>Scope</dt>
        <dd>
          {row.scope.startsWith("workspace:")
            ? "Workspace"
            : row.scope === "personal"
              ? "Personal"
              : row.scope}
        </dd>
      </div>
      <div>
        <dt>Source</dt>
        <dd>{SOURCE_LABELS[row.source_kind] ?? row.source_kind}</dd>
      </div>
      <div>
        <dt>Updated</dt>
        <dd>
          <MemoryTime value={row.updated_at} />
        </dd>
      </div>
      {inspected && (
        <>
          <div>
            <dt>Created</dt>
            <dd>
              <MemoryTime value={row.created_at} />
            </dd>
          </div>
          <div>
            <dt>Version</dt>
            <dd>Revision {row.revision}</dd>
          </div>
          <div>
            <dt>Record reference</dt>
            <dd>
              <code>{row.id}</code>
            </dd>
          </div>
          <div>
            <dt>Source reference</dt>
            <dd>{row.source_ref}</dd>
          </div>
          {row.update_ref && (
            <div>
              <dt>Last change reference</dt>
              <dd>{row.update_ref}</dd>
            </div>
          )}
          {row.superseded_by && (
            <>
              <div>
                <dt>Replacement record reference</dt>
                <dd>
                  <code>{row.superseded_by}</code>
                </dd>
              </div>
              <div>
                <dt>Superseded</dt>
                <dd>
                  <MemoryTime value={row.superseded_at ?? undefined} />
                </dd>
              </div>
            </>
          )}
          {row.scope.startsWith("workspace:") && (
            <div>
              <dt>Workspace reference</dt>
              <dd>{row.scope.slice("workspace:".length)}</dd>
            </div>
          )}
        </>
      )}
    </dl>
  );
}

function canCompareMemory(current: MemoryRecord, replacement: MemoryRecord) {
  return (
    current.id !== replacement.id &&
    current.scope === replacement.scope &&
    current.review === "reviewed" &&
    replacement.review === "reviewed" &&
    !current.preview &&
    !replacement.preview &&
    !current.superseded_by &&
    !replacement.superseded_by
  );
}

export function MemoryComparison({
  current,
  replacement,
  confirming = false,
  onSetUnresolved,
  disabled = false,
}: {
  current: MemoryRecord;
  replacement: MemoryRecord;
  confirming?: boolean;
  onSetUnresolved?: (unresolved: boolean) => void;
  disabled?: boolean;
}) {
  if (!canCompareMemory(current, replacement)) return null;
  const unresolved = current.unresolved_with?.includes(replacement.id) === true;
  return (
    <details open={confirming || undefined}>
      <summary>Compare saved claims</summary>
      <p>
        Both claims stay eligible for recall. Mark a possible conflict as unresolved to flag
        uncertainty when either claim is recalled. Sam does not decide which claim is correct.
      </p>
      {[
        { label: "First reviewed claim", record: current },
        { label: "Selected comparison claim", record: replacement },
      ].map(({ label, record }) => (
        <section key={record.id} aria-label={label}>
          <strong>{label}</strong>
          <p className="memory-manager__preview">{record.content}</p>
          <EntryMetadata row={record} inspected />
        </section>
      ))}
      {unresolved && (
        <p>
          Saved as unresolved. Correcting, deleting or superseding either claim clears this
          relationship.
        </p>
      )}
      {!confirming && onSetUnresolved && (
        <button type="button" disabled={disabled} onClick={() => onSetUnresolved(!unresolved)}>
          {unresolved ? "Clear unresolved mark" : "Mark comparison unresolved"}
        </button>
      )}
    </details>
  );
}

export function BackupReceiptDetails({
  receipt,
}: {
  receipt: NonNullable<ReturnType<typeof memoryBackupReceipt>>;
}) {
  return (
    <div className="memory-manager__preview">
      <p>Latest backup this session · {receipt.bytes.toLocaleString()} bytes</p>
      <code>{receipt.filename}</code>
      <details>
        <summary>SHA-256 checksum</summary>
        <code>{receipt.sha256}</code>
        <CopyText text={receipt.sha256} label="Copy backup checksum" />
      </details>
    </div>
  );
}

export function MemoryManager({
  client,
  connected,
  blockedReason,
  panelHost,
  open: controlledOpen,
  onOpenChange,
}: {
  client: ProtocolClient;
  connected: boolean;
  blockedReason?: string;
  panelHost?: HTMLElement | null;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const actions = useSyncExternalStore(
    client.subscribe,
    client.getAgencySnapshot,
    client.getAgencySnapshot,
  );
  const [localOpen, setLocalOpen] = useState(false);
  const open = controlledOpen ?? localOpen;
  const setOpen = onOpenChange ?? setLocalOpen;
  const panelId = useId();
  const reviewContext = client.getAgencyReviewContext();
  const reveal = useRef<HTMLButtonElement>(null);
  const composer = useRef<HTMLDetailsElement>(null);
  const correctionField = useRef<HTMLTextAreaElement>(null);
  const replacementDetails = useRef<HTMLElement>(null);
  const replacementTrigger = useRef<HTMLButtonElement>(null);
  const pending = useRef<Operation | undefined>(undefined);
  const maintenanceRequestId = useRef<string | undefined>(undefined);
  const [request, setRequest] = useState<{ id: string; operation: Operation }>();
  const [view, setView] = useState<PageView>();
  const [query, setQuery] = useState("");
  const [newScope, setNewScope] = useState("personal");
  const [kind, setKind] = useState("preference");
  const [content, setContent] = useState("");
  const [editing, setEditing] = useState<{ record: MemoryRecord; content: string }>();
  const [deleting, setDeleting] = useState<string>();
  const [replacement, setReplacement] = useState<MemoryRecord>();
  const [linkedReplacement, setLinkedReplacement] = useState<{
    original: Pick<MemoryRecord, "id" | "scope" | "superseded_by">;
    actionId: string;
  }>();
  const linkedAction = reviewContext
    ? actions.find(
        (action) =>
          action.id === linkedReplacement?.actionId && action.reviewContext === reviewContext,
      )
    : undefined;
  const linked =
    linkedReplacement &&
    linkedMemoryReplacement(linkedReplacement.original, linkedAction?.result?.record);
  const [superseding, setSuperseding] = useState<string>();
  const [notice, setNotice] = useState<{ text: string; error?: boolean }>();
  const [semanticNotice, setSemanticNotice] = useState<{ text: string; error?: boolean }>();
  const [backupNotice, setBackupNotice] = useState<{ text: string; error?: boolean }>();
  const [needsRefresh, setNeedsRefresh] = useState(false);

  const run = useCallback(
    async (operation: Operation, args: Record<string, unknown>) => {
      if (!connected || pending.current) return;
      pending.current = operation;
      const backupAction = operation.name === "backup" || operation.name === "verify_backup";
      const maintenance = operation.name === "refresh_semantic" || backupAction;
      if (operation.name === "refresh_semantic") setSemanticNotice(undefined);
      if (backupAction) setBackupNotice(undefined);
      if (operation.name !== "list" || !operation.saved) setNotice(undefined);
      setRequest({ id: "admitting", operation });
      const id = await client.executeCapability(
        `memory.${operation.name}`,
        args,
        maintenance || operation.name === "dispute"
          ? operation.reviewContext
          : operation.name === "get"
            ? (operation.replacementFor ?? operation.comparisonFor)?.reviewContext
            : undefined,
      );
      if (pending.current !== operation) {
        if (id && maintenance) void client.cancelCapability(id);
        return;
      }
      if (id) {
        if (maintenance) maintenanceRequestId.current = id;
        setRequest({ id, operation });
      } else {
        pending.current = undefined;
        setRequest(undefined);
        const notice = {
          error: true,
          text:
            operation.name === "list" && operation.saved
              ? `${operation.saved} Refresh to check the current list.`
              : "Memory request unavailable. Check the owner connection and try again.",
        };
        if (backupAction) setBackupNotice(notice);
        else if (operation.name === "refresh_semantic") setSemanticNotice(notice);
        else setNotice(notice);
      }
    },
    [client, connected],
  );
  const loadPage = useCallback(
    (selection: PageSelection, saved?: string) =>
      run(
        { name: "list", selection, saved },
        {
          query: selection.query,
          scope: selection.scope,
          review: selection.review,
          offset: selection.offset,
        },
      ),
    [run],
  );

  useEffect(() => {
    if (open && connected) {
      void loadPage(FIRST_PAGE);
      return;
    }
    pending.current = undefined;
    if (maintenanceRequestId.current) void client.cancelCapability(maintenanceRequestId.current);
    maintenanceRequestId.current = undefined;
    setRequest(undefined);
    setView(undefined);
    setQuery("");
    setContent("");
    setEditing(undefined);
    setDeleting(undefined);
    setReplacement(undefined);
    setLinkedReplacement(undefined);
    setSuperseding(undefined);
    setNotice(undefined);
    setSemanticNotice(undefined);
    setBackupNotice(undefined);
    setNeedsRefresh(false);
    if (composer.current) composer.current.open = false;
  }, [open, connected, loadPage, client]);

  const inspected = editing?.record;
  useEffect(() => {
    if (inspected) correctionField.current?.focus();
  }, [inspected]);

  useEffect(() => {
    if (linked) replacementDetails.current?.focus();
  }, [linked]);

  useEffect(() => {
    if (!connected || !open) return;
    const action = actions.find((item) => item.id === request?.id);
    const operation = pending.current;
    if (!operation || !action || !TERMINAL_ACTION_STATES.has(action.state)) return;
    pending.current = undefined;
    setRequest(undefined);
    const name = operation.name;
    if (name === "backup" || name === "verify_backup") {
      maintenanceRequestId.current = undefined;
      if (client.getAgencyReviewContext() !== operation.reviewContext) return;
      const receipt =
        action.state === "completed" && !action.truncated && memoryBackupReceipt(action.result);
      if (receipt && name === "backup") {
        setView((prior) =>
          prior?.backup?.reviewContext === operation.reviewContext
            ? { ...prior, backup: { ...prior.backup, latest: receipt } }
            : prior,
        );
        setBackupNotice({ text: "Private Memory backup created in the configured folder." });
      } else if (receipt && name === "verify_backup" && receipt.filename === operation.filename) {
        const schema = action.result?.schema_version;
        setBackupNotice(
          typeof schema === "number" && Number.isSafeInteger(schema) && schema > 0
            ? {
                text: `The checksum and SQLite integrity checks passed for Memory schema ${schema}. Verification leaves the backup and live Memory unchanged.`,
              }
            : { error: true, text: "Backup verification returned an incomplete receipt." },
        );
      } else {
        setBackupNotice({
          error: true,
          text:
            action.output ?? "Backup result could not be verified. Check the configured folder.",
        });
      }
      return;
    }
    if (name === "refresh_semantic") {
      maintenanceRequestId.current = undefined;
      if (client.getAgencyReviewContext() !== operation.reviewContext) return;
      const recall = action.result?.recall;
      if (
        action.state === "completed" &&
        !action.truncated &&
        (recall === "current" || recall === "empty")
      ) {
        setView((prior) => prior && { ...prior, recall: recallStatuses[recall] });
        setSemanticNotice({
          text:
            recall === "current"
              ? "Local semantic snapshot refreshed."
              : "No reviewed records to index in this scope.",
        });
      } else {
        setSemanticNotice({
          error: true,
          text: action.output ?? `Refresh ${actionStatus(action).toLowerCase()}.`,
        });
      }
      return;
    }
    const mutation = name !== "list" && name !== "get";
    if (action.state !== "completed" || action.truncated) {
      const missingResult = action.state === "uncertain" || action.truncated;
      const message = action.truncated
        ? "Sam returned an incomplete memory response."
        : (action.output ?? `Memory request ${actionStatus(action).toLowerCase()}.`);
      const refreshRequired =
        mutation &&
        (missingResult || action.state === "stale" || /changed or missing/.test(message));
      if (mutation) {
        setDeleting(undefined);
        setSuperseding(undefined);
        if (refreshRequired) {
          setReplacement(undefined);
          setNeedsRefresh(true);
        }
      }
      const prefix = name === "list" && operation.saved ? `${operation.saved} ` : "";
      const followUp =
        refreshRequired && !/refresh/i.test(message)
          ? " Refresh before trying again."
          : name === "list" && view?.records
            ? " Showing the last loaded page."
            : "";
      setNotice({
        error: true,
        text: `${prefix}${message}${followUp}`,
      });
      return;
    }

    if (name === "list") {
      const result = memoryPage(action.result, operation.selection.offset);
      if (!result) {
        setNotice({
          error: true,
          text: `${operation.saved ? `${operation.saved} ` : ""}Sam returned an unreadable memory list. Try refreshing.${view?.records ? " Showing the last loaded page." : ""}`,
        });
        return;
      }
      const recall = action.result?.recall;
      const route = parseSemanticRoute(action.result?.semantic_refresh);
      const backupState = action.result?.backup_status;
      setView({
        selection: operation.selection,
        ...result,
        recall:
          typeof recall === "string" && Object.hasOwn(recallStatuses, recall)
            ? recallStatuses[recall as keyof typeof recallStatuses]
            : undefined,
        semanticRefresh:
          route && action.reviewContext
            ? { route, reviewContext: action.reviewContext }
            : undefined,
        backup:
          action.reviewContext &&
          (backupState === "ready" || backupState === "disabled" || backupState === "unavailable")
            ? {
                state: backupState,
                reviewContext: action.reviewContext,
                latest: memoryBackupReceipt(action.result?.latest_backup),
              }
            : undefined,
      });
      setEditing(undefined);
      setDeleting(undefined);
      setSuperseding(undefined);
      setLinkedReplacement(undefined);
      setNeedsRefresh(false);
      return;
    }

    const record = memoryRecord(action.result?.record);
    if (name === "dispute" && client.getAgencyReviewContext() !== operation.reviewContext) return;
    if (name === "get") {
      const comparison = operation.comparisonFor;
      if (comparison) {
        if (client.getAgencyReviewContext() !== comparison.reviewContext) return;
        if (
          record?.id === operation.recordId &&
          record.scope === comparison.scope &&
          record.unresolved_with?.includes(comparison.id) &&
          record.review === "reviewed" &&
          !record.preview
        )
          setReplacement(record);
        else setNotice({ error: true, text: "The linked claim is unavailable. Refresh Memory." });
        return;
      }
      const original = operation.replacementFor;
      if (original) {
        if (client.getAgencyReviewContext() !== original.reviewContext) return;
        const relation = {
          id: original.id,
          scope: original.scope,
          superseded_by: operation.recordId,
        };
        if (linkedMemoryReplacement(relation, record))
          setLinkedReplacement({ original: relation, actionId: action.id });
        else
          setNotice({
            error: true,
            text: "The linked replacement is unavailable. Refresh to check the saved claim.",
          });
        return;
      }
      if (!record || record.preview || record.id !== operation.recordId) {
        setNotice({
          error: true,
          text: "Sam did not return the full entry. Refresh and try again.",
        });
        return;
      }
      setDeleting(undefined);
      setSuperseding(undefined);
      setEditing({ record, content: record.content });
      return;
    }

    const confirmed =
      name === "delete"
        ? action.result?.deleted === operation.recordId
        : record?.review === "reviewed" &&
          !record.preview &&
          (name === "create" || record.id === operation.recordId) &&
          (name !== "supersede" || record.superseded_by === operation.replacementId) &&
          (name !== "dispute" ||
            (record.unresolved_with?.includes(operation.peerId) === true) === operation.unresolved);
    if (!confirmed) {
      setDeleting(undefined);
      setSuperseding(undefined);
      setReplacement(undefined);
      setNeedsRefresh(true);
      setNotice({
        error: true,
        text: "Memory change was unconfirmed. Refresh before trying again.",
      });
      return;
    }

    // A write can change ordering, or remove a row from the current filter.
    // Re-read from the beginning without displaying the pre-write list.
    const selection =
      name === "create"
        ? FIRST_PAGE
        : { ...FIRST_PAGE, ...view?.selection, offset: 0, previous: [] };
    if (name === "create") {
      setContent("");
      setQuery("");
      if (composer.current) composer.current.open = false;
    }
    setEditing(undefined);
    setDeleting(undefined);
    setSuperseding(undefined);
    setReplacement(undefined);
    setLinkedReplacement(undefined);
    setView({ selection });
    const saved =
      operation.name === "delete" && operation.review === "proposed"
        ? "Proposal rejected and removed."
        : operation.name === "correct" && operation.review === "proposed"
          ? "Corrected proposal approved and saved."
          : name === "dispute"
            ? operation.unresolved
              ? "Saved as unresolved."
              : "Unresolved mark cleared."
            : SAVED[name];
    setNotice({ text: saved });
    void loadPage(selection, saved);
  }, [actions, request, client, connected, open, loadPage, view]);

  const applied = view?.selection ?? FIRST_PAGE;
  const semanticRefresh =
    view?.semanticRefresh?.reviewContext === reviewContext ? view?.semanticRefresh : undefined;
  const backup = view?.backup?.reviewContext === reviewContext ? view?.backup : undefined;
  const latestBackup = backup?.latest;
  const backupRequest =
    request?.operation.name === "backup" || request?.operation.name === "verify_backup"
      ? request
      : undefined;
  const pageCount = view?.records?.length ?? 0;
  const busy = !!request;
  const readDisabled = !connected || busy;
  const writeDisabled = readDisabled || needsRefresh;
  const createTooLong = contentTooLong(content);
  const search = (review: Review, scope = applied.scope) =>
    loadPage({ ...FIRST_PAGE, query: query.trim(), scope, review });
  const emptyMessage = applied.query
    ? "No matching memories."
    : applied.review === "proposed"
      ? "No proposals waiting for review."
      : "No saved memories in this view.";

  return (
    <>
      <WorkspaceToolButton
        tool="Memory"
        buttonRef={reveal}
        expanded={open}
        controls={panelId}
        onClick={() => setOpen(!open)}
      />
      {open && (
        <WorkspacePlacement host={panelHost}>
          <section id={panelId} className="memory-manager" aria-label="Sam Memory">
            <WorkspacePanelHeader
              title="Sam Memory"
              description="Local personal and project context"
              onClose={() => {
                setOpen(false);
                reveal.current?.focus();
              }}
            />
            <p>
              Saved memories persist between sessions and can inform local conversations in scope.
              Review Sam’s proposals here before they can be recalled.
            </p>
            {replacement && (
              <div className="memory-manager__notice">
                <strong>Claim selected for comparison</strong>
                <p>
                  {replacement.content.slice(0, 160)}
                  {replacement.content.length > 160 && "…"}
                </p>
                <small>Inspect a different reviewed claim in the same scope to compare both.</small>{" "}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setReplacement(undefined);
                    setSuperseding(undefined);
                  }}
                >
                  Clear comparison selection
                </button>
              </div>
            )}

            {!connected && (
              <output>
                {blockedReason ?? "Connect through Sam's owner window to manage memory."}
              </output>
            )}
            {connected && view?.recall && !needsRefresh && (
              <details>
                <summary>Recall status</summary>
                <p>{view.recall}</p>
                {semanticRefresh ? (
                  <>
                    <p>
                      Local embedding model{" "}
                      <strong>
                        {semanticRefresh.route.provider} / {semanticRefresh.route.model}
                      </strong>
                    </p>
                    <p>
                      Version <code>{semanticRefresh.route.version}</code> ·{" "}
                      {semanticRefresh.route.dimensions} dimensions.
                    </p>
                    <p>
                      These are the configured model settings. Sam checks the local service when you
                      refresh or use a built index. Refresh uses reviewed Personal and current
                      workspace Memory, independent of the visible filters.
                    </p>
                    <button
                      type="button"
                      disabled={readDisabled}
                      onClick={() =>
                        void run(
                          {
                            name: "refresh_semantic",
                            reviewContext: semanticRefresh.reviewContext,
                          },
                          { ...semanticRefresh.route },
                        )
                      }
                    >
                      Refresh local semantic index
                    </button>
                    {request?.operation.name === "refresh_semantic" &&
                      request.id !== "admitting" && (
                        <button
                          type="button"
                          onClick={() => void client.cancelCapability(request.id)}
                        >
                          Cancel index refresh
                        </button>
                      )}
                    {request?.operation.name === "refresh_semantic" && (
                      <output>
                        {PROGRESS.refresh_semantic} · {memoryRequestStatus(actions, request.id)}
                      </output>
                    )}
                    {semanticNotice && (
                      <output
                        className="memory-manager__notice"
                        role={semanticNotice.error ? "alert" : "status"}
                      >
                        {semanticNotice.text}
                      </output>
                    )}
                  </>
                ) : (
                  <p>
                    A refresh is available only with a trusted host-configured local embedding
                    model.
                  </p>
                )}
              </details>
            )}
            {connected && backup && (
              <details>
                <summary>Memory backup and verification</summary>
                <p>
                  Export all Memory records, including proposals and superseded entries, to the
                  configured private folder. The database is plaintext. Anyone with access to the
                  file can read it. Saved History and workspace files are separate. Sam can verify
                  the latest known backup after restart when the private runtime state and
                  configured destination are unchanged.
                </p>
                {backup.state === "ready" ? (
                  <>
                    <button
                      type="button"
                      disabled={writeDisabled}
                      onClick={() =>
                        void run(
                          { name: "backup", reviewContext: backup.reviewContext },
                          { scope: "memory" },
                        )
                      }
                    >
                      Create private Memory backup
                    </button>
                    {latestBackup && (
                      <>
                        <BackupReceiptDetails receipt={latestBackup} />
                        <p>
                          Verify checks this copy against its session receipt and inspects the
                          SQLite schema and integrity in read-only mode.
                        </p>
                        <button
                          type="button"
                          disabled={readDisabled}
                          onClick={() =>
                            void run(
                              {
                                name: "verify_backup",
                                filename: latestBackup.filename,
                                reviewContext: backup.reviewContext,
                              },
                              { filename: latestBackup.filename },
                            )
                          }
                        >
                          Verify latest Memory backup
                        </button>
                      </>
                    )}
                    <small>Sam retains the latest receipt until restart.</small>
                    {backupRequest && backupRequest.id !== "admitting" && (
                      <button
                        type="button"
                        onClick={() => void client.cancelCapability(backupRequest.id)}
                      >
                        {backupRequest.operation.name === "backup"
                          ? "Cancel Memory backup"
                          : "Cancel backup verification"}
                      </button>
                    )}
                  </>
                ) : (
                  <p>
                    {backup.state === "disabled"
                      ? "To enable backup, configure an existing private destination in Sam's startup settings."
                      : "The configured backup destination is unavailable. Check it and restart Sam."}
                  </p>
                )}
                {backupRequest && (
                  <output>
                    {PROGRESS[backupRequest.operation.name]} ·{" "}
                    {memoryRequestStatus(actions, backupRequest.id)}
                  </output>
                )}
                {backupNotice && (
                  <output
                    className="memory-manager__notice"
                    role={backupNotice.error ? "alert" : "status"}
                  >
                    {backupNotice.text}
                  </output>
                )}
              </details>
            )}
            <details ref={composer} className="memory-manager__composer">
              <summary>Add a memory</summary>
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  if (!writeDisabled && content.trim() && !createTooLong)
                    void run({ name: "create" }, { content, kind, scope: newScope });
                }}
              >
                <label>
                  New memory
                  <textarea
                    value={content}
                    maxLength={MAX_CONTENT * 2}
                    aria-invalid={createTooLong}
                    disabled={readDisabled}
                    onChange={(event) => setContent(event.currentTarget.value)}
                  />
                </label>
                <small>
                  Save a lasting fact, preference, or project detail. Keep credentials out of
                  Memory.
                </small>
                {createTooLong && (
                  <small role="alert">Memory can contain up to {MAX_CONTENT} characters.</small>
                )}
                <div className="memory-manager__filters">
                  <label>
                    Memory kind
                    <select
                      value={kind}
                      disabled={readDisabled}
                      onChange={(event) => setKind(event.currentTarget.value)}
                    >
                      <option value="preference">Preference</option>
                      <option value="fact">Fact</option>
                      <option value="project">Project context</option>
                    </select>
                  </label>
                  <label>
                    Memory scope
                    <select
                      value={newScope}
                      disabled={readDisabled}
                      onChange={(event) => setNewScope(event.currentTarget.value)}
                    >
                      <option value="personal">Personal</option>
                      <option value="workspace">This workspace</option>
                    </select>
                  </label>
                </div>
                <button type="submit" disabled={writeDisabled || !content.trim() || createTooLong}>
                  Save memory
                </button>
              </form>
            </details>
            <fieldset className="memory-manager__views" aria-label="Memory view">
              <button
                type="button"
                aria-pressed={applied.review === "reviewed"}
                disabled={readDisabled}
                onClick={() => void search("reviewed")}
              >
                Saved memories
              </button>
              <button
                type="button"
                aria-pressed={applied.review === "proposed"}
                disabled={readDisabled}
                onClick={() => void search("proposed")}
              >
                Proposals to review
              </button>
            </fieldset>
            <form
              onSubmit={(event) => {
                event.preventDefault();
                void search(applied.review);
              }}
            >
              <div className="memory-manager__filters">
                <label>
                  Search memory
                  <input
                    value={query}
                    placeholder="Match all words"
                    maxLength={256}
                    disabled={readDisabled}
                    onChange={(event) => setQuery(event.currentTarget.value)}
                  />
                </label>
                <label>
                  Filter by scope
                  <select
                    value={applied.scope}
                    disabled={readDisabled}
                    onChange={(event) =>
                      void search(applied.review, event.currentTarget.value as Scope)
                    }
                  >
                    <option value="all">All scopes</option>
                    <option value="personal">Personal</option>
                    <option value="workspace">This workspace</option>
                  </select>
                </label>
              </div>
              <button type="submit" disabled={!connected || !!request}>
                Search / refresh
              </button>
            </form>
            {connected && notice && (
              <output className="memory-manager__notice" role={notice.error ? "alert" : "status"}>
                {notice.text}
              </output>
            )}
            {connected &&
              request &&
              request.operation.name !== "refresh_semantic" &&
              request.operation.name !== "backup" &&
              request.operation.name !== "verify_backup" && (
                <output className="memory-manager__notice" aria-live="polite">
                  {request.operation.name === "delete" && request.operation.review === "proposed"
                    ? "Rejecting proposal"
                    : PROGRESS[request.operation.name]}{" "}
                  · {memoryRequestStatus(actions, request.id)}
                </output>
              )}
            {connected && view && pageCount > 0 && request?.operation.name !== "list" && (
              <output>
                {pageCount}{" "}
                {applied.query
                  ? pageCount === 1
                    ? "match"
                    : "matches"
                  : pageCount === 1
                    ? "record"
                    : "records"}{" "}
                on this page.
                {view.nextOffset !== undefined && " More available."}
              </output>
            )}
            <section
              className="memory-manager__records"
              aria-label="Memory entries"
              aria-busy={request?.operation.name === "list"}
            >
              {connected &&
                view?.records?.map((row) => {
                  const entry = editing?.record.id === row.id ? editing : undefined;
                  const current = entry?.record ?? row;
                  const modified = entry && entry.content.trim() !== current.content;
                  const correctionTooLong = !!entry && contentTooLong(entry.content);
                  const currentReviewed = current.review === "reviewed" && !current.superseded_by;
                  const chosenReplacement = replacement?.id === current.id;
                  const maySupersede =
                    entry && replacement && canCompareMemory(current, replacement);
                  return (
                    <article key={row.id}>
                      <strong>{KIND_LABELS[current.kind] ?? current.kind}</strong>{" "}
                      <span className="memory-manager__state" data-review={current.review}>
                        {current.review === "proposed"
                          ? "Pending review"
                          : current.superseded_by
                            ? "Superseded · excluded from recall"
                            : "Saved · reviewed"}
                      </span>
                      {!entry && (
                        <p className="memory-manager__preview">
                          {row.content}
                          {row.preview && "…"}
                        </p>
                      )}
                      <EntryMetadata row={current} inspected={!!entry} />
                      {current.superseded_by && current.review === "reviewed" && (
                        <button
                          type="button"
                          disabled={readDisabled || !reviewContext}
                          onClick={(event) => {
                            const recordId = current.superseded_by;
                            if (!recordId || !reviewContext) return;
                            replacementTrigger.current = event.currentTarget;
                            setLinkedReplacement(undefined);
                            void run(
                              {
                                name: "get",
                                recordId,
                                replacementFor: {
                                  id: current.id,
                                  scope: current.scope,
                                  reviewContext,
                                },
                              },
                              { id: recordId },
                            );
                          }}
                        >
                          Inspect replacement
                        </button>
                      )}
                      {linked && linkedReplacement?.original.id === current.id && (
                        <section
                          ref={replacementDetails}
                          aria-label="Linked replacement"
                          tabIndex={-1}
                        >
                          <strong>Linked replacement</strong>
                          <p>
                            {linked.superseded_by
                              ? "This replacement was also superseded."
                              : "Saved · reviewed"}
                          </p>
                          <p className="memory-manager__preview">{linked.content}</p>
                          <EntryMetadata row={linked} inspected />
                          <button
                            type="button"
                            onClick={() => {
                              setLinkedReplacement(undefined);
                              replacementTrigger.current?.focus();
                            }}
                          >
                            Close replacement
                          </button>
                        </section>
                      )}
                      {entry && (
                        <form
                          onSubmit={(event) => {
                            event.preventDefault();
                            if (
                              !writeDisabled &&
                              modified &&
                              entry.content.trim() &&
                              !correctionTooLong
                            )
                              void run(
                                { name: "correct", recordId: current.id, review: current.review },
                                {
                                  id: current.id,
                                  revision: current.revision,
                                  content: entry.content,
                                },
                              );
                          }}
                        >
                          <label>
                            Correct memory
                            <textarea
                              ref={correctionField}
                              value={entry.content}
                              maxLength={MAX_CONTENT * 2}
                              aria-invalid={correctionTooLong}
                              disabled={readDisabled}
                              onChange={(event) =>
                                setEditing({ record: current, content: event.currentTarget.value })
                              }
                            />
                          </label>
                          {correctionTooLong && (
                            <small role="alert">
                              Memory can contain up to {MAX_CONTENT} characters.
                            </small>
                          )}
                          <div className="memory-manager__actions">
                            {current.review === "proposed" && (
                              <button
                                type="button"
                                disabled={writeDisabled || !!modified}
                                onClick={() =>
                                  void run(
                                    { name: "approve", recordId: current.id },
                                    { id: current.id, revision: current.revision },
                                  )
                                }
                              >
                                Approve as written
                              </button>
                            )}
                            <button
                              type="submit"
                              disabled={
                                writeDisabled ||
                                !modified ||
                                !entry.content.trim() ||
                                correctionTooLong
                              }
                            >
                              {current.review === "proposed"
                                ? "Save correction and approve"
                                : "Save correction"}
                            </button>
                          </div>
                        </form>
                      )}
                      {current.unresolved_with?.length ? (
                        <p>
                          {current.unresolved_with.length} unresolved{" "}
                          {current.unresolved_with.length === 1 ? "comparison" : "comparisons"}
                        </p>
                      ) : null}
                      {entry &&
                        reviewContext &&
                        current.unresolved_with?.map((id, index) => (
                          <button
                            type="button"
                            key={id}
                            disabled={readDisabled || !!modified || replacement?.id === id}
                            onClick={() =>
                              void run(
                                {
                                  name: "get",
                                  recordId: id,
                                  comparisonFor: {
                                    id: current.id,
                                    scope: current.scope,
                                    reviewContext,
                                  },
                                },
                                { id },
                              )
                            }
                          >
                            Compare linked claim
                            {current.unresolved_with?.length === 1 ? "" : ` ${index + 1}`}
                          </button>
                        ))}
                      {maySupersede && replacement && (
                        <MemoryComparison
                          key={`${reviewContext}:${current.id}:${current.revision}:${replacement.id}:${replacement.revision}`}
                          current={current}
                          replacement={replacement}
                          confirming={superseding === current.id}
                          disabled={writeDisabled || !!modified}
                          onSetUnresolved={
                            reviewContext
                              ? (unresolved) =>
                                  void run(
                                    {
                                      name: "dispute",
                                      recordId: current.id,
                                      peerId: replacement.id,
                                      reviewContext,
                                      unresolved,
                                    },
                                    {
                                      id: current.id,
                                      revision: current.revision,
                                      peer_id: replacement.id,
                                      peer_revision: replacement.revision,
                                      unresolved,
                                    },
                                  )
                              : undefined
                          }
                        />
                      )}
                      <div className="memory-manager__actions">
                        {entry ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => {
                              setEditing(undefined);
                              setDeleting(undefined);
                              setSuperseding(undefined);
                            }}
                          >
                            Close entry
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={readDisabled}
                            onClick={() =>
                              void run({ name: "get", recordId: row.id }, { id: row.id })
                            }
                          >
                            {row.review === "proposed" ? "Review proposal" : "Inspect / correct"}
                          </button>
                        )}
                        {entry && currentReviewed && !chosenReplacement && (
                          <button
                            type="button"
                            disabled={writeDisabled || !!modified}
                            onClick={() => {
                              setReplacement(current);
                              setSuperseding(undefined);
                            }}
                          >
                            Select for claim comparison
                          </button>
                        )}
                        {maySupersede && superseding !== current.id && (
                          <button
                            type="button"
                            disabled={writeDisabled || !!modified}
                            onClick={() => setSuperseding(current.id)}
                          >
                            Mark superseded
                          </button>
                        )}
                        {maySupersede && superseding === current.id && (
                          <>
                            <p>
                              This memory stays in Saved for inspection and stops appearing in
                              automatic recall.
                            </p>
                            <button
                              type="button"
                              disabled={writeDisabled || !!modified}
                              onClick={() =>
                                void run(
                                  {
                                    name: "supersede",
                                    recordId: current.id,
                                    replacementId: replacement.id,
                                  },
                                  {
                                    id: current.id,
                                    revision: current.revision,
                                    replacement_id: replacement.id,
                                    replacement_revision: replacement.revision,
                                  },
                                )
                              }
                            >
                              Confirm supersession
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => setSuperseding(undefined)}
                            >
                              Cancel supersession
                            </button>
                          </>
                        )}
                        {deleting !== row.id && (
                          <button
                            type="button"
                            disabled={writeDisabled}
                            onClick={() => setDeleting(row.id)}
                          >
                            {current.review === "proposed" ? "Reject proposal" : "Delete"}
                          </button>
                        )}
                        {deleting === row.id && (
                          <>
                            <button
                              type="button"
                              disabled={writeDisabled}
                              onClick={() =>
                                void run(
                                  { name: "delete", recordId: current.id, review: current.review },
                                  { id: current.id, revision: current.revision },
                                )
                              }
                            >
                              {current.review === "proposed"
                                ? "Confirm rejection and remove"
                                : "Confirm permanent delete"}
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => setDeleting(undefined)}
                            >
                              {current.review === "proposed" ? "Cancel rejection" : "Cancel delete"}
                            </button>
                          </>
                        )}
                      </div>
                    </article>
                  );
                })}
              {connected && !busy && !view?.records?.length && !notice?.error && (
                <p>{view?.records ? emptyMessage : "Refresh to load memory."}</p>
              )}
            </section>
            {view && (applied.previous.length > 0 || view.nextOffset !== undefined) && (
              <nav className="memory-manager__pagination" aria-label="Memory pages">
                <button
                  type="button"
                  disabled={!applied.previous.length || readDisabled || needsRefresh}
                  onClick={() => {
                    const offset = applied.previous.at(-1);
                    if (offset !== undefined)
                      void loadPage({
                        ...applied,
                        offset,
                        previous: applied.previous.slice(0, -1),
                      });
                  }}
                >
                  Previous
                </button>
                <span>Page {applied.previous.length + 1}</span>
                <button
                  type="button"
                  disabled={view.nextOffset === undefined || readDisabled || needsRefresh}
                  onClick={() => {
                    if (view.nextOffset !== undefined)
                      void loadPage({
                        ...applied,
                        offset: view.nextOffset,
                        previous: [...applied.previous, applied.offset],
                      });
                  }}
                >
                  Next
                </button>
              </nav>
            )}
          </section>
        </WorkspacePlacement>
      )}
    </>
  );
}
