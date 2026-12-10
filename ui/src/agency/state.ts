import type { ProtocolEvent } from "../protocol/types";

export const CONSOLE_GIT_STATUS_PREVIEW = "console.git_status_preview";
export const WORKSPACE_MAX_START_LINE = 1_048_576;
export const WORKSPACE_MAX_ATTACHMENTS = 3;
export const MAX_WORKSPACE_CONTEXT_READS = 3;
export const WORKSPACE_COMPARE_MAX_LINES = 40;
export const WORKSPACE_COMPARE_MAX_BYTES = 2048;
const hasControl = (text: string): boolean => /[\p{Cc}\p{Cf}\p{Cs}]/u.test(text);

export interface WorkspaceInspectionStep {
  capability: "files.search" | "files.stat" | "files.read";
  label: string;
  arguments: Record<string, unknown>;
}

export interface WorkspaceModelProposal {
  id: string;
  authorityEpoch: number;
  steps: WorkspaceInspectionStep[];
}

export function parseWorkspaceProposal(
  raw: unknown,
  id: string,
): WorkspaceModelProposal | undefined {
  if (!raw || typeof raw !== "object") return;
  const { steps, authority_epoch: authorityEpoch } = raw as Record<string, unknown>;
  if (
    typeof authorityEpoch !== "number" ||
    !Number.isSafeInteger(authorityEpoch) ||
    authorityEpoch < 0 ||
    !Array.isArray(steps) ||
    steps.length < 1 ||
    steps.length > 3
  )
    return;
  const parsed: WorkspaceInspectionStep[] = [];
  for (const step of steps) {
    if (!step || typeof step !== "object" || !step.arguments || typeof step.arguments !== "object")
      return;
    const args = step.arguments as Record<string, unknown>;
    const { path, query, start_line: line } = args;
    if (
      args.root !== "workspace" ||
      typeof path !== "string" ||
      !path ||
      path.length > 320 ||
      /[\\:*?<>|"]/.test(path) ||
      hasControl(path) ||
      (path !== "." &&
        !path
          .split("/")
          .every((part) => part && part !== "." && part !== ".." && !/[ .]$/.test(part)))
    )
      return;
    const target = { root: "workspace", path };
    if (
      step.capability === "files.search" &&
      !parsed.some((step) => step.capability === "files.search") &&
      typeof query === "string" &&
      query.trim() &&
      query.length <= 120 &&
      !hasControl(query) &&
      Object.keys(args).length === 5 &&
      args.max_matches === 12 &&
      args.excerpt_chars === 100
    ) {
      parsed.push({
        capability: "files.search",
        label: `Search ${path} for “${query}”`,
        arguments: { ...target, query, max_matches: 12, excerpt_chars: 100 },
      });
    } else if (step.capability === "files.stat" && Object.keys(args).length === 2) {
      parsed.push({
        capability: "files.stat",
        label: `Inspect metadata for ${path}`,
        arguments: target,
      });
    } else if (
      step.capability === "files.read" &&
      path !== "." &&
      typeof line === "number" &&
      Number.isSafeInteger(line) &&
      line >= 1 &&
      line <= WORKSPACE_MAX_START_LINE &&
      Object.keys(args).length === 5 &&
      args.max_lines === 40 &&
      args.max_bytes === 4096
    ) {
      parsed.push({
        capability: "files.read",
        label: `Read ${path} from line ${line} (up to 40 lines or 4 KiB)`,
        arguments: { ...target, start_line: line, max_lines: 40, max_bytes: 4096 },
      });
    } else return;
  }
  return { id, authorityEpoch, steps: parsed };
}

export interface WorkspaceSearchMatch {
  path: string;
  line: number;
  column: number;
  excerpt: string;
  observation?: string;
}

function workspaceRelativePath(path: unknown): path is string {
  return (
    typeof path === "string" &&
    path.length <= 4096 &&
    !/[:\\]/.test(path) &&
    !hasControl(path) &&
    path.split("/").every((part) => part && part !== "." && part !== "..")
  );
}

export interface WorkspaceComparisonRange {
  path: string;
  start_line: number;
  max_lines: number;
  max_bytes: number;
}

export interface WorkspaceComparisonSide extends WorkspaceComparisonRange {
  token: string;
}

function integerInRange(value: unknown, min: number, max: number): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min && value <= max;
}

function validComparisonRange(range: WorkspaceComparisonRange): boolean {
  return (
    workspaceRelativePath(range.path) &&
    range.path.length <= 320 &&
    integerInRange(range.start_line, 1, WORKSPACE_MAX_START_LINE) &&
    integerInRange(range.max_lines, 1, WORKSPACE_COMPARE_MAX_LINES) &&
    integerInRange(range.max_bytes, 1, WORKSPACE_COMPARE_MAX_BYTES)
  );
}

export function workspaceComparisonRefresh(
  range: WorkspaceComparisonRange,
): WorkspaceInspectionStep | undefined {
  if (!validComparisonRange(range)) return;
  const { path, start_line, max_lines, max_bytes } = range;
  return {
    capability: "files.read",
    label: `Read ${path} again (up to ${max_lines} lines from line ${start_line}, ${max_bytes} bytes)`,
    arguments: { root: "workspace", path, start_line, max_lines, max_bytes },
  };
}

export function workspaceComparisonSide(
  action: AgencyAction | undefined,
  reviewContext: string | undefined,
): WorkspaceComparisonSide | undefined {
  const result = action?.result;
  const path = result?.path;
  const receipt = result?.comparison_observation;
  if (
    !reviewContext ||
    action?.reviewContext !== reviewContext ||
    action.state !== "completed" ||
    action.capability !== "files.read" ||
    action.retired ||
    result?.root !== "workspace" ||
    result.binary !== false ||
    !workspaceRelativePath(path) ||
    path.length > 320 ||
    !receipt ||
    typeof receipt !== "object"
  )
    return;
  const { token, start_line, max_lines, max_bytes } = receipt as Record<string, unknown>;
  if (
    typeof token !== "string" ||
    !/^[0-9a-f]{64}$/.test(token) ||
    !integerInRange(start_line, 1, WORKSPACE_MAX_START_LINE) ||
    !integerInRange(max_lines, 1, WORKSPACE_COMPARE_MAX_LINES) ||
    !integerInRange(max_bytes, 1, WORKSPACE_COMPARE_MAX_BYTES)
  )
    return;
  return { path, token, start_line, max_lines, max_bytes };
}

export function workspaceComparisonSummary(result: Record<string, unknown> | undefined) {
  if (
    result?.root !== "workspace" ||
    typeof result.equal !== "boolean" ||
    typeof result.diff !== "string"
  )
    return;
  const parseSide = (raw: unknown) => {
    if (!raw || typeof raw !== "object") return;
    const side = raw as Record<string, unknown>;
    if (
      !workspaceRelativePath(side.path) ||
      !integerInRange(side.start_line, 1, WORKSPACE_MAX_START_LINE) ||
      !integerInRange(side.lines, 0, WORKSPACE_COMPARE_MAX_LINES)
    )
      return;
    return { path: side.path, startLine: side.start_line, lines: side.lines };
  };
  const left = parseSide(result.left);
  const right = parseSide(result.right);
  if (left && right) return { left, right, equal: result.equal, diff: result.diff };
}

interface WorkspaceDirectoryEntry {
  name: string;
  path: string;
  kind: "file" | "directory" | "symlink";
  size?: number;
}

export function workspaceDirectory(result: Record<string, unknown> | undefined) {
  if (
    result?.root !== "workspace" ||
    (result.path !== "." && !workspaceRelativePath(result.path)) ||
    !Array.isArray(result.entries)
  )
    return;
  const directory = result.path;
  const entries = new Map<string, WorkspaceDirectoryEntry>();
  for (const raw of result.entries.slice(0, 100)) {
    if (!raw || typeof raw !== "object") continue;
    const { name, path, kind, size } = raw as Record<string, unknown>;
    if (
      typeof name !== "string" ||
      name.includes("/") ||
      !workspaceRelativePath(path) ||
      path !== (directory === "." ? name : `${directory}/${name}`) ||
      (kind !== "file" && kind !== "directory" && kind !== "symlink")
    )
      continue;
    entries.set(path, {
      name,
      path,
      kind,
      size: typeof size === "number" && Number.isSafeInteger(size) && size >= 0 ? size : undefined,
    });
  }
  return {
    directory,
    entries: [...entries.values()],
    incomplete: entries.size !== result.entries.length,
  };
}

export function workspaceSearchMatches(
  result: Record<string, unknown> | undefined,
): WorkspaceSearchMatch[] | undefined {
  if (result?.root !== "workspace" || !Array.isArray(result.matches)) return;
  return result.matches.slice(0, 20).filter((match): match is WorkspaceSearchMatch => {
    if (typeof match !== "object" || match === null) return false;
    const { path, line, column, excerpt } = match;
    return (
      workspaceRelativePath(path) &&
      Number.isSafeInteger(line) &&
      line >= 1 &&
      line <= WORKSPACE_MAX_START_LINE &&
      Number.isSafeInteger(column) &&
      column >= 1 &&
      typeof excerpt === "string" &&
      excerpt.length <= 604
    );
  });
}

/** A review suggestion only. Each read still needs its own owner submission. */
export function suggestWorkspaceReads(
  matches: readonly WorkspaceSearchMatch[],
): ReadonlyArray<{ path: string; startLine: number }> {
  const files = new Map<string, number>();
  for (const { path, line } of matches) {
    if (!files.has(path)) files.set(path, line);
    if (files.size === 3) break;
  }
  return Array.from(files, ([path, startLine]) => ({ path, startLine }));
}

export function workspaceInspectionSteps(
  matches: readonly WorkspaceSearchMatch[],
): WorkspaceInspectionStep[] {
  const observed = matches.filter(
    (match) => typeof match.observation === "string" && /^[0-9a-f]{64}$/.test(match.observation),
  );
  return suggestWorkspaceReads(observed).flatMap(({ path, startLine }) => {
    const observation = observed.find((match) => match.path === path)?.observation;
    const target = { root: "workspace", path, observation };
    return [
      { capability: "files.stat", label: `Inspect metadata for ${path}`, arguments: target },
      {
        capability: "files.read",
        label: `Read ${path} from line ${startLine} (up to 40 lines or 4 KiB)`,
        arguments: { ...target, start_line: startLine, max_lines: 40, max_bytes: 4096 },
      },
    ];
  });
}

/** Prepare bounded, observed context reads in the owner's selection order. */
export function workspaceContextSteps(
  matches: readonly WorkspaceSearchMatch[],
): WorkspaceInspectionStep[] {
  if (matches.length > MAX_WORKSPACE_CONTEXT_READS) return [];
  const steps: WorkspaceInspectionStep[] = [];
  const seen = new Set<string>();
  for (const { path, line, observation } of matches) {
    const key = `${path}:${line}`;
    if (
      !workspaceRelativePath(path) ||
      !Number.isSafeInteger(line) ||
      line < 1 ||
      line > WORKSPACE_MAX_START_LINE ||
      typeof observation !== "string" ||
      !/^[0-9a-f]{64}$/.test(observation) ||
      seen.has(key)
    )
      return [];
    seen.add(key);
    const startLine = Math.max(1, line - 5);
    const endLine = Math.min(WORKSPACE_MAX_START_LINE, line + 5);
    steps.push({
      capability: "files.read",
      label: `Read context for ${path} at line ${line} (lines ${startLine}–${endLine}, up to 4 KiB)`,
      arguments: {
        root: "workspace",
        path,
        observation,
        start_line: startLine,
        max_lines: endLine - startLine + 1,
        max_bytes: 4096,
      },
    });
  }
  return steps;
}

export function inspectionPlanProgress(
  size: number,
  decisions: Readonly<Record<number, string | null>>,
  actions: readonly AgencyAction[],
  retired: boolean,
) {
  const results = Array.from({ length: size }, (_, index) =>
    actions.find((action) => action.id === decisions[index]),
  );
  const current = results.findIndex(
    (result, index) => decisions[index] !== null && result?.state !== "completed",
  );
  const active = results[current];
  const ready = !retired && current >= 0 && decisions[current] === undefined;
  const stopped =
    retired ||
    (current >= 0 &&
      Boolean(decisions[current]) &&
      (active ? TERMINAL_ACTION_STATES.has(active.state) : decisions[current] !== "submitting"));
  const completed = results.filter((result) => result?.state === "completed").length;
  const skipped = results.filter((_, index) => decisions[index] === null).length;
  const submitted = results.filter((_, index) => {
    const decision = decisions[index];
    return decision && decision !== "submitting" && decision !== "not-admitted";
  }).length;
  const failed = results.filter(
    (result) => result?.state === "failed" || result?.state === "denied",
  ).length;
  const cancelled = results.filter((result) => result?.state === "cancelled").length;
  const pending = results.filter((_, index) => decisions[index] === undefined).length;
  const unconfirmed = results.filter((result, index) => {
    const decision = decisions[index];
    return (
      decision &&
      decision !== "submitting" &&
      (!result || result.retired || result.state === "uncertain" || result.state === "stale")
    );
  }).length;
  return {
    results,
    current,
    active,
    ready,
    stopped,
    completed,
    skipped,
    submitted,
    failed,
    cancelled,
    pending,
    unconfirmed,
  };
}

interface ConsoleReview {
  id: string;
  cwd: string;
  argv: string[];
}

export interface AgencyAction {
  reviewContext?: string;
  attachment?: { path: string; provider: string; model: string; startLine: number };
  attachmentUsed?: boolean;
  id: string;
  capability: string;
  state: string;
  output?: string;
  result?: Record<string, unknown>;
  truncated?: boolean;
  acknowledged?: boolean;
  retired?: boolean;
  review?: ConsoleReview;
  reviewCommandId?: string;
}
export const TERMINAL_ACTION_STATES = new Set([
  "completed",
  "failed",
  "cancelled",
  "denied",
  "stale",
  "uncertain",
]);

export function workspaceConsoleResults(
  actions: readonly AgencyAction[],
  retainedIds: ReadonlySet<string>,
) {
  const console = actions.filter((action) => !action.capability.startsWith("memory."));
  const recent = [
    ...console.filter((action) => !TERMINAL_ACTION_STATES.has(action.state)).reverse(),
    ...console
      .filter((action) => TERMINAL_ACTION_STATES.has(action.state))
      .slice(-12)
      .reverse(),
  ];
  const included = new Set(recent.map((action) => action.id));
  return [
    ...recent,
    ...console.filter((action) => retainedIds.has(action.id) && !included.has(action.id)),
  ];
}

export function consumedSelectedObservations(
  actions: readonly AgencyAction[],
  selected: readonly string[],
  reviewContext?: string,
): string[] {
  if (!reviewContext) return [];
  return actions.flatMap((action) =>
    action.attachmentUsed && action.reviewContext === reviewContext && selected.includes(action.id)
      ? [action.id]
      : [],
  );
}

export function actionStatus(action: AgencyAction): string {
  if (action.capability === CONSOLE_GIT_STATUS_PREVIEW) {
    if (action.state === "completed") return "Simulation complete";
    if (action.state === "denied") return "Rejected or review expired";
  }
  if (action.state === "awaiting_review")
    return action.reviewCommandId ? "Decision submitted · awaiting outcome" : "Awaiting review";
  if (action.state === "queued")
    return action.acknowledged
      ? "Accepted — awaiting result"
      : "Submitted — awaiting acknowledgment";
  return (
    (
      {
        running: "Running",
        completed: "Completed",
        failed: "Failed",
        denied: "Rejected",
        cancelled: "Cancelled",
        stale: "Retired",
        uncertain: "Outcome not confirmed",
      } as Record<string, string>
    )[action.state] ?? "Awaiting result"
  );
}

function consoleReview(payload: unknown): ConsoleReview | undefined {
  if (typeof payload !== "object" || payload === null) return;
  const { id, mode, workspace, cwd, argv } = payload as Record<string, unknown>;
  if (
    typeof id !== "string" ||
    !/^[0-9a-f]{32}$/.test(id) ||
    mode !== "simulation" ||
    workspace !== "workspace" ||
    typeof cwd !== "string" ||
    cwd.length > 4096 ||
    (cwd !== "." && !/^(?:[a-z]:[\\/]|[/\\]{1,2})/i.test(cwd)) ||
    [...cwd].some((character) => character.charCodeAt(0) < 32) ||
    !Array.isArray(argv) ||
    argv.length < 2 ||
    argv.length > 12 ||
    !argv.every((argument) => typeof argument === "string" && /^[ -~]{1,128}$/.test(argument))
  )
    return;
  return { id, cwd, argv };
}

const BROWSER_FAILURE_MESSAGES = new Map([
  [
    "Browser requires a public HTTPS URL without embedded credentials",
    "Enter a public HTTPS URL without embedded credentials.",
  ],
  [
    "Browser private/local destination blocked",
    "Sam blocked a private or local browser destination.",
  ],
  ["Browser destination unavailable", "Sam could not resolve the public browser destination."],
  [
    "Browser navigation left its authorized origin",
    "Navigation left the authorized site and was blocked.",
  ],
  [
    "Owned browser unavailable: install Edge or Chrome separately",
    "Sam could not find a supported Edge or Chrome installation.",
  ],
  [
    "Owned browser adapter unavailable",
    "The isolated browser adapter is unavailable in this installation.",
  ],
  ["Owned browser could not start", "Sam could not start its isolated browser."],
  [
    "Could not confirm isolated browser closure",
    "Sam could not confirm browser closure. Use Close owned browser to retry before opening a page.",
  ],
  ["No owned browser page is open", "Open a public HTTPS page before reading the current page."],
  [
    "Browser navigation failed or timed out",
    "The page could not be opened. Check the URL and try again.",
  ],
  [
    "Browser page read failed or timed out",
    "The page could not be read. Open it again before retrying.",
  ],
]);

export function projectAgencyEvent(
  actions: readonly AgencyAction[],
  event: ProtocolEvent,
): readonly AgencyAction[] {
  if (event.type !== "capability.state") return actions;
  const { request_id: id, capability, state } = event.payload;
  if (typeof id !== "string" || typeof capability !== "string" || typeof state !== "string")
    return actions;
  const prior = actions.find((action) => action.id === id);
  // Events from another owner connection or retired operations cannot populate this console.
  if (
    !prior ||
    capability !== prior.capability ||
    state === "uncertain" ||
    (["running", "awaiting_review"].includes(prior.state) && state === "queued") ||
    !["queued", "awaiting_review", "running", ...TERMINAL_ACTION_STATES].includes(state) ||
    prior.retired ||
    (TERMINAL_ACTION_STATES.has(prior.state) && prior.state !== "uncertain")
  )
    return actions;
  const review = state === "awaiting_review" ? consoleReview(event.payload.approval) : undefined;
  if (
    state === "awaiting_review" &&
    (capability !== CONSOLE_GIT_STATUS_PREVIEW || prior.state !== "queued" || !review)
  )
    return actions;
  if (capability === CONSOLE_GIT_STATUS_PREVIEW && state === "completed") {
    const result = event.payload.result as Record<string, unknown> | undefined;
    if (
      result?.mode !== "simulation" ||
      result.process_started !== false ||
      result.workspace_inspected !== false
    )
      return actions;
  }
  const consoleFailure =
    !capability.startsWith("memory.") && ["failed", "denied", "stale", "cancelled"].includes(state);
  const retryComparison = capability === "files.compare" && ["failed", "stale"].includes(state);
  const browserFailure = capability.startsWith("browser.")
    ? state === "denied"
      ? "Sam did not receive authorization for this browser action."
      : state === "failed" && typeof event.payload.error === "string"
        ? BROWSER_FAILURE_MESSAGES.get(event.payload.error)
        : undefined
    : undefined;
  const output = retryComparison
    ? "Comparison could not use both current excerpts. Read them again, then reselect them."
    : consoleFailure
      ? (browserFailure ??
        "Sam could not complete this action. Inspect the request before deliberately trying again.")
      : event.payload.result !== undefined
        ? JSON.stringify(event.payload.result, null, 2)
        : typeof event.payload.error === "string"
          ? event.payload.error
          : prior.output;
  const reference = event.payload.workspace_attachment as Record<string, unknown> | undefined;
  const attachment =
    state === "completed" &&
    capability === "files.read" &&
    reference &&
    typeof reference.path === "string" &&
    reference.path.length <= 320 &&
    typeof reference.provider === "string" &&
    reference.provider.length <= 80 &&
    typeof reference.model === "string" &&
    reference.model.length <= 256
      ? {
          path: reference.path,
          provider: reference.provider,
          model: reference.model,
          startLine:
            typeof reference.start_line === "number" &&
            Number.isSafeInteger(reference.start_line) &&
            reference.start_line >= 1 &&
            reference.start_line <= WORKSPACE_MAX_START_LINE
              ? reference.start_line
              : 1,
        }
      : undefined;
  const consumed = event.payload.consumed_workspace_results;
  const consumedIds =
    capability === "workspace.recommend" &&
    state === "running" &&
    prior.reviewContext &&
    Array.isArray(consumed) &&
    consumed.length <= WORKSPACE_MAX_ATTACHMENTS &&
    consumed.every((value) => typeof value === "string" && value.length <= 128)
      ? consumed
      : [];
  return actions.map((action) =>
    action.id === id
      ? {
          ...action,
          capability,
          state,
          acknowledged: true,
          review,
          reviewCommandId: undefined,
          output: output?.slice(0, 20_000),
          attachment,
          result:
            !consoleFailure &&
            event.payload.result &&
            typeof event.payload.result === "object" &&
            !Array.isArray(event.payload.result) &&
            JSON.stringify(event.payload.result).length <= 16_384
              ? (event.payload.result as Record<string, unknown>)
              : undefined,
          truncated: event.payload.truncated === true || (output?.length ?? 0) > 20_000,
        }
      : consumedIds.includes(action.id) &&
          action.capability === "files.read" &&
          action.reviewContext === prior.reviewContext &&
          action.attachment
        ? { ...action, attachment: undefined, attachmentUsed: true }
        : state === "completed" &&
            ["memory.delete", "memory.correct", "memory.supersede", "memory.dispute"].includes(
              capability,
            ) &&
            action.capability.startsWith("memory.")
          ? { ...action, output: undefined, result: undefined, truncated: undefined }
          : action,
  );
}
