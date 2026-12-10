/** biome-ignore-all lint/a11y/noNoninteractiveTabindex: The conversation history must be keyboard-scrollable. */
import {
  type ButtonHTMLAttributes,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { createPortal } from "react-dom";
import { AgencyConsole } from "./agency/Console";
import { type AgencyAction, WORKSPACE_MAX_ATTACHMENTS } from "./agency/state";
import { AmbientScene } from "./ambient/AmbientScene";
import { toAmbientVisualModel } from "./ambient/model";
import { ConnectionProfiles } from "./ConnectionProfiles";
import { ConversationControls } from "./ConversationControls";
import { ConversationPreferences, type PreferenceDraft } from "./ConversationPreferences";
import { CopyText } from "./components/CopyText";
import { WorkspacePanelHeader, WorkspacePlacement } from "./components/WorkspaceTool";
import {
  conversationPreferenceFromDraft,
  preferenceSuggestionLabels,
} from "./controls/conversation-preference-suggestion";
import { exitCleanupSummary } from "./controls/exit";
import { changeDocumentFullscreen } from "./controls/fullscreen";
import {
  applyLocalPreference,
  audioControlUnavailable,
  type ControlAction,
  commandForAction,
  configuredVisualBudget,
  DEFAULT_VISUAL_PREFERENCES,
  isGainCommitKey,
  shouldOfferSpeechInputRetry,
} from "./controls/model";
import { bindPushToTalk, PushToTalkKeyboard, pttLabel } from "./controls/push-to-talk";
import { DemoTransport } from "./demo/scenarios";
import { MessageContent } from "./MessageContent";
import { MemoryManager } from "./memory/Manager";
import { isNativeShell, nativeShellRuntime } from "./native/runtime";
import { ProviderStatus } from "./ProviderStatus";
import type { UiState } from "./protocol/types";
import { providerPresentation, rescanOutcome } from "./provider-lifecycle";
import { QuitDialog, ShutdownStatus } from "./QuitDialog";
import { RuntimeStatus, SpeechStatusFields } from "./RuntimeStatus";
import { SavedHistory } from "./SavedHistory";
import { ProtocolClient } from "./state/client";
import { historyPage, typedRequestBlockReason } from "./state/conversations";
import {
  committedDraftText,
  composerNeedsReview,
  draftRecoveryNotice,
  isRepeatedPendingDraft,
  type SubmittedDraft,
} from "./state/draft";
import { hasCurrentRuntimeSnapshot, startupCardVisible, statusPresentation } from "./status";
import { placeTooltip, type TooltipPlacement, tooltipDismissesOnKey } from "./tooltip";
import { BrowserEventTransport } from "./transport/browser";
import { type NativeEventSource, TauriLocalTransport } from "./transport/tauri";
import { browserScheduler, type ProtocolTransport } from "./transport/transport";
import { WebSocketTransport } from "./transport/websocket";
import { type LivingPreview, supportsLiftedAtmosphere } from "./visual-engine/living-preview";
import { resolveVisualEngineSettings } from "./visual-engine/settings";
import {
  DEFAULT_LIVING_PREVIEW_TUNING,
  DEFAULT_VISUAL_ENGINE_SETTINGS,
  type VisualEngineSettings,
} from "./visual-engine/types";

declare global {
  interface Window {
    __SAM_NATIVE_EVENT_SOURCE__?: NativeEventSource;
  }
}

const CONTROL_OUTCOME_NOTICE =
  "Control outcome not confirmed. Check current status before repeating.";
export const showSeparateNotice = (startupVisible: boolean, inlineRecovery: boolean): boolean =>
  !startupVisible && !inlineRecovery;

const chooseTransport = (): ProtocolTransport => {
  if (window.__SAM_NATIVE_EVENT_SOURCE__) {
    return new TauriLocalTransport(window.__SAM_NATIVE_EVENT_SOURCE__);
  }
  const queryMode = new URLSearchParams(window.location.search).get("transport");
  const mode = queryMode ?? import.meta.env.VITE_SAM_TRANSPORT ?? "core";
  if (mode === "core") return new WebSocketTransport();
  if (mode === "browser") return new BrowserEventTransport();
  return new DemoTransport(browserScheduler);
};

export function Transcript({
  state,
  focusRequest = 0,
  onRead,
  onClose,
  onDismiss,
  visible = true,
  panelId,
}: {
  state: UiState;
  focusRequest?: number;
  visible?: boolean;
  panelId?: string;
  onRead?: (id: string, direction: "latest" | "older" | "newer") => void;
  onClose?: () => void;
  onDismiss?: () => void;
}) {
  const region = useRef<HTMLElement>(null);
  const followNewest = useRef(true);
  const readingPosition = useRef(0);
  const pageNavigation = useRef(false);
  const inspectingSaved = Boolean(state.historyRead && onRead && onClose);
  const [pageEnd, setPageEnd] = useState<{ session?: string; end: number } | null>(null);
  const page = historyPage(
    state.transcript,
    pageEnd?.session === state.sessionId ? pageEnd?.end : undefined,
  );
  useLayoutEffect(() => {
    followNewest.current = true;
    readingPosition.current = 0;
    pageNavigation.current = false;
    setPageEnd(null);
    if (region.current) {
      region.current.dataset.sessionId = state.sessionId ?? "";
      region.current.scrollTop = region.current.scrollHeight;
    }
  }, [state.sessionId]);
  useLayoutEffect(() => {
    if (visible && focusRequest > 0) region.current?.focus({ preventScroll: true });
  }, [focusRequest, visible]);
  useLayoutEffect(() => {
    if (visible && !inspectingSaved && region.current && !followNewest.current)
      region.current.scrollTop = readingPosition.current;
  }, [visible, inspectingSaved]);
  useLayoutEffect(() => {
    const node = region.current;
    if (!visible || !node) return;
    if (pageNavigation.current) {
      node.scrollTop = 0;
      readingPosition.current = 0;
      pageNavigation.current = false;
    } else if (followNewest.current) {
      node.scrollTop = node.scrollHeight;
    }
  });
  if (state.historyRead && onRead && onClose)
    return (
      <SavedHistory
        state={state}
        read={onRead}
        close={onClose}
        dismiss={onDismiss}
        focusRequest={focusRequest}
        visible={visible}
        panelId={panelId}
      />
    );
  const activeAnswerSaved = state.transcript.some(
    (entry) =>
      entry.role === "assistant" &&
      !entry.uncommitted &&
      ((state.turnId && entry.turnId === state.turnId) ||
        (state.generationId && entry.generationId === state.generationId)),
  );
  const responseInProgress =
    state.connection === "connected" &&
    !activeAnswerSaved &&
    (state.generationId || state.provisionalTranscript?.role === "assistant");
  return (
    <section
      ref={region}
      className="transcript"
      id={panelId}
      hidden={!visible}
      data-empty={state.transcript.length === 0 || undefined}
      aria-label="Conversation history"
      aria-live="polite"
      tabIndex={0}
      onScroll={(event) => {
        if (!visible) return;
        const node = event.currentTarget;
        readingPosition.current = node.scrollTop;
        const nearBottom = node.scrollHeight - node.scrollTop - node.clientHeight < 36;
        followNewest.current = pageEnd === null && nearBottom;
        if (!nearBottom && pageEnd === null)
          setPageEnd({ session: state.sessionId, end: page.end });
      }}
    >
      {onDismiss ? (
        <WorkspacePanelHeader
          title="Conversation history"
          closeLabel="Close History"
          onClose={onDismiss}
        />
      ) : (
        <h2 className="transcript__heading">Conversation history</h2>
      )}
      {(state.transcript.length > 50 || pageEnd !== null) && (
        <nav className="transcript__navigation" aria-label="History pages">
          <button
            type="button"
            disabled={page.start === 0}
            onClick={() => {
              followNewest.current = false;
              pageNavigation.current = true;
              setPageEnd({ session: state.sessionId, end: page.start });
              region.current?.focus({ preventScroll: true });
            }}
          >
            Earlier messages
          </button>
          <button
            type="button"
            disabled={page.end === state.transcript.length}
            onClick={() => {
              pageNavigation.current = true;
              setPageEnd({
                session: state.sessionId,
                end: Math.min(state.transcript.length, page.end + 50),
              });
              region.current?.focus({ preventScroll: true });
            }}
          >
            Newer messages
          </button>
        </nav>
      )}

      {state.transcript.length > 50 && (
        <output>
          Showing {page.start + 1}–{page.end} of {state.transcript.length} received messages.
        </output>
      )}
      {!state.transcript.length && (
        <output>
          {responseInProgress
            ? "Saved messages will appear here after commitment."
            : state.conversation
              ? `No committed messages in this conversation. ${state.model ? "Completed turns will appear here." : "Choose a ready local model to start a conversation."}`
              : state.connection === "offline"
                ? "History is unavailable while disconnected. Reconnect to inspect the current conversation."
                : "Waiting for the current conversation history snapshot."}
        </output>
      )}
      {state.connection !== "connected" && state.conversation && (
        <p className="transcript__delivery">
          Last received history. Reconnect for current status; nothing is resent automatically.
        </p>
      )}
      {responseInProgress && (
        <p className="transcript__delivery">Response in progress · not saved yet.</p>
      )}
      {onRead &&
        state.conversation?.historyReadable &&
        (state.conversation.historyLimited ||
          state.transcript.some((entry) => !entry.uncommitted)) && (
          <button
            type="button"
            disabled={state.connection !== "connected"}
            onClick={() => onRead(state.sessionId ?? "", "latest")}
          >
            {state.conversation.historyLimited
              ? "Inspect older saved history"
              : "Inspect saved history"}
          </button>
        )}
      {state.conversation?.historyLimited && (
        <p className="transcript__delivery">
          Recent history window only. Older retained text is not fetched automatically.
        </p>
      )}
      {page.entries.map((entry) => (
        <article
          className={`transcript__line transcript__line--${entry.role}`}
          data-interrupted={entry.interrupted || undefined}
          key={entry.id}
        >
          <div className="transcript__meta">
            <span>{entry.role === "assistant" ? "Sam" : "You"}</span>
            {entry.uncommitted && (
              <small className="transcript__delivery">Uncommitted response · not saved</small>
            )}
            {entry.deliveryStatus && (
              <small className="transcript__delivery">
                {entry.deliveryStatus === "stopped"
                  ? "Saved text · speech stopped"
                  : entry.deliveryStatus === "failed"
                    ? "Saved text · speech failed"
                    : "Saved text · speech outcome unknown after disconnect"}
              </small>
            )}
            {entry.role === "assistant" && entry.interrupted && !entry.deliveryStatus && (
              <small className="transcript__delivery">Response or delivery interrupted</small>
            )}
            {entry.recovered && (
              <small className="transcript__delivery">Saved text · delivery not restored</small>
            )}
            {entry.truncated && <small className="transcript__delivery">Display excerpt</small>}
          </div>
          {entry.role === "assistant" ? (
            <MessageContent text={entry.text} />
          ) : (
            <p className="transcript__content transcript__content--user">{entry.text}</p>
          )}
          {entry.role === "assistant" && !entry.uncommitted && entry.text && (
            <CopyText
              text={entry.text}
              label={entry.truncated ? "Copy excerpt" : "Copy response"}
            />
          )}
        </article>
      ))}
      {pageEnd !== null && state.transcript.length > 0 && (
        <div className="transcript__return">
          {page.end < state.transcript.length && <output>Newer messages available.</output>}
          <button
            type="button"
            onClick={() => {
              followNewest.current = true;
              pageNavigation.current = false;
              setPageEnd(null);
              region.current?.focus({ preventScroll: true });
              if (region.current) region.current.scrollTop = region.current.scrollHeight;
            }}
          >
            Latest messages
          </button>
        </div>
      )}
    </section>
  );
}

const editableTarget = (target: EventTarget | null): boolean =>
  target instanceof HTMLInputElement ||
  target instanceof HTMLSelectElement ||
  target instanceof HTMLTextAreaElement ||
  (target instanceof HTMLElement && target.isContentEditable);

interface ShortcutInput {
  key: string;
  ctrlKey: boolean;
  altKey?: boolean;
  shiftKey: boolean;
  metaKey: boolean;
  isComposing?: boolean;
  defaultPrevented?: boolean;
}

export type ShortcutIntent =
  | "close_surface"
  | "quit"
  | "reload_interface"
  | "microphone"
  | "emergency_stop"
  | "diagnostics";

export function shortcutIntent(input: ShortcutInput, editing: boolean): ShortcutIntent | null {
  const key = input.key.toLowerCase();
  if (input.ctrlKey && input.altKey && key === "v")
    return editing || input.isComposing || input.defaultPrevented ? null : "diagnostics";
  if (key === "escape") return input.isComposing || input.defaultPrevented ? null : "close_surface";
  if (input.ctrlKey && input.shiftKey && key === "x") return "emergency_stop";
  if (input.ctrlKey && !input.shiftKey && !input.metaKey && key === "q") return "quit";
  if (input.ctrlKey && !input.altKey && !input.shiftKey && !input.metaKey && key === "r")
    return input.isComposing || input.defaultPrevented ? null : "reload_interface";
  if (editing) return null;
  if (input.ctrlKey && !input.shiftKey && !input.metaKey && key === "m") return "microphone";
  return null;
}

function windowPreference(key: string, value?: string): string | null {
  try {
    if (value !== undefined) window.sessionStorage.setItem(`sam.window.${key}`, value);
    return window.sessionStorage.getItem(`sam.window.${key}`);
  } catch {
    return null;
  }
}

function VisualRangeLabel({ label, value }: { label: string; value: number }) {
  return (
    <span>
      {label}
      <small className="visual-range-value" aria-hidden="true">
        {Math.round(value * 100)}% · 0–100%
      </small>
    </span>
  );
}

function ControlButton({
  help,
  className,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { help: string }) {
  const helpId = useId();
  const button = useRef<HTMLButtonElement>(null);
  const tooltip = useRef<HTMLSpanElement>(null);
  const hideTimer = useRef<number | undefined>(undefined);
  const [open, setOpen] = useState(false);
  const [placement, setPlacement] = useState<TooltipPlacement>();
  const updatePlacement = useCallback(() => {
    const anchor = button.current?.getBoundingClientRect();
    const popup = tooltip.current?.getBoundingClientRect();
    if (!anchor || !popup) return;
    setPlacement(
      placeTooltip(anchor, popup, { height: window.innerHeight, width: window.innerWidth }),
    );
  }, []);
  const cancelHide = useCallback(() => window.clearTimeout(hideTimer.current), []);
  const showTooltip = useCallback(() => {
    cancelHide();
    updatePlacement();
    setOpen(true);
  }, [cancelHide, updatePlacement]);

  const hideAfterPointerLeaves = () => {
    cancelHide();
    if (button.current?.matches(":focus-visible")) return;
    // Let the pointer cross the gap between the control and the help popup.
    hideTimer.current = window.setTimeout(() => setOpen(false), 180);
  };

  useEffect(() => cancelHide, [cancelHide]);

  useEffect(() => {
    const anchor = button.current;
    if (!open || !anchor) return;
    const dismissOnEscape = (event: KeyboardEvent) => {
      if (!tooltipDismissesOnKey(event, Boolean(document.fullscreenElement))) return;
      event.preventDefault();
      cancelHide();
      setOpen(false);
    };
    const frame = window.requestAnimationFrame(updatePlacement);
    const observer = new IntersectionObserver(([entry]) => {
      if (entry && !entry.isIntersecting) setOpen(false);
    });
    observer.observe(anchor);
    document.addEventListener("keydown", dismissOnEscape);
    window.addEventListener("resize", updatePlacement);
    window.addEventListener("scroll", updatePlacement, true);
    return () => {
      window.cancelAnimationFrame(frame);
      observer.disconnect();
      document.removeEventListener("keydown", dismissOnEscape);
      window.removeEventListener("resize", updatePlacement);
      window.removeEventListener("scroll", updatePlacement, true);
    };
  }, [cancelHide, open, updatePlacement]);

  const description = (
    <span
      className="control-tooltip"
      data-open={open || undefined}
      data-positioned={placement ? true : undefined}
      id={helpId}
      role="tooltip"
      ref={tooltip}
      onPointerEnter={cancelHide}
      onPointerLeave={hideAfterPointerLeaves}
      style={
        placement
          ? {
              left: placement.left,
              maxHeight: placement.maxHeight,
              maxWidth: placement.maxWidth,
              top: placement.top,
            }
          : undefined
      }
    >
      {help}
    </span>
  );

  return (
    <fieldset
      className="control-with-help"
      onMouseEnter={() => {
        if (props.disabled) showTooltip();
      }}
      onMouseLeave={() => {
        if (props.disabled) hideAfterPointerLeaves();
      }}
    >
      <button
        {...props}
        ref={button}
        className={className}
        type={props.type ?? "button"}
        aria-describedby={[props["aria-describedby"], helpId].filter(Boolean).join(" ")}
        onBlur={(event) => {
          props.onBlur?.(event);
          cancelHide();
          setOpen(false);
        }}
        onFocus={(event) => {
          props.onFocus?.(event);
          showTooltip();
        }}
        onMouseEnter={(event) => {
          props.onMouseEnter?.(event);
          showTooltip();
        }}
        onMouseLeave={(event) => {
          props.onMouseLeave?.(event);
          hideAfterPointerLeaves();
        }}
      />
      {typeof document === "undefined" ? description : createPortal(description, document.body)}
    </fieldset>
  );
}

export function StartupCard({
  state,
  commandError,
  dismissed = false,
  embedded = false,
  chooseModel = false,
  onDismiss = () => undefined,
  onRestart = () => undefined,
  applyAction = () => undefined,
}: {
  state: UiState;
  commandError?: string;
  dismissed?: boolean;
  embedded?: boolean;
  chooseModel?: boolean;
  onDismiss?: () => void;
  onRestart?: () => void;
  applyAction?: (action: ControlAction) => string | undefined;
}) {
  const providerSelectId = useId();
  const modelSelectId = useId();
  const presentation = statusPresentation(state);
  const providers = state.providerCatalog;
  const allChoices = providers.flatMap((provider) =>
    [...new Set([...provider.models, ...provider.installedModels])].map((model) => ({
      provider: provider.id,
      model,
      availability: provider.models.includes(model)
        ? provider.id === "openai-compatible"
          ? "Advertised · load state unknown"
          : "Loaded"
        : "Installed",
      current: provider.id === state.provider && model === state.model,
      recommended:
        provider.id === state.pendingProvider && model === state.pendingModel && !state.model,
    })),
  );
  const [providerChoice, setProviderChoice] = useState("auto");
  const activeProviderChoice =
    providerChoice === "auto" || providers.some((provider) => provider.id === providerChoice)
      ? providerChoice
      : "auto";
  const choices = allChoices.filter(
    (item) => activeProviderChoice === "auto" || item.provider === activeProviderChoice,
  );
  const [choice, setChoice] = useState("");
  const desiredChoice = `${state.desiredProvider}\t${state.desiredModel}`;
  const validChoice = choices.some((item) => `${item.provider}\t${item.model}` === choice)
    ? choice
    : choices.some((item) => `${item.provider}\t${item.model}` === desiredChoice)
      ? desiredChoice
      : "";
  const [remember, setRemember] = useState(true);
  const [expanded, setExpanded] = useState(false);
  const [rescanRequestId, setRescanRequestId] = useState<string>();
  const lifecycle = providerPresentation(state);
  const rescanNotice = rescanOutcome(state.providerDiscovery, rescanRequestId);
  const showModelPicker =
    ((!state.model || chooseModel) &&
      allChoices.length > 0 &&
      state.startupLifecycle !== "loading_model" &&
      state.providerDiscovery.status !== "scanning") ||
    state.startupLifecycle === "waiting_for_model_choice";
  const detailsOpen = embedded || expanded || showModelPicker || lifecycle.phase === "failed";
  const visible = embedded || chooseModel || (!dismissed && state.startupLifecycle !== "dismissed");
  const busy =
    ["THINKING", "SPEAKING"].includes(state.conversationalState) ||
    Boolean(state.pendingUserMessageId);
  const live = hasCurrentRuntimeSnapshot(state);
  if (!visible || state.applicationStopped) return null;
  const technicalReason =
    commandError ?? state.protocolError ?? state.diagnosticReason ?? state.selectionReason;
  const displayedReason = commandError ? CONTROL_OUTCOME_NOTICE : presentation.notice;
  const speechFact = (value: string): string =>
    live || value === "Awaiting status" ? value : `${value} (last known)`;
  const facts = [
    {
      label: "Sam core",
      value:
        state.connection === "connected"
          ? "Connected"
          : state.connection === "offline"
            ? "Disconnected"
            : "Connecting",
    },
    {
      label: "Provider",
      value:
        (state.provider && !live ? `${state.provider} (last known)` : state.provider) ??
        (state.connection !== "connected"
          ? "Waiting"
          : state.providerCatalog.length === 1
            ? `${state.providerCatalog[0]?.id} (no model selected)`
            : "Checking"),
    },
    {
      label: "Model",
      value:
        (state.model && !live ? `${state.model} (last known)` : state.model) ??
        (state.startupLifecycle === "loading_model"
          ? `Loading ${state.pendingModel ?? "local model"}`
          : state.startupLifecycle === "waiting_for_model_choice"
            ? "Choose a model"
            : "Not ready"),
    },
    {
      label: "Speech input",
      value: speechFact(
        state.sttStatus
          ? /\bready\b/i.test(state.sttStatus) &&
            !/\b(not|unavailable|failed|missing|disabled)\b/i.test(state.sttStatus) &&
            state.sttHealth?.status !== "degraded" &&
            state.voiceInputHealth?.status !== "degraded"
            ? "Available"
            : "Unavailable"
          : "Awaiting status",
      ),
    },
    {
      label: "Spoken output",
      value: speechFact(
        state.ttsBackend
          ? /unavailable|disabled|missing|failed/i.test(state.ttsBackend)
            ? "Unavailable"
            : "Available"
          : "Awaiting status",
      ),
    },
  ];
  return (
    <aside
      className={`startup-card${embedded ? " startup-card--embedded" : ""}`}
      data-expanded={detailsOpen}
      aria-label={embedded ? "Local model setup and recovery" : "Sam startup"}
    >
      {!embedded && (
        <button
          className="startup-card__close"
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss startup information"
          title="Hide this startup panel. Sam's readiness does not change."
        >
          ×
        </button>
      )}
      <div className="startup-card__identity" aria-hidden="true">
        S
      </div>
      <div>
        {embedded ? <h3>{state.samName ?? "Sam"}</h3> : <h1>{state.samName ?? "Sam"}</h1>}
        <p className="startup-card__summary">{lifecycle.label}</p>
      </div>
      {!embedded && (
        <button
          className="startup-card__toggle"
          type="button"
          aria-expanded={detailsOpen}
          onClick={() => setExpanded(!expanded)}
        >
          {detailsOpen ? "Startup details" : "Details and model controls"}
        </button>
      )}
      <div className="startup-card__body" hidden={!detailsOpen}>
        {embedded && (
          <p>
            {!live
              ? "Reconnect to Sam before checking local models. Your draft stays here."
              : state.providerDiscovery.status === "scanning"
                ? `${lifecycle.label}. Waiting for confirmed readiness; your draft stays here.`
                : state.providerDiscovery.status === "failed"
                  ? "Discovery could not confirm the requested change. Check the local service, then rescan or choose an available model."
                  : !allChoices.length
                    ? providers.some((p) => p.running)
                      ? "No conversational models were reported. Install a suitable model in your local provider, then rescan."
                      : "Open your local model service and make a conversational model available, then rescan. Sam will not download one here."
                    : "Choose an available local model below. Selection is not readiness; wait for confirmation before sending."}
          </p>
        )}
        {state.samVersion && (
          <small className="startup-card__version">Version {state.samVersion}</small>
        )}
        {state.samAuthor && <small className="startup-card__author">{state.samAuthor}</small>}
        <dl className="startup-card__facts">
          {facts.map((fact) => (
            <div key={fact.label}>
              <dt>{fact.label}</dt>
              <dd>{fact.value}</dd>
            </div>
          ))}
        </dl>
        {displayedReason && <p>{displayedReason}</p>}
        {technicalReason && (
          <details className="startup-card__details">
            <summary>Technical details</summary>
            <small>{technicalReason}</small>
          </details>
        )}
        {showModelPicker && (
          <div className="startup-card__choice">
            <label htmlFor={providerSelectId}>Provider</label>
            <select
              id={providerSelectId}
              value={activeProviderChoice}
              onChange={(event) => {
                setProviderChoice(event.target.value);
                setChoice("");
              }}
            >
              <option value="auto">Automatic / recommended</option>
              {providers.map((provider) => (
                <option
                  key={provider.id}
                  value={provider.id}
                  disabled={!provider.models.length && !provider.installedModels.length}
                >
                  {provider.id} ·{" "}
                  {provider.running
                    ? "Available"
                    : provider.installedModels.length
                      ? "Installed"
                      : "Unavailable"}
                </option>
              ))}
            </select>
            <small>
              Automatic uses an explicit or last-used valid model, or the sole local model.
            </small>
            <label htmlFor={modelSelectId}>Conversational model</label>
            <select
              id={modelSelectId}
              value={validChoice}
              onChange={(event) => setChoice(event.target.value)}
            >
              <option value="">Choose a conversational model…</option>
              {choices.map((item) => (
                <option
                  key={`${item.provider}:${item.model}`}
                  value={`${item.provider}\t${item.model}`}
                >
                  {item.provider} · {item.model} ·{" "}
                  {item.current
                    ? "Current"
                    : item.recommended
                      ? "Last used / recommended"
                      : item.availability}
                </option>
              ))}
            </select>
            <label>
              <input
                type="checkbox"
                checked={remember}
                onChange={(event) => setRemember(event.target.checked)}
              />
              Remember this choice
            </label>
          </div>
        )}
        <div className="startup-card__actions">
          <button
            type="button"
            disabled={
              !live ||
              busy ||
              (state.providerDiscovery.status === "scanning" && !state.providerDiscovery.retrying)
            }
            title={
              state.providerDiscovery.status === "scanning" && !state.providerDiscovery.retrying
                ? "Wait for the current model operation to finish before rescanning."
                : "Check local services and models again when Sam is connected."
            }
            onClick={() => {
              setExpanded(true);
              setRescanRequestId(applyAction({ type: "providers.rescan" }));
            }}
          >
            {state.providerDiscovery.status === "scanning" && !state.providerDiscovery.retrying
              ? "Checking local models…"
              : state.startupLifecycle === "blocked"
                ? "Retry / Rescan"
                : "Rescan"}
          </button>
          {showModelPicker && validChoice && (
            <button
              type="button"
              disabled={!live || busy || state.providerDiscovery.status === "scanning"}
              onClick={() => {
                const [provider, model] = validChoice.split("\t");
                if (provider && model)
                  applyAction({ type: "model.select", provider, model, remember });
              }}
            >
              Load selected model
            </button>
          )}
          {!embedded && (
            <button type="button" onClick={onDismiss}>
              {state.model ? "Continue" : "Continue in available mode"}
            </button>
          )}
          {rescanNotice && <output aria-live="polite">{rescanNotice}</output>}
          {state.startupLifecycle === "blocked" && (
            <button type="button" onClick={onRestart}>
              Restart Sam
            </button>
          )}
        </div>
        {!state.model && !embedded && (
          <small className="startup-card__dismiss-note">
            Hiding this panel does not make a conversational model ready.
          </small>
        )}
      </div>
    </aside>
  );
}

const TOOL_STATUS_LABELS: Readonly<Record<string, string>> = {
  "tool.requested": "requested",
  "tool.authorizing": "checking access",
  "tool.approval_requested": "needs approval",
  "tool.started": "running",
  "tool.completed": "completed",
  "tool.failed": "failed",
  "tool.cancelled": "cancelled",
  "tool.denied": "denied",
};

function ToolActivity({
  state,
  applyAction,
}: {
  state: UiState;
  applyAction: (action: ControlAction) => void;
}) {
  const activity = state.latestToolActivity;
  const approval = state.pendingToolApproval;
  if (!activity && !approval) return null;
  const pending = state.pendingCommandIds.length > 0;
  return (
    <aside className="tool-activity" aria-live="polite">
      {activity && (
        <p>
          <span>Capability</span>
          <strong>{activity.toolId}</strong>
          <small>{TOOL_STATUS_LABELS[activity.eventType] ?? activity.eventType}</small>
          {activity.detail && <em>{activity.detail}</em>}
        </p>
      )}
      {approval && (
        <div className="tool-approval">
          <p>{approval.description}</p>
          {approval.riskClass && <small>{approval.riskClass}</small>}
          {approval.details && (
            <details>
              <summary>Review request</summary>
              <code>{approval.details}</code>
            </details>
          )}
          <div>
            <button
              type="button"
              disabled={pending || state.connection !== "connected"}
              onClick={() => applyAction({ type: "tool.approve", toolCallId: approval.toolCallId })}
            >
              Allow
            </button>
            <button
              type="button"
              disabled={pending || state.connection !== "connected"}
              onClick={() => applyAction({ type: "tool.deny", toolCallId: approval.toolCallId })}
            >
              Deny
            </button>
          </div>
        </div>
      )}
    </aside>
  );
}

export default function App() {
  const controlsId = useId();
  const historyId = `${controlsId}-history`;
  const controlsButton = useRef<HTMLButtonElement>(null);
  const requestField = useRef<HTMLInputElement>(null);
  const transport = useMemo(chooseTransport, []);
  const client = useMemo(() => new ProtocolClient(transport, browserScheduler), [transport]);
  const ptt = useMemo(
    () => new PushToTalkKeyboard(client.getSnapshot, (command) => client.sendControl(command)),
    [client],
  );
  const pttBlocked = useRef(false);
  const state = useSyncExternalStore(client.subscribe, client.getSnapshot);
  const stateRef = useRef(state);
  const [preferences, setPreferences] = useState(() => ({
    ...DEFAULT_VISUAL_PREFERENCES,
  }));
  const [visualSettings, setVisualSettings] = useState<VisualEngineSettings>(
    DEFAULT_VISUAL_ENGINE_SETTINGS,
  );
  const pendingVisualSave = useRef<string | null>(null);
  const [audioSettings, setAudioSettings] = useState({ inputGain: 1, outputGain: 1 });
  const lifecycleSettings = state.lifecycleSettings ?? {
    modelOnExit: "keep" as const,
    providerOnExit: "keep" as const,
  };
  const [controlsOpen, setControlsOpen] = useState(false);
  const [stage, setStage] = useState<HTMLDivElement | null>(null);
  const historyButton = useRef<HTMLButtonElement>(null);

  const [workspaceSurface, setWorkspaceSurface] = useState<"memory" | "console" | null>(null);
  const [controlsTab, setControlsTab] = useState<"conversation" | "appearance" | "system">(
    "conversation",
  );
  const [livingPreview, setLivingPreview] = useState<LivingPreview>(() => {
    const saved = windowPreference("living-preview");
    return saved === "thin-peels" ||
      saved === "lifted-mist" ||
      saved === "rooted-films" ||
      saved === "seamed-films" ||
      saved === "suspended-films"
      ? saved
      : "reference";
  });
  const [fullscreen, setFullscreen] = useState(false);
  const [fullscreenError, setFullscreenError] = useState("");
  const fullscreenRequest = useRef(false);
  useEffect(() => {
    const update = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", update);
    update();
    return () => document.removeEventListener("fullscreenchange", update);
  }, []);
  const [previewTuning, setPreviewTuning] = useState(DEFAULT_LIVING_PREVIEW_TUNING);
  const [strongSurfaceFlow, setStrongSurfaceFlow] = useState(false);
  const [strongerParticles, setStrongerParticles] = useState(false);
  const ambientSettings = useMemo(
    () => ({
      ...visualSettings,
      strongSurfaceFlow,
      strongerParticles,
      ...(livingPreview === "reference" ? {} : { previewTuning }),
    }),
    [livingPreview, visualSettings, previewTuning, strongSurfaceFlow, strongerParticles],
  );
  const [visualDiagnosticsOpen, setVisualDiagnosticsOpen] = useState(false);
  const historyOpen =
    preferences.transcriptVisible && !controlsOpen && !workspaceSurface && !visualDiagnosticsOpen;
  const dismissHistory = useCallback(() => {
    setPreferences((current) => ({ ...current, transcriptVisible: false }));
    historyButton.current?.focus();
  }, []);

  const diagnosticsReturnFocus = useRef<HTMLElement | null>(null);
  const closeDiagnostics = useCallback(() => {
    setVisualDiagnosticsOpen(false);
    const trigger = diagnosticsReturnFocus.current;
    (trigger?.isConnected ? trigger : controlsButton.current)?.focus();
  }, []);
  const [controlEvent, setControlEvent] = useState({ id: 0, message: "" });
  const [quitConfirmation, setQuitConfirmation] = useState(false);
  const [restartConfirmation, setRestartConfirmation] = useState(false);
  const [startupDismissed, setStartupDismissed] = useState(
    () => windowPreference("startup-dismissed") === "yes",
  );
  const [returningWindow] = useState(() => windowPreference("startup-seen") === "yes");
  const dismissStartup = useCallback(() => {
    windowPreference("startup-dismissed", "yes");
    setStartupDismissed(true);
  }, []);
  const [modelPickerRequested, setModelPickerRequested] = useState(false);
  const [quitRequested, setQuitRequested] = useState(false);
  const [commandError, setCommandError] = useState<string>();
  const [textRequest, setTextRequest] = useState("");
  const [workspaceAttachments, setWorkspaceAttachments] = useState<
    {
      id: string;
      reviewContext: string;
      attachment: NonNullable<AgencyAction["attachment"]>;
    }[]
  >([]);
  const workspaceSelectionCurrent = workspaceAttachments.every(
    (result) =>
      result.reviewContext &&
      result.reviewContext === client.getAgencyReviewContext() &&
      result.attachment?.model === state.model &&
      result.attachment?.provider === state.provider,
  );
  const [preferenceReview, setPreferenceReview] = useState<{ draft: string; scope: string }>();
  const [composerSession, setComposerSession] = useState<string | undefined>();
  const reviewDraft = composerNeedsReview(state.sessionId, composerSession, textRequest);
  const preferenceScope = `${state.conversation?.runtimeId ?? ""}:${state.sessionId ?? ""}`;
  const suggestion = reviewDraft ? undefined : conversationPreferenceFromDraft(textRequest);
  const replyReady = hasCurrentRuntimeSnapshot(state);
  const reviewedSuggestion =
    replyReady &&
    preferenceReview?.scope === preferenceScope &&
    preferenceReview.draft === textRequest
      ? suggestion
      : undefined;
  useEffect(() => {
    if (!replyReady) setPreferenceReview(undefined);
  }, [replyReady]);
  const [historyFocusRequest, setHistoryFocusRequest] = useState(0);
  const submittedDraft = useRef<SubmittedDraft | null>(null);
  const preferenceDraft = useRef<PreferenceDraft | null>(null);
  const sendReason = typedRequestBlockReason(state, reviewDraft);
  const duplicatePendingDraft = isRepeatedPendingDraft(state, submittedDraft.current, textRequest);
  const draftNotice = draftRecoveryNotice(state, submittedDraft.current, textRequest);
  useEffect(() => {
    const held = submittedDraft.current;
    if (held && committedDraftText(state, held, held.raw) !== undefined) {
      setTextRequest((current) => committedDraftText(state, held, current) ?? current);
      if (held.workspaceResultIds?.length) {
        setWorkspaceAttachments((items) =>
          items.filter((item) => !held.workspaceResultIds?.includes(item.id)),
        );
      }
      submittedDraft.current = null;
    }
  }, [state]);
  const [presentedLabel, setPresentedLabel] = useState("Starting Sam");
  const visual = toAmbientVisualModel(state, visualSettings.intensity);
  const runtimeStatus = statusPresentation(state);
  const startupVisible = startupCardVisible(
    state,
    returningWindow,
    startupDismissed,
    modelPickerRequested,
  );
  const inlineModelSetup =
    controlsOpen &&
    controlsTab === "conversation" &&
    (!state.model ||
      state.providerDiscovery.status === "failed" ||
      state.providerDiscovery.status === "scanning");
  const startupOverlay =
    startupVisible &&
    !inlineModelSetup &&
    !workspaceSurface &&
    (!controlsOpen || modelPickerRequested);
  stateRef.current = state;
  pttBlocked.current =
    quitConfirmation || restartConfirmation || visualDiagnosticsOpen || Boolean(workspaceSurface);

  useEffect(() => {
    client.start();
    return () => {
      ptt.cancel();
      client.stop();
    };
  }, [client, ptt]);

  useEffect(() => bindPushToTalk(ptt, window, document, () => pttBlocked.current), [ptt]);
  useEffect(() => client.subscribe(() => ptt.update()), [client, ptt]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: Each presentation-context change revokes the key independently of the core snapshot.
  useEffect(() => {
    ptt.cancel();
  }, [
    ptt,
    controlsOpen,
    controlsTab,
    workspaceSurface,
    visualDiagnosticsOpen,
    quitConfirmation,
    restartConfirmation,
  ]);

  useEffect(() => {
    const pending = pendingVisualSave.current;
    if (pending && state.connection === "connected" && state.pendingCommandIds.includes(pending))
      return;
    pendingVisualSave.current = null;
    const retirePreview = Boolean(
      pending || state.protocolError || state.connection !== "connected",
    );
    if (state.visualSettings) setVisualSettings(resolveVisualEngineSettings(state.visualSettings));
    else if (retirePreview) setVisualSettings(resolveVisualEngineSettings());
  }, [state.visualSettings, state.protocolError, state.connection, state.pendingCommandIds]);

  useEffect(() => {
    const retirePreview = Boolean(state.protocolError || state.connection !== "connected");
    if (state.audioSettings) setAudioSettings(state.audioSettings);
    else if (retirePreview) setAudioSettings({ inputGain: 1, outputGain: 1 });
  }, [state.audioSettings, state.protocolError, state.connection]);

  useEffect(() => {
    const next = runtimeStatus.label ?? visual.label;
    if (next === presentedLabel) return;
    const urgent = next === "Needs attention" || next === "Offline" || next === "Stopped";
    const timeout = window.setTimeout(() => setPresentedLabel(next), urgent ? 0 : 180);
    return () => window.clearTimeout(timeout);
  }, [presentedLabel, runtimeStatus.label, visual.label]);

  useEffect(() => {
    if (state.startupLifecycle !== "ready_transition" || !replyReady || modelPickerRequested)
      return;
    if (state.providerDiscovery.status === "failed") return;
    windowPreference("startup-seen", "yes");
    const timeout = window.setTimeout(() => setStartupDismissed(true), 900);
    return () => window.clearTimeout(timeout);
  }, [state.startupLifecycle, state.providerDiscovery.status, replyReady, modelPickerRequested]);

  useEffect(() => {
    if (
      quitRequested &&
      !state.applicationStopped &&
      !state.pendingShutdownId &&
      state.protocolError
    )
      setQuitRequested(false);
  }, [quitRequested, state.applicationStopped, state.pendingShutdownId, state.protocolError]);

  useEffect(() => {
    if (!isNativeShell()) return;
    let active = true;
    let unlisten: (() => void) | undefined;
    void nativeShellRuntime
      .onCloseRequested(() => setQuitConfirmation(true))
      .then((dispose) => {
        if (active) unlisten = dispose;
        else dispose();
      })
      .catch(() => setCommandError("Native close coordination is unavailable."));
    return () => {
      active = false;
      unlisten?.();
    };
  }, []);

  useEffect(() => {
    if (state.applicationStopped && isNativeShell()) {
      void nativeShellRuntime
        .closeAfterShutdown()
        .catch(() => setCommandError("Sam stopped, but its native window could not close."));
    }
  }, [state.applicationStopped]);

  const applyAction = useCallback(
    (action: ControlAction) => {
      ptt.cancel();
      if (action.type !== "visual_settings.set")
        setControlEvent((prior) => ({
          id: prior.id + 1,
          message:
            action.type === "audio_settings.set"
              ? `control audio gain in/out ${action.inputGain} / ${action.outputGain}`
              : `control ${action.type}`,
        }));
      const command = commandForAction(action, stateRef.current);
      if (command) {
        setCommandError(undefined);
        void client.sendControl(command).catch((error: unknown) => {
          if (action.type === "application.quit") setQuitRequested(false);
          setCommandError(error instanceof Error ? error.message : "Control command failed");
        });
      } else {
        setPreferences((current) => applyLocalPreference(current, action));
      }
      return command?.command_id;
    },
    [client, ptt],
  );

  const toggleFullscreen = useCallback(async (exitOnly = false) => {
    if (fullscreenRequest.current) return;
    fullscreenRequest.current = true;
    setFullscreenError("");
    try {
      setFullscreenError((await changeDocumentFullscreen(document, exitOnly)) ?? "");
    } finally {
      fullscreenRequest.current = false;
    }
  }, []);

  const persistVisual = useCallback(
    (patch: Partial<VisualEngineSettings>) => {
      const next = resolveVisualEngineSettings({ ...visualSettings, ...patch });
      setVisualSettings(next);
      pendingVisualSave.current =
        applyAction({ type: "visual_settings.set", settings: next }) ?? null;
    },
    [applyAction, visualSettings],
  );
  const persistAudio = useCallback(() => {
    if (audioControlUnavailable(stateRef.current)) return;
    applyAction({ type: "audio_settings.set", ...audioSettings });
  }, [applyAction, audioSettings]);

  const quitSam = useCallback(() => {
    if (stateRef.current.connection !== "connected") return;
    setQuitConfirmation(true);
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const editing = editableTarget(event.target);
      const intent = shortcutIntent(event, editing);
      if (intent === "diagnostics") {
        event.preventDefault();
        if (visualDiagnosticsOpen) {
          closeDiagnostics();
        } else {
          diagnosticsReturnFocus.current =
            document.activeElement instanceof HTMLElement ? document.activeElement : null;
          setVisualDiagnosticsOpen(true);
          setControlsOpen(false);
          setWorkspaceSurface(null);
        }
        return;
      }
      if (intent === "close_surface") {
        if (document.fullscreenElement) {
          event.preventDefault();
          void toggleFullscreen(true);
          return;
        }
        if (quitConfirmation) setQuitConfirmation(false);
        else if (restartConfirmation) setRestartConfirmation(false);
        else if (visualDiagnosticsOpen) {
          closeDiagnostics();
        } else if (workspaceSurface) {
          document
            .querySelector<HTMLButtonElement>('.workspace-tools button[aria-expanded="true"]')
            ?.focus();
          setWorkspaceSurface(null);
        } else if (controlsOpen) {
          setControlsOpen(false);
          controlsButton.current?.focus();
        } else if (historyOpen) {
          dismissHistory();
        } else if (!startupDismissed) {
          setStartupDismissed(true);
          setModelPickerRequested(false);
        }
      } else if (intent === "quit") {
        event.preventDefault();
        quitSam();
      } else if (intent === "reload_interface") {
        event.preventDefault();
        window.location.reload();
      } else if (intent === "microphone") {
        event.preventDefault();
        applyAction({ type: "microphone.set", enabled: !stateRef.current.microphoneEnabled });
      } else if (intent === "emergency_stop") {
        event.preventDefault();
        applyAction({ type: "emergency_stop" });
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    applyAction,
    closeDiagnostics,
    dismissHistory,
    controlsOpen,
    historyOpen,
    quitConfirmation,
    quitSam,
    restartConfirmation,
    startupDismissed,
    toggleFullscreen,
    visualDiagnosticsOpen,
    workspaceSurface,
  ]);

  const pending = state.pendingCommandIds.length > 0;
  const audioUnavailable = audioControlUnavailable(state);
  return (
    <main
      className="sam-shell"
      data-controls-open={controlsOpen || undefined}
      data-desktop-layout
      data-reduced-motion={visualSettings.reducedMotion === "on" || undefined}
    >
      {startupOverlay && (
        <StartupCard
          state={state}
          commandError={commandError}
          dismissed={startupDismissed}
          chooseModel={modelPickerRequested}
          onDismiss={() => {
            dismissStartup();
            setModelPickerRequested(false);
          }}
          onRestart={() => setRestartConfirmation(true)}
          applyAction={(action) => {
            if (action.type === "model.select") setModelPickerRequested(false);
            setStartupDismissed(false);
            return applyAction(action);
          }}
        />
      )}
      <div className="desktop-status">
        <header className="status">
          <span
            className="status__mark"
            aria-hidden="true"
            data-connected={
              state.connection === "connected" &&
              !!state.sessionId &&
              state.providerDiscovery.status !== "stale"
            }
          />
          <strong>Sam</strong>
          {(state.applicationStopped ||
            !["Microphone muted", "Model ready"].includes(presentedLabel)) && (
            <span>
              {state.applicationStopped ? "Stopped · you can close this window" : presentedLabel}
            </span>
          )}
          {!state.capabilityAuthorityActive && (
            <small className="status__authority" title={state.capabilityAuthorityReason}>
              capabilities disabled
            </small>
          )}
          {state.updateActivity && (
            <small className="status__update" title={state.updateActivity.error}>
              {state.updateActivity.componentId} · {state.updateActivity.state.toLowerCase()}
            </small>
          )}
          {(!(startupOverlay || inlineModelSetup) ||
            providerPresentation(state).phase !== "failed") && <ProviderStatus state={state} />}
          {state.voiceInput?.mode === "push_to_talk" && (
            <output className="status__ptt" aria-live="polite" aria-atomic="true">
              {pttLabel(state)}
            </output>
          )}
        </header>
        {showSeparateNotice(startupOverlay, inlineModelSetup) &&
          !quitRequested &&
          !state.applicationStopped &&
          (commandError || runtimeStatus.notice) && (
            <output className="status-notice">
              {commandError ? CONTROL_OUTCOME_NOTICE : runtimeStatus.notice}
            </output>
          )}
      </div>
      <QuitDialog
        open={quitConfirmation && !state.applicationStopped && !quitRequested}
        exitSummary={exitCleanupSummary(state, lifecycleSettings)}
        onCancel={() => setQuitConfirmation(false)}
        onConfirm={() => {
          setQuitConfirmation(false);
          setQuitRequested(true);
          setControlsOpen(false);
          applyAction({ type: "application.quit" });
        }}
      />
      <QuitDialog
        mode="restart"
        open={restartConfirmation && !state.applicationStopped}
        onCancel={() => setRestartConfirmation(false)}
        onConfirm={() => {
          setRestartConfirmation(false);
          setStartupDismissed(false);
          setControlsOpen(false);
          applyAction({ type: "application.restart" });
        }}
      />
      {(quitRequested || state.applicationStopped) && (
        <ShutdownStatus stopped={state.applicationStopped === true} />
      )}
      <div className="desktop-stage" ref={setStage}>
        {!quitRequested && (
          <AmbientScene
            key={livingPreview}
            preview={livingPreview}
            model={visual}
            state={state}
            settings={ambientSettings}
            diagnosticsOpen={visualDiagnosticsOpen}
            commandError={commandError}
            controlEvent={controlEvent}
            onCloseDiagnostics={closeDiagnostics}
          />
        )}
        <Transcript
          state={state}
          visible={historyOpen && !quitRequested && !state.applicationStopped}
          panelId={historyId}
          focusRequest={historyFocusRequest}
          onDismiss={dismissHistory}
          onRead={(id, direction) => {
            void client.inspectHistory(id, direction);
            setHistoryFocusRequest((v) => v + 1);
          }}
          onClose={() => {
            client.closeHistory();
            setHistoryFocusRequest((v) => v + 1);
          }}
        />
        <ToolActivity state={state} applyAction={applyAction} />
      </div>
      <section className="conversation-strip" aria-label="Conversation actions">
        <form
          className="controls__request"
          onSubmit={(event) => {
            event.preventDefault();
            const text = textRequest.trim();
            const current = client.getSnapshot();
            if (
              !text ||
              typedRequestBlockReason(
                current,
                composerNeedsReview(current.sessionId, composerSession, textRequest),
              ) ||
              isRepeatedPendingDraft(current, submittedDraft.current, textRequest) ||
              !workspaceSelectionCurrent
            )
              return;
            const workspaceResultIds = workspaceAttachments.map((result) => result.id);
            const commandId = applyAction({
              type: "user_message.submit",
              text,
              workspaceResultIds,
            });
            if (commandId) {
              setPreferences((current) => ({ ...current, transcriptVisible: true }));
              setControlsOpen(false);
              setWorkspaceSurface(null);
              setVisualDiagnosticsOpen(false);
              submittedDraft.current = {
                commandId,
                sessionId: current.sessionId,
                raw: textRequest,
                workspaceResultIds,
              };
            }
          }}
        >
          <label htmlFor={`${controlsId}-request`}>Text request</label>
          <div>
            <input
              ref={requestField}
              id={`${controlsId}-request`}
              type="text"
              title="Type a request for the selected conversational model."
              value={textRequest}
              aria-describedby={`${controlsId}-request-help`}
              maxLength={4000}
              placeholder="Ask Sam…"
              onChange={(event) => {
                if (!textRequest) setComposerSession(state.sessionId);
                setPreferenceReview(undefined);
                setTextRequest(event.currentTarget.value);
              }}
              onKeyDown={(event) => {
                if (
                  event.key === "Enter" &&
                  (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229)
                )
                  event.preventDefault();
              }}
            />
            <button
              type="submit"
              title={sendReason ?? "Send this text request to Sam."}
              aria-describedby={`${controlsId}-request-help`}
              disabled={
                !textRequest.trim() ||
                Boolean(sendReason) ||
                duplicatePendingDraft ||
                !workspaceSelectionCurrent
              }
            >
              Send
            </button>
            {suggestion && replyReady && (
              <button
                type="button"
                onClick={() => {
                  setPreferenceReview({ draft: textRequest, scope: preferenceScope });
                  setControlsTab("conversation");
                  setControlsOpen(true);
                  setWorkspaceSurface(null);
                  setVisualDiagnosticsOpen(false);
                }}
              >
                Review as {preferenceSuggestionLabels(suggestion.field).review} preference
              </button>
            )}
          </div>
          {workspaceAttachments.length > 0 && (
            <div>
              <output>
                {workspaceSelectionCurrent
                  ? `Next request includes an observed excerpt from each selected result for ${state.provider} / ${state.model}. ${workspaceAttachments.length > 1 ? "Up to 320 characters per excerpt within a shared 4 KiB budget." : "Up to 1,024 characters."}`
                  : "A selected workspace excerpt retired. Remove it or read the file again."}
              </output>
              <p>These excerpts are used once. Sam omits this turn from later automatic context.</p>
              <ul aria-label="Selected workspace observations">
                {workspaceAttachments.map((result) => (
                  <li key={result.id}>
                    <code>{result.attachment.path}</code> · line {result.attachment.startLine}
                    <button
                      type="button"
                      aria-label={`Remove workspace excerpt from ${result.attachment.path} at line ${result.attachment.startLine}`}
                      onClick={() => {
                        setWorkspaceAttachments((items) =>
                          items.filter((item) => item.id !== result.id),
                        );
                        requestField.current?.focus();
                      }}
                    >
                      Remove
                    </button>
                  </li>
                ))}
              </ul>
              {workspaceAttachments.length > 1 && (
                <button
                  type="button"
                  onClick={() => {
                    setWorkspaceAttachments([]);
                    requestField.current?.focus();
                  }}
                >
                  Remove all workspace excerpts
                </button>
              )}
            </div>
          )}
        </form>
        <div className="conversation-strip__voice">
          <ControlButton
            help={
              state.voiceInput?.mode === "push_to_talk"
                ? "Permit speech input; PTT still requires holding F8. Separate from spoken replies. Ctrl+M."
                : "Enable or pause microphone capture and speech recognition. Separate from spoken replies. Ctrl+M."
            }
            disabled={state.connection !== "connected"}
            onClick={() =>
              applyAction({ type: "microphone.set", enabled: !state.microphoneEnabled })
            }
            aria-keyshortcuts="Control+M"
            aria-pressed={state.connection === "connected" ? state.microphoneEnabled : undefined}
          >
            Microphone{" "}
            {state.connection !== "connected"
              ? "status unavailable"
              : state.microphoneEnabled
                ? state.voiceInput?.mode === "push_to_talk"
                  ? "enabled"
                  : "on"
                : "muted"}
          </ControlButton>
          <ControlButton
            help="Stop the current spoken response without shutting down Sam."
            disabled={
              state.connection !== "connected" ||
              !["SPEAKING", "INTERRUPTION_CANDIDATE", "RECOVERING"].includes(
                state.conversationalState,
              )
            }
            onClick={() => applyAction({ type: "stop_speaking" })}
          >
            Stop speaking
          </ControlButton>
        </div>
        <p id={`${controlsId}-request-help`} className="controls__description" aria-live="polite">
          {draftNotice ??
            sendReason ??
            (state.startupLifecycle === "loading_model"
              ? `Typed requests still use ${state.provider ?? "current provider"} · ${state.model}; model selection is pending.`
              : !state.capabilityAuthorityActive
                ? "Tools and Memory actions are disabled; typed conversation remains available."
                : "Ready for typed requests.")}
        </p>
        {reviewDraft && (
          <div className="controls__draft-review">
            <p>Conversation changed. Your mounted draft has not been sent here.</p>
            <button type="button" onClick={() => setComposerSession(state.sessionId)}>
              Use draft in current conversation
            </button>
          </div>
        )}
        {textRequest.length > 0 && (
          <button
            type="button"
            className="conversation-strip__clear"
            title="Clear only composer text; already submitted work is not cancelled."
            onClick={() => {
              setTextRequest("");
              setComposerSession(state.sessionId);
              setPreferenceReview(undefined);
              submittedDraft.current = null;
            }}
          >
            Clear draft
          </button>
        )}
      </section>
      <nav className="desktop-toolbar" aria-label="Desktop panels">
        <button
          ref={historyButton}
          className="history-reveal"
          type="button"
          aria-controls={historyId}
          aria-expanded={historyOpen}
          onClick={() => {
            if (!historyOpen) {
              setControlsOpen(false);
              setWorkspaceSurface(null);
              setVisualDiagnosticsOpen(false);
              setHistoryFocusRequest((value) => value + 1);
            }
            setPreferences((current) => ({ ...current, transcriptVisible: !historyOpen }));
          }}
        >
          History
        </button>
        <section className="workspace-tools" aria-label="Workspace tools">
          <AgencyConsole
            client={client}
            runtime={state}
            onToggleAttachment={(action) => {
              const { id, attachment, reviewContext } = action;
              if (attachment && reviewContext && reviewContext === client.getAgencyReviewContext())
                setWorkspaceAttachments((items) =>
                  items.some((item) => item.id === id)
                    ? items.filter((item) => item.id !== id)
                    : items.length < WORKSPACE_MAX_ATTACHMENTS
                      ? [...items, { id, attachment, reviewContext }]
                      : items,
                );
            }}
            selectedAttachments={workspaceAttachments.map((item) => item.id)}
            onConsumeAttachments={(ids) =>
              setWorkspaceAttachments((items) => items.filter((item) => !ids.includes(item.id)))
            }
            connected={state.connection === "connected" && state.capabilityAuthorityActive}
            blockedReason={
              state.connection === "connected"
                ? "Workspace capabilities are currently unavailable. Ordinary conversation remains separate."
                : undefined
            }
            panelHost={stage}
            open={workspaceSurface === "console"}
            onOpenChange={(open) => {
              setWorkspaceSurface(open ? "console" : null);
              if (open) {
                setControlsOpen(false);
                setVisualDiagnosticsOpen(false);
              }
            }}
          />
          <MemoryManager
            client={client}
            connected={state.connection === "connected" && state.capabilityAuthorityActive}
            blockedReason={
              state.connection === "connected"
                ? "Workspace capabilities are currently unavailable. Ordinary conversation remains separate."
                : undefined
            }
            panelHost={stage}
            open={workspaceSurface === "memory"}
            onOpenChange={(open) => {
              setWorkspaceSurface(open ? "memory" : null);
              if (open) {
                setControlsOpen(false);
                setVisualDiagnosticsOpen(false);
              }
            }}
          />
        </section>
        <button
          className="quit-reveal"
          type="button"
          onClick={quitSam}
          disabled={state.connection !== "connected" || quitRequested || state.applicationStopped}
          aria-keyshortcuts="Control+Q"
          title={
            state.connection === "connected"
              ? "Quit Sam and cancel work. Closing Controls does not quit."
              : "Quit command unavailable while disconnected. To stop Sam, close its owner window."
          }
        >
          Quit <kbd>Ctrl Q</kbd>
        </button>
        <button
          className="controls-reveal"
          ref={controlsButton}
          type="button"
          aria-expanded={controlsOpen}
          aria-controls={controlsId}
          onClick={() => {
            setVisualDiagnosticsOpen(false);
            setWorkspaceSurface(null);
            setControlsOpen((open) => !open);
          }}
        >
          {controlsOpen ? "Close" : "Controls"}
        </button>
      </nav>
      {controlsOpen && (
        <WorkspacePlacement host={stage}>
          <section className="controls" id={controlsId} aria-label="Sam controls">
            <nav className="controls__tabs" aria-label="Controls categories">
              {(["conversation", "appearance", "system"] as const).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  aria-pressed={controlsTab === tab}
                  onClick={() => setControlsTab(tab)}
                >
                  {
                    {
                      conversation: "Conversation",
                      appearance: "Appearance",
                      system: "System",
                    }[tab]
                  }
                </button>
              ))}
            </nav>
            {controlsTab === "system" && <RuntimeStatus state={state} />}
            {controlsTab === "system" && (
              <section className="controls__group" aria-label="Developer diagnostics">
                <h2>Developer diagnostics</h2>
                <p className="controls__description">
                  Live core, audio and renderer status with a bounded event history.
                </p>
                <ControlButton
                  help="Open Sam status and diagnostics. Includes core, model, audio and renderer details. Ctrl+Alt+V."
                  onClick={(event) => {
                    diagnosticsReturnFocus.current = event.currentTarget;
                    setVisualDiagnosticsOpen(true);
                    setControlsOpen(false);
                  }}
                  aria-keyshortcuts="Control+Alt+V"
                >
                  Open status &amp; diagnostics
                </ControlButton>
              </section>
            )}
            {controlsTab === "conversation" && (
              <section
                className="controls__group controls__group--conversation"
                aria-labelledby={`${controlsId}-conversation`}
              >
                <h2 id={`${controlsId}-conversation`}>Conversation &amp; voice</h2>
                <ControlButton
                  help="View model selection, rescan and unload in System. Opening controls does not change your current model."
                  onClick={() => setControlsTab("system")}
                >
                  Model controls
                </ControlButton>
                <ConversationPreferences
                  key={`preferences:${state.connection}:${state.conversation?.runtimeId}:${state.sessionId}`}
                  client={client}
                  state={state}
                  draft={preferenceDraft}
                  suggestion={reviewedSuggestion}
                  onDismissSuggestion={() => setPreferenceReview(undefined)}
                />
                <ConversationControls
                  state={state}
                  act={applyAction}
                  hasDraft={textRequest.length > 0}
                  onHistorySelectionChange={() => client.closeHistory()}
                  onInspectHistory={(id) => {
                    void client.inspectHistory(id);
                    setPreferences((current) => ({ ...current, transcriptVisible: true }));
                    setControlsOpen(false);
                    setHistoryFocusRequest((v) => v + 1);
                  }}
                  onShowHistory={() => {
                    setPreferences((current) => ({ ...current, transcriptVisible: true }));
                    setControlsOpen(false);
                    setHistoryFocusRequest((current) => current + 1);
                  }}
                />
                {inlineModelSetup && (
                  <StartupCard
                    state={state}
                    commandError={commandError}
                    embedded
                    applyAction={applyAction}
                    onRestart={() => setRestartConfirmation(true)}
                  />
                )}
                <fieldset className="controls__audio-group" aria-label="Listening controls">
                  <legend>Listening</legend>
                  <label className="visual-setting">
                    <span>Voice input method</span>
                    <select
                      aria-label="Voice input method"
                      value={state.voiceInput?.mode ?? "ordinary"}
                      disabled={
                        state.connection !== "connected" ||
                        !state.voiceInput ||
                        Boolean(state.generationId || state.playbackGenerationId)
                      }
                      onChange={(event) =>
                        applyAction({
                          type: "voice_input_mode.set",
                          mode:
                            event.currentTarget.value === "push_to_talk"
                              ? "push_to_talk"
                              : "ordinary",
                        })
                      }
                    >
                      <option value="ordinary">Ordinary microphone</option>
                      <option value="push_to_talk">Keyboard push-to-talk</option>
                    </select>
                  </label>
                  {state.voiceInput?.mode === "push_to_talk" && (
                    <fieldset
                      className="controls__ptt-area"
                      tabIndex={0}
                      aria-label="Keyboard push-to-talk area"
                      aria-keyshortcuts="F8"
                    >
                      <legend>Hold F8 to talk · release to finish</legend>
                      <small>
                        Focus here or outside fields. Escape, focus loss or mute discards unfinished
                        input. Unavailable during a response; typed input remains available.
                      </small>
                    </fieldset>
                  )}
                  {shouldOfferSpeechInputRetry(state) && (
                    <ControlButton
                      help="Retry the system-default microphone and local speech-recognition stream."
                      disabled={pending || state.connection !== "connected"}
                      onClick={() => applyAction({ type: "microphone.set", enabled: true })}
                    >
                      Retry speech input
                    </ControlButton>
                  )}
                  <label
                    className="visual-setting visual-setting--language"
                    title="Automatic detection, or force English/Spanish decoding. Applies while idle; preference is saved locally."
                  >
                    <span>Recognition language</span>
                    <select
                      aria-label="Recognition language"
                      value={state.recognitionLanguage ?? ""}
                      disabled={
                        pending ||
                        state.connection !== "connected" ||
                        !["IDLE", "LISTENING", "OFFLINE", "ERROR"].includes(
                          state.conversationalState,
                        )
                      }
                      onChange={(event) =>
                        applyAction({
                          type: "recognition_language.set",
                          language: event.currentTarget.value as "auto" | "en" | "es",
                        })
                      }
                    >
                      {!state.recognitionLanguage && (
                        <option value="">Waiting for readiness</option>
                      )}
                      {state.recognitionLanguage &&
                        !["auto", "en", "es"].includes(state.recognitionLanguage) && (
                          <option value={state.recognitionLanguage}>
                            Configured: {state.recognitionLanguage}
                          </option>
                        )}
                      <option value="auto">Automatic detection</option>
                      <option value="en">English</option>
                      <option value="es">Spanish (includes Castilian Spanish)</option>
                    </select>
                    <small>
                      Applies to microphone decoding. Choose reply language and speech voice
                      separately.
                    </small>
                  </label>
                  <label
                    className="visual-setting"
                    title="Adjust Sam's captured microphone signal, not the operating-system microphone level."
                  >
                    <span>Microphone gain</span>
                    <input
                      aria-label="Microphone gain"
                      aria-describedby={`${controlsId}-audio-availability`}
                      disabled={Boolean(audioUnavailable)}
                      type="range"
                      min="0"
                      max="200"
                      value={Math.round(audioSettings.inputGain * 100)}
                      onChange={(event) => {
                        const inputGain = Number(event.currentTarget.value) / 100;
                        setAudioSettings((current) => ({ ...current, inputGain }));
                      }}
                      onPointerUp={persistAudio}
                      onKeyUp={(event) => {
                        if (isGainCommitKey(event.key)) persistAudio();
                      }}
                    />
                  </label>
                </fieldset>
                <fieldset className="controls__audio-group" aria-label="Spoken reply controls">
                  <legend>Spoken replies</legend>
                  <ControlButton
                    help="Output only: mute stops current and future spoken replies. The microphone and speech recognition have separate controls. Text answers remain visible."
                    disabled={pending || state.connection !== "connected"}
                    onClick={() =>
                      applyAction({ type: "tts_output.set", enabled: !state.ttsOutputEnabled })
                    }
                  >
                    Spoken replies {state.ttsOutputEnabled ? "on" : "muted"}
                  </ControlButton>
                  <small className="controls__voice-meaning">
                    Spoken replies control Sam’s output. Microphone controls listening. Input gain
                    changes amplitude, not interruption policy. PTT is not echo cancellation.
                  </small>
                  <label
                    className="visual-setting"
                    title="Adjust Sam's playback signal, not the operating-system master volume."
                  >
                    <span>Output volume</span>
                    <input
                      aria-label="Output volume"
                      aria-describedby={`${controlsId}-audio-availability`}
                      disabled={Boolean(audioUnavailable)}
                      type="range"
                      min="0"
                      max="200"
                      value={Math.round(audioSettings.outputGain * 100)}
                      onChange={(event) => {
                        const outputGain = Number(event.currentTarget.value) / 100;
                        setAudioSettings((current) => ({ ...current, outputGain }));
                      }}
                      onPointerUp={persistAudio}
                      onKeyUp={(event) => {
                        if (isGainCommitKey(event.key)) persistAudio();
                      }}
                    />
                  </label>
                </fieldset>
                <dl className="controls__speech-status" aria-label="Current speech status">
                  <SpeechStatusFields state={state} />
                </dl>
                <p
                  id={`${controlsId}-audio-availability`}
                  className="controls__description"
                  aria-live="polite"
                >
                  {audioUnavailable ??
                    "Gain changes preview locally until confirmed by Sam. Input gain is separate from playback volume and interruption policy."}
                </p>
              </section>
            )}
            {controlsTab === "system" && (
              <section className="controls__group" aria-labelledby={`${controlsId}-system`}>
                <h2 id={`${controlsId}-system`}>System &amp; model</h2>
                <ConnectionProfiles
                  key={`profiles:${state.connection}:${state.conversation?.runtimeId}:${state.sessionId}`}
                  client={client}
                  state={state}
                />
                <ControlButton
                  help="Choose an exact installed conversational model. Your current route stays confirmed until the core admits the change."
                  disabled={
                    pending ||
                    state.connection !== "connected" ||
                    state.providerDiscovery.status === "scanning" ||
                    Boolean(state.generationId || state.playbackGenerationId)
                  }
                  onClick={() => {
                    setModelPickerRequested(true);
                    setStartupDismissed(false);
                  }}
                >
                  Choose model
                </ControlButton>
                <ControlButton
                  help={
                    state.modelUnloadSupported
                      ? "Unload the verified owned model. The provider service stays running."
                      : "Sam cannot verify ownership of this loaded model. Manage it in the provider."
                  }
                  disabled={
                    !state.modelUnloadSupported ||
                    !state.model ||
                    state.connection !== "connected" ||
                    state.providerDiscovery.status === "scanning" ||
                    !["IDLE", "LISTENING", "OFFLINE"].includes(state.conversationalState)
                  }
                  onClick={() => {
                    if (state.provider && state.model) {
                      setStartupDismissed(false);
                      applyAction({
                        type: "model.unload",
                        provider: state.provider,
                        model: state.model,
                      });
                    }
                  }}
                >
                  Unload active model
                </ControlButton>
                <ControlButton
                  help={
                    state.providerDiscovery.status === "scanning" &&
                    !state.providerDiscovery.retrying
                      ? "Wait for the current model operation to finish before rescanning. Controls and Quit remain available."
                      : "Check again for available local AI services and models."
                  }
                  disabled={
                    state.connection !== "connected" ||
                    ((pending || state.providerDiscovery.status === "scanning") &&
                      !state.providerDiscovery.retrying)
                  }
                  onClick={() => {
                    setStartupDismissed(false);
                    applyAction({ type: "providers.rescan" });
                  }}
                >
                  Rescan providers/models
                </ControlButton>
                <ControlButton
                  help="Restart Sam's managed components. External model services are left alone."
                  disabled={state.connection !== "connected"}
                  onClick={() => setRestartConfirmation(true)}
                >
                  Restart Sam
                </ControlButton>
              </section>
            )}
            {controlsTab === "system" && (
              <section className="controls__group" aria-labelledby={`${controlsId}-safety`}>
                <h2 id={`${controlsId}-safety`}>Safety</h2>
                <ControlButton
                  className="controls__emergency"
                  help="Immediately cancel the active response, tools, queued speech and playback. Ctrl+Shift+X."
                  disabled={state.connection !== "connected"}
                  onClick={() => applyAction({ type: "emergency_stop" })}
                  aria-keyshortcuts="Control+Shift+X"
                >
                  Emergency stop
                </ControlButton>
                <ControlButton
                  className="controls__capability-revoke"
                  help="Prevent Sam from using computer-control capabilities until trusted restoration."
                  disabled={
                    pending || state.connection !== "connected" || !state.capabilityAuthorityActive
                  }
                  onClick={() => applyAction({ type: "capabilities.revoke_all" })}
                >
                  {state.capabilityAuthorityActive
                    ? "Disable all capabilities"
                    : "Capabilities disabled"}
                </ControlButton>
              </section>
            )}
            {controlsTab === "appearance" && (
              <section className="controls__group" aria-labelledby={`${controlsId}-display`}>
                <h2 id={`${controlsId}-display`}>Appearance</h2>
                <ControlButton
                  help="Enter or leave fullscreen. Escape exits fullscreen."
                  onClick={() => void toggleFullscreen()}
                  aria-pressed={fullscreen}
                >
                  {fullscreen ? "Exit fullscreen" : "Toggle fullscreen"}
                </ControlButton>
                {fullscreenError && <output aria-live="polite">{fullscreenError}</output>}
                <label className="visual-setting visual-setting--preview">
                  <span>Living Surface preview</span>
                  <select
                    value={livingPreview}
                    onChange={(event) => {
                      const preview = event.currentTarget.value as LivingPreview;
                      setLivingPreview(preview);
                      windowPreference("living-preview", preview);
                    }}
                    aria-describedby={`${controlsId}-preview-help`}
                  >
                    <option value="reference">Living Surface</option>
                    <option value="thin-peels">Thin membrane (evolving preview)</option>
                    <option value="lifted-mist">Living atmosphere (evolving preview)</option>
                    <option value="rooted-films">Rooted films (experiment)</option>
                    <option value="seamed-films">Seamed films (experiment)</option>
                    <option value="suspended-films">Suspended films (experiment)</option>
                  </select>
                </label>
                <p className="controls__description" id={`${controlsId}-preview-help`}>
                  {
                    {
                      reference: "Living Surface is the original form with rounded folds.",
                      "thin-peels":
                        "Thin membrane adds narrow, elongated films with tapering tips.",
                      "lifted-mist":
                        "Living atmosphere adds mist between the skin and raised films at High quality.",
                      "rooted-films":
                        "Rooted films tests broader curved films with one side closer to the skin. Mist needs High quality.",
                      "seamed-films":
                        "Seamed films tests a longer attachment along the skin, with the opposite edge lifting away. Mist needs High quality.",
                      "suspended-films":
                        "Suspended films rise from a short attachment and lift along both edges. Mist needs High quality.",
                    }[livingPreview]
                  }{" "}
                  The preview selection survives reload in this window. A fresh window starts with
                  Living Surface. Experimental geometry requires WebGL2.
                </p>
                {livingPreview !== "reference" && (
                  <>
                    <p className="controls__description" id={`${controlsId}-preview-reset`}>
                      These sliders reset on reload. Reset preview tuning restores their defaults
                      and keeps the selected preview.
                    </p>
                    {supportsLiftedAtmosphere(livingPreview) && (
                      <p className="controls__description" id={`${controlsId}-preview-atmosphere`}>
                        Mist is drawn only when the renderer is actually at High quality. Diffusion
                        changes its spread and has no visible effect at zero density.
                      </p>
                    )}
                    <button
                      type="button"
                      aria-describedby={`${controlsId}-preview-reset`}
                      onClick={() => setPreviewTuning(DEFAULT_LIVING_PREVIEW_TUNING)}
                    >
                      Reset preview tuning
                    </button>
                    {(
                      [
                        ["lift", "Peel lift"],
                        ["translucency", "Peel translucency"],
                        ["bulges", "Morphology strength"],
                        ...(supportsLiftedAtmosphere(livingPreview)
                          ? ([
                              ["atmosphere", "Atmosphere density"],
                              ["diffusion", "Atmosphere diffusion"],
                            ] as const)
                          : []),
                      ] as const
                    ).map(([key, label]) => (
                      <label className="visual-setting" key={key}>
                        <VisualRangeLabel label={label} value={previewTuning[key]} />
                        <input
                          aria-label={label}
                          aria-describedby={
                            key === "atmosphere" || key === "diffusion"
                              ? `${controlsId}-preview-atmosphere`
                              : undefined
                          }
                          aria-valuetext={`${Math.round(previewTuning[key] * 100)}%`}
                          type="range"
                          min={0}
                          max={1}
                          step={0.01}
                          value={previewTuning[key]}
                          onChange={(event) => {
                            const value = event.currentTarget.valueAsNumber;
                            setPreviewTuning((current) => ({ ...current, [key]: value }));
                          }}
                        />
                      </label>
                    ))}
                  </>
                )}
              </section>
            )}
            {controlsTab === "appearance" && (
              <section className="controls__group" aria-label="Device performance">
                <h2>Visual performance</h2>
                <p className="controls__description" aria-live="polite">
                  {configuredVisualBudget(visualSettings)}
                  <span> Actual rendering is reported in Diagnostics.</span>
                </p>
                <p className="controls__description">
                  Performance profile caps the detail this device uses. Quality selects detail
                  within that cap. Auto lets Sam adjust detail as rendering performance changes.
                </p>
                <label className="visual-setting">
                  <span>Performance profile</span>
                  <select
                    aria-label="Performance profile"
                    value={visualSettings.deviceProfile}
                    onChange={(event) =>
                      persistVisual({
                        deviceProfile: event.currentTarget
                          .value as VisualEngineSettings["deviceProfile"],
                      })
                    }
                    title="Sets the initial Auto detail and its cap; the governor may later lower or raise detail within that cap."
                  >
                    <option value="auto">Auto</option>
                    <option value="mobile_2020">2020 smartphone</option>
                    <option value="low_power">Low power (phone cap)</option>
                    <option value="desktop">Desktop</option>
                    <option value="high_end">High-end desktop</option>
                  </select>
                </label>
                <label className="visual-setting">
                  <span>Quality</span>
                  <select
                    aria-label="Quality"
                    value={visualSettings.quality}
                    onChange={(event) =>
                      persistVisual({
                        quality: event.currentTarget.value as VisualEngineSettings["quality"],
                      })
                    }
                    title="Controls visual detail. Auto adapts to performance."
                  >
                    <option value="auto">Auto</option>
                    <option value="low">Low</option>
                    <option value="medium">Medium</option>
                    <option value="high">High</option>
                  </select>
                </label>
              </section>
            )}
            {controlsTab === "appearance" && (
              <section className="controls__group" aria-label="Visual motion and material">
                <h2>Visual behavior</h2>
                <p className="controls__description" id={`${controlsId}-motion-and-flow`}>
                  Motion Speed changes movement and breathing. Surface Flow moves the pigment across
                  the skin. Zero Surface Flow stops pigment transport. Quality limits how many
                  particles can appear.
                </p>
                <label className="visual-setting">
                  <VisualRangeLabel label="Visual intensity" value={visualSettings.intensity} />
                  <input
                    aria-label="Visual intensity"
                    aria-valuetext={`${Math.round(visualSettings.intensity * 100)}%`}
                    title="Adjust overall Orb material intensity without changing voice or system volume."
                    type="range"
                    min="0"
                    max="100"
                    value={Math.round(visualSettings.intensity * 100)}
                    onChange={(event) =>
                      persistVisual({ intensity: Number(event.currentTarget.value) / 100 })
                    }
                  />
                </label>
                <label className="visual-setting">
                  <VisualRangeLabel label="Motion speed" value={visualSettings.motionIntensity} />
                  <input
                    aria-label="Motion speed"
                    aria-describedby={`${controlsId}-motion-and-flow`}
                    aria-valuetext={`${Math.round(visualSettings.motionIntensity * 100)}%`}
                    title="Scales autonomous rotation, peels, particles, breathing and lighting. Surface Flow separately controls material transport."
                    type="range"
                    min="0"
                    max="100"
                    value={Math.round(visualSettings.motionIntensity * 100)}
                    onChange={(event) =>
                      persistVisual({ motionIntensity: Number(event.currentTarget.value) / 100 })
                    }
                  />
                </label>
                <label className="visual-setting">
                  <VisualRangeLabel label="Surface Flow" value={visualSettings.surfaceFlow} />
                  <input
                    aria-label="Surface Flow"
                    aria-describedby={`${controlsId}-motion-and-flow`}
                    aria-valuetext={`${Math.round(visualSettings.surfaceFlow * 100)}%`}
                    title="Moves and deforms the living pigment field only. Zero pauses transport; body motion and lighting continue. Pointer hold slows this flow."
                    type="range"
                    min="0"
                    max="100"
                    value={Math.round(visualSettings.surfaceFlow * 100)}
                    onChange={(event) =>
                      persistVisual({ surfaceFlow: Number(event.currentTarget.value) / 100 })
                    }
                  />
                </label>
                <label className="visual-setting">
                  <span>Stronger pigment flow (experiment)</span>
                  <input
                    type="checkbox"
                    checked={strongSurfaceFlow}
                    aria-describedby={`${controlsId}-strong-flow`}
                    onChange={(event) => setStrongSurfaceFlow(event.currentTarget.checked)}
                  />
                </label>
                <small className="controls__description" id={`${controlsId}-strong-flow`}>
                  Moves and folds regional pigment faster on WebGL. Zero Surface Flow and reduced
                  motion still pause transport. This experiment resets on reload.
                </small>
                <label className="visual-setting">
                  <VisualRangeLabel
                    label="Audio reactivity"
                    value={visualSettings.audioReactivity}
                  />
                  <input
                    aria-label="Audio reactivity"
                    aria-valuetext={`${Math.round(visualSettings.audioReactivity * 100)}%`}
                    title="Only changes the Orb when live microphone or playback activity is present."
                    type="range"
                    min="0"
                    max="100"
                    value={Math.round(visualSettings.audioReactivity * 100)}
                    onChange={(event) =>
                      persistVisual({ audioReactivity: Number(event.currentTarget.value) / 100 })
                    }
                  />
                </label>
                <label className="visual-setting">
                  <VisualRangeLabel
                    label="Particle amount"
                    value={visualSettings.particleDensity}
                  />
                  <input
                    aria-label="Particle amount"
                    aria-valuetext={`${Math.round(visualSettings.particleDensity * 100)}%`}
                    title="Changes the visible share of the quality-tier particle budget in WebGL. The Canvas fallback has no particles."
                    type="range"
                    min="0"
                    max="100"
                    value={Math.round(visualSettings.particleDensity * 100)}
                    onChange={(event) =>
                      persistVisual({ particleDensity: Number(event.currentTarget.value) / 100 })
                    }
                  />
                </label>
                <label className="visual-setting">
                  <span>More visible particles (experiment)</span>
                  <input
                    type="checkbox"
                    checked={strongerParticles}
                    onChange={(event) => setStrongerParticles(event.currentTarget.checked)}
                    aria-describedby={`${controlsId}-particle-optics`}
                  />
                </label>
                <small className="controls__description" id={`${controlsId}-particle-optics`}>
                  High-quality WebGL makes visible particles larger and more opaque. Particle amount
                  still controls how many appear. This experiment resets on reload.
                </small>
                <label className="visual-setting">
                  <span>Reduced motion</span>
                  <select
                    aria-label="Reduced motion"
                    value={visualSettings.reducedMotion}
                    aria-describedby={`${controlsId}-motion-preference`}
                    title="Follow the operating system’s reduced-motion preference, or override it for Sam."
                    onChange={(event) =>
                      persistVisual({
                        reducedMotion: event.currentTarget
                          .value as VisualEngineSettings["reducedMotion"],
                      })
                    }
                  >
                    <option value="system">Use system reduced-motion preference</option>
                    <option value="on">On</option>
                    <option value="off">Off</option>
                  </select>
                </label>
                <small id={`${controlsId}-motion-preference`}>
                  System follows your operating system setting. On reduces automatic motion. You can
                  still drag to turn the orb, and it stops when you release it.
                </small>
              </section>
            )}
            {controlsTab === "system" && (
              <section className="controls__group" aria-labelledby={`${controlsId}-application`}>
                <h2 id={`${controlsId}-application`}>Application</h2>
                <label className="visual-setting">
                  <span>Model when Sam quits</span>
                  <select
                    value={lifecycleSettings.modelOnExit}
                    disabled={
                      state.connection !== "connected" || state.pendingCommandIds.length > 0
                    }
                    title="Automatic unload requires ownership of the exact load. LM Studio loads remain running."
                    onChange={(event) => {
                      const modelOnExit = event.currentTarget
                        .value as typeof lifecycleSettings.modelOnExit;
                      const settings = { ...lifecycleSettings, modelOnExit };
                      applyAction({ type: "lifecycle_settings.set", ...settings });
                    }}
                  >
                    <option value="keep">Keep loaded</option>
                    <option value="unload_if_sam_loaded" disabled>
                      Unload only with verified ownership (currently unavailable)
                    </option>
                  </select>
                </label>
                <label className="visual-setting">
                  <span>Local AI service when Sam quits</span>
                  <select
                    value={lifecycleSettings.providerOnExit}
                    disabled={
                      state.connection !== "connected" || state.pendingCommandIds.length > 0
                    }
                    title="Sam stops only provider processes it owns. The LM Studio service and desktop stay running."
                    onChange={(event) => {
                      const providerOnExit = event.currentTarget
                        .value as typeof lifecycleSettings.providerOnExit;
                      const settings = { ...lifecycleSettings, providerOnExit };
                      applyAction({ type: "lifecycle_settings.set", ...settings });
                    }}
                  >
                    <option value="keep">Keep running</option>
                    <option value="stop_if_sam_started">
                      Stop only with verified process ownership
                    </option>
                  </select>
                </label>
                <small>
                  These choices apply to Quit. Restart keeps local AI resources available.
                </small>
                {exitCleanupSummary(state, lifecycleSettings) && (
                  <small>{exitCleanupSummary(state, lifecycleSettings)}</small>
                )}
                <ControlButton
                  help="Reload only the Sam interface and reconnect to the running core. Models and managed components are not restarted. Ctrl+R."
                  onClick={() => window.location.reload()}
                  aria-keyshortcuts="Control+R"
                >
                  Reload interface
                </ControlButton>
                <ControlButton
                  help="Stop Sam and close its owned window where supported. Ctrl+Q."
                  disabled={state.connection !== "connected" || quitRequested}
                  onClick={quitSam}
                  aria-keyshortcuts="Control+Q"
                >
                  Quit Sam
                </ControlButton>
              </section>
            )}
            <p className="controls__hint">
              Ctrl+M microphone · Ctrl+Shift+X emergency stop · Ctrl+R reload interface · Ctrl+Q
              Quit Sam · Esc closes the current Controls or dialog surface, never Sam
            </p>
          </section>
        </WorkspacePlacement>
      )}
    </main>
  );
}
