import { useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { CopyText } from "../components/CopyText";
import {
  WorkspacePanelHeader,
  WorkspacePlacement,
  WorkspaceToolButton,
} from "../components/WorkspaceTool";
import type { UiState } from "../protocol/types";
import { providerDisplayName } from "../provider-lifecycle";
import { SpeechStatusFields } from "../RuntimeStatus";
import type { ProtocolClient } from "../state/client";
import { connectionPresentation, hasCurrentRuntimeSnapshot, statusPresentation } from "../status";
import {
  type AgencyAction,
  actionStatus,
  CONSOLE_GIT_STATUS_PREVIEW,
  consumedSelectedObservations,
  inspectionPlanProgress,
  MAX_WORKSPACE_CONTEXT_READS,
  parseWorkspaceProposal,
  TERMINAL_ACTION_STATES,
  WORKSPACE_MAX_ATTACHMENTS,
  WORKSPACE_MAX_START_LINE,
  type WorkspaceComparisonRange,
  type WorkspaceInspectionStep,
  type WorkspaceSearchMatch,
  workspaceComparisonRefresh,
  workspaceComparisonSide,
  workspaceComparisonSummary,
  workspaceConsoleResults,
  workspaceContextSteps,
  workspaceDirectory,
  workspaceInspectionSteps,
  workspaceSearchMatches,
} from "./state";

const PATHLESS_ACTIONS = new Set([
  "system.info",
  "system.context",
  "browser.read",
  "browser.close",
  CONSOLE_GIT_STATUS_PREVIEW,
]);

const WORKSPACE_ACTION_LABELS: Readonly<Record<string, string>> = {
  "files.list": "List directory",
  "files.stat": "Inspect file or directory",
  "files.search": "Search workspace text",
  "files.read": "Read text file",
  "files.compare": "Compare text excerpts",
  "system.info": "System information",
  "system.context": "Conversation readiness and context",
  "browser.navigate": "Open public HTTPS page",
  "browser.read": "Read current browser page",
  "browser.close": "Close owned browser",
  "workspace.recommend": "Local inspection suggestions",
};

const CONTEXT_REQUEST_STATUS: Readonly<Record<string, string>> = {
  none: "No request has been prepared for this conversation.",
  admitted: "The current request was accepted. Sam is preparing its context.",
  prepared: "Context was prepared for the current request.",
  completed: "The last response completed.",
  cancelled: "The last request was cancelled.",
  superseded: "A newer turn replaced this request.",
  model_failed: "The last model request failed. Check the selected local model before retrying.",
  failed: "The last response could not finish. Check conversation status before retrying.",
};

export function consoleArguments(
  capability: string,
  path: string,
  {
    query = "",
    glob = "",
    startLine = 1,
  }: { query?: string; glob?: string; startLine?: number } = {},
): Record<string, unknown> {
  if (capability === "browser.navigate") return { url: path };
  const target = { root: "workspace", path };
  switch (capability) {
    case "files.list":
      return { ...target, max_entries: 100, depth: 0 };
    case "files.read":
      return {
        ...target,
        max_bytes: 8_192,
        max_lines: 200,
        ...(startLine > 1 ? { start_line: startLine } : {}),
      };
    case "files.stat":
      return target;
    case "files.search":
      return { ...target, query, ...(glob ? { glob } : {}), max_matches: 20, excerpt_chars: 120 };
    default:
      return {};
  }
}

export function ConsoleOutput({
  action,
  startPlan,
  prepareDirectoryAction,
}: {
  action: AgencyAction;
  startPlan?: (steps: WorkspaceInspectionStep[]) => void;
  prepareDirectoryAction?: (
    capability: "files.list" | "files.stat" | "files.read",
    path: string,
  ) => void;
}) {
  const result = action.state === "completed" ? action.result : undefined;
  if (result && action.capability === "browser.close" && result.closed === true) {
    return (
      <p>{result.already_closed === true ? "Browser was already closed." : "Browser closed."}</p>
    );
  }
  if (
    result &&
    (action.capability === "browser.navigate" || action.capability === "browser.read")
  ) {
    return (
      <>
        <p>{action.capability === "browser.navigate" ? "Page opened." : "Current page read."}</p>
        {typeof result.title === "string" && result.title && <strong>{result.title}</strong>}
        <details>
          <summary>Page text{action.truncated ? " (truncated)" : ""}</summary>
          {typeof result.text === "string" && result.text ? (
            <pre>{result.text}</pre>
          ) : (
            <p>No readable text.</p>
          )}
        </details>
      </>
    );
  }
  if (action.capability === "system.context" && result) {
    const request = result.last_request;
    return (
      <>
        <p>
          {result.model_available === true
            ? "Sam reports an available model selection."
            : "Select an available model before requesting a response."}
        </p>
        <p>
          {CONTEXT_REQUEST_STATUS[String(result.request_status)] ??
            (result.response_active === true ? "A response is active." : "No response is active.")}
        </p>
        {request && typeof request === "object" ? (
          <details>
            <summary>
              {result.request_historical === true
                ? "Last prepared request sizes"
                : "Prepared request sizes"}
            </summary>
            <p>
              Sam measured these characters while preparing the request. The model's token limit and
              what it consumed are separate.
            </p>
            <dl>
              {Object.entries({
                request_characters: "Owner request",
                history_characters: "Recent History",
                memory_characters: "Reviewed Memory",
                workspace_characters: "Workspace observations",
              }).map(([key, label]) => {
                const count = (request as Record<string, unknown>)[key];
                return typeof count === "number" && Number.isSafeInteger(count) && count >= 0 ? (
                  <div key={key}>
                    <dt>{label}</dt>
                    <dd>
                      {count} characters
                      {key === "history_characters" &&
                      typeof result.history_limit_characters === "number"
                        ? ` of ${result.history_limit_characters.toLocaleString()}`
                        : key === "memory_characters" &&
                            typeof result.memory_limit_characters === "number"
                          ? ` of ${result.memory_limit_characters.toLocaleString()}`
                          : ""}
                    </dd>
                  </div>
                ) : null;
              })}
            </dl>
          </details>
        ) : (
          <p>A request summary appears after Sam prepares a request in this conversation.</p>
        )}
      </>
    );
  }
  const comparison = action.capability === "files.compare" && workspaceComparisonSummary(result);
  if (comparison) {
    return (
      <>
        <dl>
          {(["left", "right"] as const).map((side) => {
            const excerpt = comparison[side];
            const lastLine = excerpt.startLine + excerpt.lines - 1;
            return (
              <div key={side}>
                <dt>{side === "left" ? "Left excerpt (first)" : "Right excerpt (second)"}</dt>
                <dd>
                  <code>{excerpt.path}</code> ·{" "}
                  {excerpt.lines === 0
                    ? `No sampled lines at line ${excerpt.startLine}`
                    : excerpt.lines === 1
                      ? `Line ${excerpt.startLine}`
                      : `Lines ${excerpt.startLine}–${lastLine}`}
                </dd>
              </div>
            );
          })}
        </dl>
        <p>
          Only these excerpts were compared. Other lines and line terminators are outside this
          result.
        </p>
        {comparison.equal ? (
          <p>These excerpt lines match.</p>
        ) : (
          <>
            <p>
              Differences in the selected excerpts. Hunk line numbers are relative to each excerpt.
            </p>
            {comparison.diff && (
              <>
                <pre>{comparison.diff}</pre>
                <CopyText text={comparison.diff} label="Copy excerpt differences" />
              </>
            )}
          </>
        )}
        {action.truncated && (
          <small>
            An excerpt or display limit was reached. Read another range to compare more lines.
          </small>
        )}
      </>
    );
  }
  const directory = action.capability === "files.list" ? workspaceDirectory(result) : undefined;
  if (directory) {
    const root = directory.directory === ".";
    const parent = directory.directory.split("/").slice(0, -1).join("/") || ".";
    return (
      <>
        <p>Directory listing · {root ? "Workspace root" : <code>{directory.directory}</code>}</p>
        <small>Hidden names are excluded. A prepared action needs a new submission.</small>
        {prepareDirectoryAction && !root && (
          <div>
            <button type="button" onClick={() => prepareDirectoryAction("files.list", parent)}>
              Prepare parent listing
            </button>{" "}
            {parent !== "." && (
              <button type="button" onClick={() => prepareDirectoryAction("files.list", ".")}>
                Prepare workspace root
              </button>
            )}
          </div>
        )}
        {directory.entries.length ? (
          <ul aria-label="Directory entries">
            {directory.entries.map((entry) => (
              <li key={entry.path}>
                <code>{entry.name}</code>
                {" · "}
                {entry.kind === "directory"
                  ? "Directory"
                  : entry.kind === "symlink"
                    ? "Symbolic link"
                    : entry.size !== undefined
                      ? `${entry.size} bytes`
                      : "File"}
                {prepareDirectoryAction && entry.kind !== "symlink" && (
                  <button
                    type="button"
                    aria-label={`Prepare ${entry.kind === "directory" ? "directory listing" : "file inspection"} for ${entry.path}`}
                    onClick={() =>
                      prepareDirectoryAction(
                        entry.kind === "directory" ? "files.list" : "files.stat",
                        entry.path,
                      )
                    }
                  >
                    {entry.kind === "directory" ? "Prepare listing" : "Prepare inspection"}
                  </button>
                )}
                {prepareDirectoryAction && entry.kind === "file" && (
                  <button
                    type="button"
                    aria-label={`Prepare text read for ${entry.path}`}
                    onClick={() => prepareDirectoryAction("files.read", entry.path)}
                  >
                    Prepare read
                  </button>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p>No directory entries returned.</p>
        )}
        {(action.truncated || directory.incomplete) && (
          <small>Directory results are incomplete.</small>
        )}
      </>
    );
  }
  const path = result?.root === "workspace" && typeof result.path === "string" ? result.path : null;
  if (action.capability === "files.read" && path && result) {
    const firstLine = readCount(result.start_line) || 1;
    const lineCount = readCount(result.lines_returned);
    const content = typeof result.content === "string" ? result.content : undefined;
    if (result.binary === true || content !== undefined) {
      return (
        <>
          <strong>{path}</strong>
          {result.binary === true ? (
            <p>This file is binary or uses an unsupported text encoding.</p>
          ) : !content ? (
            <p>No text returned starting at line {firstLine}.</p>
          ) : (
            <>
              {lineCount !== undefined && lineCount > 0 && (
                <p>
                  {lineCount === 1
                    ? `Line ${firstLine}`
                    : `Lines ${firstLine}–${firstLine + lineCount - 1}`}
                </p>
              )}
              <pre>{content}</pre>
              <CopyText text={content} label="Copy file excerpt" />
            </>
          )}
          {action.truncated && <small>Result truncated</small>}
        </>
      );
    }
  }
  const matches = action.capability === "files.search" ? workspaceSearchMatches(result) : undefined;
  if (!matches || !result)
    return (
      <>
        {action.output && <pre>{action.output}</pre>}
        {action.truncated && <small>Result truncated</small>}
      </>
    );
  const checked = readCount(result.files_scanned);
  const skippedBinary = readCount(result.skipped_binary) ?? 0;
  const skippedLarge = readCount(result.skipped_large) ?? 0;
  return (
    <>
      <p>
        {matches.length
          ? `${matches.length} matching ${matches.length === 1 ? "line" : "lines"}`
          : "No matching lines in scanned text"}
      </p>
      {checked !== undefined && <p>Files checked: {checked}.</p>}
      {(skippedBinary > 0 || skippedLarge > 0) && (
        <p>
          Skipped {skippedBinary} binary or unsupported and {skippedLarge} oversized.
        </p>
      )}
      {action.truncated && <small>Search reached a result or scan limit.</small>}
      {startPlan && workspaceInspectionSteps(matches).length > 0 && (
        <>
          <button type="button" onClick={() => startPlan(workspaceInspectionSteps(matches))}>
            Review inspection plan
          </button>
          <SearchContextPicker matches={matches} review={startPlan} />
        </>
      )}
      {matches.map((match) => (
        <div key={`${match.path}:${match.line}`}>
          <small>
            {match.path} · line {match.line}
          </small>
          <pre>{match.excerpt}</pre>
          {startPlan && workspaceInspectionSteps([match]).length > 0 && (
            <button
              type="button"
              onClick={() => startPlan(workspaceInspectionSteps([match]))}
              aria-label={`Review observed match in ${match.path} at line ${match.line}`}
            >
              Review this match
            </button>
          )}
        </div>
      ))}
    </>
  );
}

function SearchContextPicker({
  matches,
  review,
}: {
  matches: readonly WorkspaceSearchMatch[];
  review: (steps: WorkspaceInspectionStep[]) => void;
}) {
  const observed = new Map(
    matches
      .filter((match) => workspaceContextSteps([match]).length > 0)
      .map((match) => [`${match.path}:${match.line}:${match.observation}`, match]),
  );
  const [picked, setPicked] = useState<string[]>([]);
  const current = picked.filter((id) => observed.has(id));
  if (!observed.size) return null;
  return (
    <details>
      <summary>Choose search matches for a plan</summary>
      <p>
        Review the lines around each match, in the order you select them. Long lines may be
        truncated.
      </p>
      <output>
        {current.length} of {MAX_WORKSPACE_CONTEXT_READS} matches selected.
      </output>
      <ul aria-label="Matches with a file observation">
        {[...observed].map(([id, match]) => {
          const selected = current.includes(id);
          return (
            <li key={id}>
              <button
                type="button"
                aria-pressed={selected}
                disabled={!selected && current.length >= MAX_WORKSPACE_CONTEXT_READS}
                onClick={() =>
                  setPicked((previous) => {
                    const available = previous.filter((item) => observed.has(item));
                    return available.includes(id)
                      ? available.filter((item) => item !== id)
                      : available.length < MAX_WORKSPACE_CONTEXT_READS
                        ? [...available, id]
                        : available;
                  })
                }
              >
                {match.path} · line {match.line}
              </button>
            </li>
          );
        })}
      </ul>
      <button
        type="button"
        disabled={current.length === 0}
        onClick={() =>
          review(workspaceContextSteps(current.flatMap((id) => observed.get(id) ?? [])))
        }
      >
        Review selected context reads
      </button>
    </details>
  );
}

function readCount(value: unknown): number | undefined {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}

interface InspectionPlanSource {
  id: string;
  reviewContext: string;
  steps: readonly WorkspaceInspectionStep[];
  origin: "model" | "search" | "comparison";
}

interface InspectionPlanState extends InspectionPlanSource {
  decisions: Readonly<Record<number, string | null>>;
  cancelled: boolean;
  objective: string;
}

interface ComparisonReview {
  id: string;
  reviewContext: string;
  sourceIds: readonly string[];
  ranges: readonly WorkspaceComparisonRange[];
}

function InspectionPlan({
  plan,
  actions,
  client,
  submitting,
  inspectResult,
  update,
  close,
}: {
  plan: InspectionPlanState;
  actions: readonly AgencyAction[];
  client: ProtocolClient;
  submitting: { current: boolean };
  inspectResult: (id: string) => void;
  update: (change: (previous: InspectionPlanState) => InspectionPlanState) => void;
  close: () => void;
}) {
  const { steps, decisions, cancelled, reviewContext } = plan;
  const heading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => heading.current?.focus(), []);
  const stale = reviewContext !== client.getAgencyReviewContext();
  const {
    results,
    current,
    active,
    ready,
    stopped,
    completed,
    skipped,
    submitted,
    failed,
    cancelled: cancelledSteps,
    pending,
    unconfirmed,
  } = inspectionPlanProgress(steps.length, decisions, actions, stale || cancelled);
  const running = active && !TERMINAL_ACTION_STATES.has(active.state);
  const decide = (index: number, decision: string | null) =>
    update((previous) => ({
      ...previous,
      decisions: { ...previous.decisions, [index]: decision },
    }));
  const submit = async (index: number) => {
    if (!ready || submitting.current || index !== current) return;
    submitting.current = true;
    decide(index, "submitting");
    try {
      const step = steps[index];
      const id = await client.executeCapability(step.capability, step.arguments, reviewContext);
      decide(index, id ?? "not-admitted");
    } finally {
      submitting.current = false;
    }
  };
  return (
    <section aria-label="Workspace inspection plan">
      <h3 ref={heading} tabIndex={-1}>
        Workspace inspection plan
      </h3>
      <p>
        {plan.origin === "model"
          ? "Sam suggested these independent operations. Review and submit each step individually. They have no prior file observation."
          : plan.origin === "comparison"
            ? "Review each fresh read. Its result can be selected for a new comparison."
            : "Search complete. Review and submit each follow-up individually."}
      </p>
      <label>
        Investigation objective{" "}
        <input
          value={plan.objective}
          maxLength={160}
          disabled={stale}
          onChange={(event) => {
            const objective = event.currentTarget.value;
            update((previous) => ({ ...previous, objective }));
          }}
        />
      </label>
      <small>This note stays in the current window while the plan is open.</small>
      <p>
        {submitted} submitted · {completed} completed · {pending} pending review · {skipped} skipped
        {failed > 0 && ` · ${failed} failed or rejected`}
        {cancelledSteps > 0 && ` · ${cancelledSteps} cancelled`}
        {unconfirmed > 0 && ` · ${unconfirmed} unavailable or unconfirmed`}
      </p>
      {completed > 0 && !stale && (
        <p>
          Review the observed results below. Eligible local reads can be selected for synthesis from
          Console results.
        </p>
      )}
      <output aria-live="polite">
        {stale
          ? "Plan retired. Search again on the current connection."
          : cancelled
            ? "Plan stopped."
            : current < 0
              ? completed === 0
                ? "All steps skipped. This plan has no observed results."
                : `Plan complete. ${completed} completed, ${skipped} skipped.`
              : stopped
                ? "Plan stopped at an unresolved step."
                : ""}
      </output>
      <ol>
        {steps.map((step, index) => {
          const result = results[index];
          const decision = decisions[index];
          return (
            <li key={`${index}:${step.label}`}>
              <span>{step.label}</span>
              {" · "}
              <output>
                {result
                  ? actionStatus(result)
                  : decision === null
                    ? "Skipped"
                    : decision === "submitting"
                      ? "Submitting"
                      : decision
                        ? "Submission unavailable or result expired"
                        : stopped
                          ? "Stopped before submission"
                          : "Pending review"}
              </output>
              {result?.state === "completed" && !stale && !result.retired && (
                <button type="button" onClick={() => inspectResult(result.id)}>
                  View step {index + 1} result
                </button>
              )}
              {index === current && ready && (
                <>
                  <button type="button" onClick={() => void submit(index)}>
                    Submit this step
                  </button>
                  <button type="button" onClick={() => decide(index, null)}>
                    Skip this step
                  </button>
                </>
              )}
            </li>
          );
        })}
      </ol>
      {!stopped && current >= 0 && (
        <button
          type="button"
          disabled={decisions[current] === "submitting"}
          onClick={() => {
            update((previous) => ({ ...previous, cancelled: true }));
            if (running) void client.cancelCapability(active.id);
          }}
        >
          Stop plan
        </button>
      )}
      <button
        type="button"
        onClick={close}
        disabled={Boolean(running) || decisions[current] === "submitting"}
      >
        Close plan
      </button>
    </section>
  );
}

export function AgencyConsole({
  client,
  connected,
  blockedReason,
  runtime,
  panelHost,
  onToggleAttachment,
  selectedAttachments,
  onConsumeAttachments,
  open: controlledOpen,
  onOpenChange,
}: {
  client: ProtocolClient;
  connected: boolean;
  blockedReason?: string;
  runtime?: UiState;
  panelHost?: HTMLElement | null;
  onToggleAttachment?: (source: AgencyAction) => void;
  selectedAttachments?: readonly string[];
  onConsumeAttachments?: (ids: readonly string[]) => void;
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
  const actionId = `${panelId}-action`;
  const reveal = useRef<HTMLButtonElement>(null);
  const resultsRegion = useRef<HTMLElement>(null);
  const pathInput = useRef<HTMLInputElement>(null);
  const focusPreparedPath = useRef(false);
  const [capability, setCapability] = useState("files.list");
  const [path, setPath] = useState(".");
  const [url, setUrl] = useState("");
  const [query, setQuery] = useState("");
  const [glob, setGlob] = useState("");
  const [startLine, setStartLine] = useState("1");
  const [preparedContext, setPreparedContext] = useState<string>();
  const [expandedResult, setExpandedResult] = useState<string | null>();
  const manualSubmitting = useRef(false);
  const [manualPending, setManualPending] = useState(false);
  const [plan, setPlan] = useState<InspectionPlanState>();
  const [comparisonSelection, setComparisonSelection] = useState<{
    reviewContext: string;
    ids: readonly string[];
  }>();
  const [submittedComparisons, setSubmittedComparisons] = useState<readonly ComparisonReview[]>([]);
  const comparisonSubmitting = useRef(false);
  const planSubmitting = useRef(false);
  const [objectiveDraft, setObjectiveDraft] = useState("");
  const recommendationSubmitting = useRef(false);
  const [recommendation, setRecommendation] = useState<{
    id: string;
    objective: string;
    reviewContext: string;
  }>();
  const preparePlan = (source: InspectionPlanSource, objective = "") =>
    setPlan({ ...source, decisions: {}, cancelled: false, objective });
  const reviewedProposal = useRef<string | undefined>(undefined);
  const connection = runtime ? connectionPresentation(runtime) : "Core status unavailable";
  const live = runtime && hasCurrentRuntimeSnapshot(runtime);
  const currentReviewContext = client.getAgencyReviewContext();
  const modelProposal =
    live && runtime.workspaceProposal?.authorityEpoch === runtime.capabilityAuthorityEpoch
      ? runtime.workspaceProposal
      : undefined;
  const gitStatusPreviewAvailable = live && runtime.consoleGitStatusPreview === true;
  const selectedCapability =
    !gitStatusPreviewAvailable && capability === CONSOLE_GIT_STATUS_PREVIEW
      ? "files.list"
      : capability;
  useLayoutEffect(() => {
    if (
      !focusPreparedPath.current ||
      PATHLESS_ACTIONS.has(selectedCapability) ||
      !pathInput.current
    )
      return;
    focusPreparedPath.current = false;
    pathInput.current.focus();
  }, [selectedCapability]);
  const simulatingGitStatus = selectedCapability === CONSOLE_GIT_STATUS_PREVIEW;
  const navigatingBrowser = selectedCapability === "browser.navigate";
  const searching = selectedCapability === "files.search";
  const reading = selectedCapability === "files.read";
  const activity = live ? (statusPresentation(runtime).label ?? "Idle") : "Unavailable";
  const visibleActions = workspaceConsoleResults(
    actions,
    new Set([
      ...Object.values(plan?.decisions ?? {}).filter((id) => id !== null),
      ...(selectedAttachments ?? []),
      ...(comparisonSelection?.reviewContext === currentReviewContext
        ? (comparisonSelection?.ids ?? [])
        : []),
    ]),
  );
  useEffect(() => {
    if (!selectedAttachments?.length || !onConsumeAttachments) return;
    const consumed = consumedSelectedObservations(
      actions,
      selectedAttachments,
      currentReviewContext,
    );
    if (consumed.length) onConsumeAttachments(consumed);
  }, [actions, currentReviewContext, onConsumeAttachments, selectedAttachments]);
  const outputId = (id: string) => `${panelId}-result-${id}`;
  const openResult = (id: string) => {
    setExpandedResult(id);
    document.getElementById(outputId(id))?.focus();
  };

  const statusSummary = [
    connection,
    live ? "Runtime status current" : "Runtime status unavailable or stale",
    `Conversation: ${live ? runtime.conversationalState : "unavailable"}`,
    `Discovery: ${runtime?.providerDiscovery.status ?? "unavailable"}`,
    `Workspace capabilities: ${connected ? "available" : "unavailable"}`,
    `Visible action states: ${visibleActions.map((action) => action.state).join(", ") || "none"}`,
  ].join("\n");
  const activeCount = actions.filter((action) => !TERMINAL_ACTION_STATES.has(action.state)).length;
  const currentRecommendation =
    recommendation?.reviewContext === currentReviewContext ? recommendation : undefined;
  const resultActions = visibleActions.filter((action) => action.id !== currentRecommendation?.id);
  const latestResult = resultActions.find((action) => TERMINAL_ACTION_STATES.has(action.state));
  const recommendationAction = actions.find((action) => action.id === currentRecommendation?.id);
  const suggestedPlan =
    recommendationAction?.state === "completed" &&
    parseWorkspaceProposal(recommendationAction.result, recommendationAction.id);
  const availablePlan =
    suggestedPlan && suggestedPlan.authorityEpoch === runtime?.capabilityAuthorityEpoch
      ? suggestedPlan
      : undefined;
  const recommendationPending =
    recommendationAction && !TERMINAL_ACTION_STATES.has(recommendationAction.state);
  const recommendationSources = (selectedAttachments ?? []).flatMap((id) => {
    const action = actions.find((record) => record.id === id);
    return action?.attachment && action.reviewContext === currentReviewContext ? [action] : [];
  });
  const recommendationObjective = plan?.objective ?? objectiveDraft;
  const submitRecommendation = async () => {
    if (
      !currentReviewContext ||
      !recommendationObjective.trim() ||
      !recommendationSources.length ||
      recommendationPending ||
      recommendationSubmitting.current
    )
      return;
    recommendationSubmitting.current = true;
    const ids = recommendationSources.map((action) => action.id);
    try {
      const id = await client.executeCapability(
        "workspace.recommend",
        { objective: recommendationObjective.trim(), result_ids: ids },
        currentReviewContext,
      );
      if (!id || client.getAgencyReviewContext() !== currentReviewContext) return;
      setRecommendation({
        id,
        objective: recommendationObjective,
        reviewContext: currentReviewContext,
      });
    } finally {
      recommendationSubmitting.current = false;
    }
  };
  const comparisonContext = connected ? currentReviewContext : undefined;
  const comparisonIds =
    comparisonSelection?.reviewContext === comparisonContext
      ? (comparisonSelection?.ids ?? [])
      : [];
  const comparisonSides = comparisonIds.map((id) =>
    workspaceComparisonSide(
      actions.find((action) => action.id === id),
      comparisonContext,
    ),
  );
  const comparisonRetired =
    comparisonSelection && (!comparisonIds.length || comparisonSides.some((side) => !side));

  const comparisonToggle = (action: AgencyAction) => {
    const side = workspaceComparisonSide(action, comparisonContext);
    if (!side || !comparisonContext) return null;
    const selected = !comparisonRetired && comparisonIds.includes(action.id);
    return (
      <button
        type="button"
        aria-label={`Select ${side.path} from line ${side.start_line} for comparison`}
        aria-pressed={selected}
        disabled={!comparisonRetired && !selected && comparisonIds.length >= 2}
        onClick={() => {
          if (client.getAgencyReviewContext() !== comparisonContext) return;
          const current = comparisonRetired ? [] : comparisonIds;
          const ids = selected ? current.filter((id) => id !== action.id) : [...current, action.id];
          setComparisonSelection(
            ids.length ? { reviewContext: comparisonContext, ids } : undefined,
          );
        }}
      >
        Select for comparison
      </button>
    );
  };

  const submitComparison = async () => {
    const [left, right] = comparisonSides;
    if (!comparisonContext || !left || !right || activeCount >= 4 || comparisonSubmitting.current)
      return;
    comparisonSubmitting.current = true;
    try {
      const request = await client.executeCapability(
        "files.compare",
        { left, right },
        comparisonContext,
      );
      if (request) {
        const ranges = [left, right].map(({ path, start_line, max_lines, max_bytes }) => ({
          path,
          start_line,
          max_lines,
          max_bytes,
        }));
        setSubmittedComparisons((previous) => [
          ...previous.slice(-11),
          { id: request, reviewContext: comparisonContext, sourceIds: comparisonIds, ranges },
        ]);
        setComparisonSelection((previous) =>
          previous === comparisonSelection ? undefined : previous,
        );
        resultsRegion.current?.focus();
      }
    } finally {
      comparisonSubmitting.current = false;
    }
  };

  const usesWorkspacePath = selectedCapability.startsWith("files.");
  const preparedPathRetired =
    usesWorkspacePath && !!preparedContext && preparedContext !== currentReviewContext;
  const canSubmit =
    connected &&
    activeCount < 4 &&
    !preparedPathRetired &&
    (!searching || Boolean(query.trim())) &&
    (!navigatingBrowser || Boolean(url.trim()));
  return (
    <>
      <WorkspaceToolButton
        tool="Console"
        buttonRef={reveal}
        expanded={open}
        controls={panelId}
        onClick={() => setOpen(!open)}
      />
      {open && (
        <WorkspacePlacement host={panelHost}>
          <section id={panelId} className="agency-console" aria-label="Sam Console">
            <WorkspacePanelHeader
              title="Sam Console"
              description="Bounded owner actions"
              onClose={() => {
                setOpen(false);
                reveal.current?.focus();
              }}
            />
            {runtime && (
              <section className="console-status" aria-label="Operational status">
                <dl>
                  <dt>Owner session</dt>
                  <dd>{connection}</dd>
                  <dt>Model route</dt>
                  <dd>
                    {runtime.model ? (
                      <>
                        <span>
                          {providerDisplayName(runtime.provider)} · {runtime.model}
                        </span>
                        {live ? "" : " (last known)"}
                      </>
                    ) : (
                      "No confirmed model"
                    )}
                  </dd>
                  <dt>Activity</dt>
                  <dd>{activity}</dd>
                </dl>
                <details>
                  <summary>Speech readiness</summary>
                  <dl>
                    <SpeechStatusFields state={runtime} />
                  </dl>
                </details>
                <CopyText text={statusSummary} label="Copy operational status" />
                <details>
                  <summary>View status text for manual copy</summary>
                  <textarea
                    aria-label="Operational status text"
                    readOnly
                    value={statusSummary}
                    rows={6}
                  />
                </details>
              </section>
            )}

            {!connected && (
              <output>
                {blockedReason ?? "Connect through Sam's owner window to run actions."}
              </output>
            )}
            {activeCount >= 4 && (
              <output>Four actions are active. Finish or cancel one to continue.</output>
            )}
            <form
              onSubmit={(event) => {
                event.preventDefault();
                if (!canSubmit || manualSubmitting.current) return;
                manualSubmitting.current = true;
                setManualPending(true);
                setExpandedResult(undefined);
                void client
                  .executeCapability(
                    selectedCapability,
                    consoleArguments(selectedCapability, navigatingBrowser ? url : path, {
                      query,
                      glob,
                      startLine: Number(startLine),
                    }),
                    usesWorkspacePath ? preparedContext : undefined,
                  )
                  .finally(() => {
                    manualSubmitting.current = false;
                    setManualPending(false);
                  });
              }}
            >
              <label>
                <span id={actionId}>Action</span>
                <select
                  aria-labelledby={actionId}
                  value={selectedCapability}
                  onChange={(event) => {
                    setCapability(event.target.value);
                    setStartLine("1");
                  }}
                >
                  <optgroup label="Workspace">
                    <option value="files.list">List directory</option>
                    <option value="files.search">Search workspace text</option>
                    <option value="files.stat">Inspect file or directory</option>
                    <option value="files.read">Read text file</option>
                  </optgroup>
                  <optgroup label="Sam diagnostics">
                    <option value="system.info">System information</option>
                    <option value="system.context">Conversation readiness and context</option>
                  </optgroup>
                  <optgroup label="Isolated browser">
                    <option value="browser.navigate">Open public HTTPS page</option>
                    <option value="browser.read">Read current browser page</option>
                    <option value="browser.close">Close owned browser</option>
                  </optgroup>
                  {gitStatusPreviewAvailable && (
                    <option value={CONSOLE_GIT_STATUS_PREVIEW}>Simulate Git status</option>
                  )}
                </select>
              </label>
              {!PATHLESS_ACTIONS.has(selectedCapability) && (
                <label>
                  {navigatingBrowser
                    ? "Public HTTPS URL"
                    : searching
                      ? "Workspace directory"
                      : "Workspace path"}{" "}
                  <input
                    ref={pathInput}
                    value={navigatingBrowser ? url : path}
                    maxLength={navigatingBrowser ? 2048 : 4096}
                    onChange={(event) => {
                      if (navigatingBrowser) setUrl(event.target.value);
                      else {
                        setPreparedContext(undefined);
                        setPath(event.target.value);
                        if (reading) setStartLine("1");
                      }
                    }}
                  />
                </label>
              )}
              {searching && (
                <>
                  <label>
                    Text to find
                    <input
                      required
                      value={query}
                      maxLength={256}
                      onChange={(event) => setQuery(event.target.value)}
                    />
                  </label>
                  <label>
                    File name pattern
                    <input
                      value={glob}
                      placeholder="*.md"
                      maxLength={256}
                      onChange={(event) => setGlob(event.target.value)}
                    />
                  </label>
                </>
              )}
              {reading && (
                <label>
                  First line
                  <input
                    type="number"
                    required
                    min={1}
                    max={WORKSPACE_MAX_START_LINE}
                    value={startLine}
                    onChange={(event) => setStartLine(event.target.value)}
                  />
                </label>
              )}
              {usesWorkspacePath && preparedContext && (
                <output aria-live="polite">
                  {preparedPathRetired
                    ? "Prepared path retired. Edit the path or list the directory again."
                    : "Path prepared from the listing. Submit to inspect its current state."}
                </output>
              )}
              <button type="submit" disabled={!canSubmit || manualPending}>
                {manualPending
                  ? "Submitting…"
                  : simulatingGitStatus
                    ? "Review simulation"
                    : "Run action"}
              </button>
            </form>
            {!plan &&
              currentReviewContext &&
              modelProposal &&
              reviewedProposal.current !== modelProposal.id && (
                <button
                  type="button"
                  onClick={() => {
                    if (
                      client.getAgencyReviewContext() !== currentReviewContext ||
                      reviewedProposal.current === modelProposal.id
                    )
                      return;
                    reviewedProposal.current = modelProposal.id;
                    preparePlan({
                      id: modelProposal.id,
                      reviewContext: currentReviewContext,
                      steps: modelProposal.steps,
                      origin: "model",
                    });
                  }}
                >
                  Review workspace proposal from Sam
                </button>
              )}
            {plan && (
              <InspectionPlan
                key={plan.id}
                plan={plan}
                actions={actions}
                client={client}
                submitting={planSubmitting}
                inspectResult={openResult}
                update={(change) =>
                  setPlan((previous) =>
                    previous?.id === plan.id && previous.reviewContext === plan.reviewContext
                      ? change(previous)
                      : previous,
                  )
                }
                close={() => {
                  setPlan(undefined);
                  resultsRegion.current?.focus();
                }}
              />
            )}
            {comparisonSelection && (
              <section aria-label="Selected excerpts for comparison">
                <h3>Compare text excerpts</h3>
                {comparisonRetired ? (
                  <p>This selection expired. Read the excerpts again on the current connection.</p>
                ) : (
                  <>
                    <ol>
                      {comparisonSides.map((side, index) =>
                        side ? (
                          <li key={comparisonIds[index]}>
                            <strong>{index === 0 ? "Left" : "Right"}</strong> ·{" "}
                            <code>{side.path}</code> · from line {side.start_line}, up to{" "}
                            {side.max_lines} lines or {side.max_bytes} bytes{" "}
                            <button
                              type="button"
                              onClick={() => {
                                const ids = comparisonIds.filter(
                                  (_, position) => position !== index,
                                );
                                setComparisonSelection(
                                  ids.length && comparisonContext
                                    ? { reviewContext: comparisonContext, ids }
                                    : undefined,
                                );
                              }}
                            >
                              Remove {index === 0 ? "left" : "right"} excerpt
                            </button>
                          </li>
                        ) : null,
                      )}
                    </ol>
                    <p>
                      Choose two text reads. Compare rechecks both versions and samples each range.
                    </p>
                    {comparisonSides.length === 2 && comparisonContext && (
                      <button
                        type="button"
                        onClick={() =>
                          setComparisonSelection({
                            reviewContext: comparisonContext,
                            ids: [...comparisonIds].reverse(),
                          })
                        }
                      >
                        Swap comparison sides
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={comparisonSides.length !== 2 || activeCount >= 4}
                      onClick={() => void submitComparison()}
                    >
                      Compare selected excerpts
                    </button>
                  </>
                )}
                <button type="button" onClick={() => setComparisonSelection(undefined)}>
                  Clear comparison selection
                </button>
              </section>
            )}
            <section
              ref={resultsRegion}
              className="agency-console__output"
              aria-label="Console results"
              tabIndex={-1}
            >
              {onToggleAttachment && visibleActions.some((action) => action.attachment) && (
                <p>
                  {selectedAttachments?.length ?? 0} of {WORKSPACE_MAX_ATTACHMENTS} workspace
                  excerpts selected for conversation or local suggestions. Select again to remove an
                  excerpt.
                </p>
              )}
              {(recommendationSources.length > 0 || currentRecommendation) && (
                <section aria-label="Local inspection suggestions">
                  <h3>Suggest next inspections</h3>
                  <p>
                    Send the selected excerpts once to the indicated local model. Sam suggests steps
                    for review. Each inspection requires your submission.
                  </p>
                  {recommendationSources.length > 0 && (
                    <>
                      <ul>
                        {recommendationSources.map(({ id, attachment }) => (
                          <li key={id}>
                            <code>{attachment?.path}</code> from line {attachment?.startLine}
                            {" · "}
                            {attachment && providerDisplayName(attachment.provider)} /{" "}
                            {attachment?.model}
                          </li>
                        ))}
                      </ul>
                      {plan ? (
                        <p>Using the current plan’s investigation objective.</p>
                      ) : (
                        <label>
                          Investigation objective
                          <input
                            value={objectiveDraft}
                            maxLength={160}
                            onChange={(event) => setObjectiveDraft(event.currentTarget.value)}
                          />
                        </label>
                      )}
                      <button
                        type="button"
                        disabled={
                          !connected ||
                          !currentReviewContext ||
                          !recommendationObjective.trim() ||
                          recommendationPending ||
                          activeCount >= 4
                        }
                        onClick={() => void submitRecommendation()}
                      >
                        Request suggestions
                      </button>
                      {!recommendationObjective.trim() && (
                        <small>Enter an investigation objective first.</small>
                      )}
                    </>
                  )}
                  {recommendationAction && (
                    <output aria-live="polite">{actionStatus(recommendationAction)}</output>
                  )}
                  {recommendationAction && recommendationPending && (
                    <div className="agency-console__suggestion-actions">
                      <button
                        type="button"
                        disabled={!connected}
                        onClick={() => void client.cancelCapability(recommendationAction.id)}
                      >
                        Request cancellation
                      </button>
                    </div>
                  )}
                  {availablePlan && currentRecommendation && (
                    <div className="agency-console__suggestion-actions">
                      <button
                        type="button"
                        onClick={() => {
                          if (
                            client.getAgencyReviewContext() !== currentRecommendation.reviewContext
                          )
                            return;
                          preparePlan(
                            {
                              id: availablePlan.id,
                              steps: availablePlan.steps,
                              reviewContext: currentRecommendation.reviewContext,
                              origin: "model",
                            },
                            currentRecommendation.objective,
                          );
                          setRecommendation(undefined);
                        }}
                        disabled={!!plan}
                      >
                        Review {availablePlan.steps.length} suggested{" "}
                        {availablePlan.steps.length === 1 ? "step" : "steps"}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setRecommendation(undefined);
                          resultsRegion.current?.focus({ preventScroll: true });
                        }}
                      >
                        Dismiss suggestions
                      </button>
                      {plan && <small>Close the current plan to review these suggestions.</small>}
                    </div>
                  )}
                  {recommendationAction &&
                    TERMINAL_ACTION_STATES.has(recommendationAction.state) &&
                    !availablePlan && (
                      <p>
                        Suggestions are unavailable for this request. Read fresh excerpts before
                        trying again.
                      </p>
                    )}
                </section>
              )}
              <h3>Action results</h3>
              {resultActions.length === 0 && <p>No actions yet. Results appear here.</p>}
              {resultActions.map((action) => {
                const terminal = TERMINAL_ACTION_STATES.has(action.state);
                const expanded =
                  !terminal ||
                  action.id === (expandedResult === undefined ? latestResult?.id : expandedResult);
                const review =
                  action.capability === "files.compare" && comparisonContext
                    ? submittedComparisons.find(
                        (record) =>
                          record.id === action.id && record.reviewContext === comparisonContext,
                      )
                    : undefined;
                return (
                  <article key={action.id} id={outputId(action.id)} tabIndex={-1}>
                    <div className="agency-console__result-heading">
                      <strong>
                        {action.capability === CONSOLE_GIT_STATUS_PREVIEW
                          ? "Git status simulation"
                          : (WORKSPACE_ACTION_LABELS[action.capability] ?? action.capability)}
                      </strong>
                      <output aria-live="polite">{actionStatus(action)}</output>
                      {terminal && (
                        <button
                          type="button"
                          aria-expanded={expanded}
                          aria-controls={`${outputId(action.id)}-details`}
                          onClick={() => setExpandedResult(expanded ? null : action.id)}
                        >
                          {expanded ? "Collapse result" : "View result"}
                        </button>
                      )}
                    </div>
                    <div id={`${outputId(action.id)}-details`} hidden={!expanded}>
                      <details>
                        <summary>Action details</summary>
                        <small>{action.id}</small>
                      </details>
                      {action.review && (
                        <>
                          <p>
                            Working directory <code>{action.review.cwd}</code>
                          </p>
                          <p>Approving produces sample data. Git execution is disabled.</p>
                          <pre>{JSON.stringify(action.review.argv)}</pre>
                          <button
                            type="button"
                            disabled={!connected || Boolean(action.reviewCommandId)}
                            onClick={() => void client.reviewConsoleCapability(action.id, true)}
                          >
                            Approve simulation
                          </button>
                          <button
                            type="button"
                            disabled={!connected || Boolean(action.reviewCommandId)}
                            onClick={() => void client.reviewConsoleCapability(action.id, false)}
                          >
                            Reject simulation
                          </button>
                        </>
                      )}
                      {!TERMINAL_ACTION_STATES.has(action.state) && (
                        <button
                          type="button"
                          disabled={!connected}
                          onClick={() => {
                            void client.cancelCapability(action.id);
                          }}
                        >
                          Request cancellation
                        </button>
                      )}
                      {action.capability !== "workspace.recommend" && (
                        <ConsoleOutput
                          action={action}
                          prepareDirectoryAction={
                            connected &&
                            currentReviewContext &&
                            action.reviewContext === currentReviewContext
                              ? (nextCapability, nextPath) => {
                                  if (client.getAgencyReviewContext() !== currentReviewContext)
                                    return;
                                  setCapability(nextCapability);
                                  setPath(nextPath);
                                  setPreparedContext(currentReviewContext);
                                  setStartLine("1");
                                  if (nextCapability !== selectedCapability)
                                    focusPreparedPath.current = true;
                                  else pathInput.current?.focus();
                                }
                              : undefined
                          }
                          startPlan={
                            connected &&
                            !plan &&
                            currentReviewContext &&
                            action.reviewContext === currentReviewContext
                              ? (steps) => {
                                  if (
                                    !steps.length ||
                                    client.getAgencyReviewContext() !== currentReviewContext
                                  )
                                    return;
                                  preparePlan({
                                    id: action.id,
                                    reviewContext: currentReviewContext,
                                    steps,
                                    origin: "search",
                                  });
                                }
                              : undefined
                          }
                        />
                      )}
                      {review && (
                        <div>
                          {review.sourceIds.map((id, index) => {
                            const source = visibleActions.find((result) => result.id === id);
                            return workspaceComparisonSide(source, comparisonContext) ? (
                              <button key={id} type="button" onClick={() => openResult(id)}>
                                View {index === 0 ? "left" : "right"} source read
                              </button>
                            ) : null;
                          })}
                          {(action.state === "failed" || action.state === "stale") && !plan && (
                            <button
                              type="button"
                              onClick={() => {
                                if (client.getAgencyReviewContext() !== review.reviewContext)
                                  return;
                                const [left, right] = review.ranges.map(workspaceComparisonRefresh);
                                if (!left || !right) return;
                                preparePlan({
                                  id: action.id,
                                  reviewContext: review.reviewContext,
                                  steps: [left, right],
                                  origin: "comparison",
                                });
                              }}
                            >
                              Review two fresh reads
                            </button>
                          )}
                        </div>
                      )}
                      {comparisonToggle(action)}
                      {action.attachmentUsed && (
                        <p>Excerpt used for suggestions. Read again to reselect it.</p>
                      )}
                      {onToggleAttachment &&
                        action.attachment &&
                        action.reviewContext &&
                        action.reviewContext === currentReviewContext && (
                          <button
                            type="button"
                            aria-pressed={selectedAttachments?.includes(action.id) ?? false}
                            disabled={
                              !selectedAttachments?.includes(action.id) &&
                              (selectedAttachments?.length ?? 0) >= WORKSPACE_MAX_ATTACHMENTS
                            }
                            onClick={() => onToggleAttachment(action)}
                          >
                            Select observed excerpt
                          </button>
                        )}
                    </div>
                  </article>
                );
              })}
            </section>
          </section>
        </WorkspacePlacement>
      )}
    </>
  );
}
