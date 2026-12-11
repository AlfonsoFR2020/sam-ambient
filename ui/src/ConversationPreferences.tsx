import { Fragment, type RefObject, useEffect, useId, useRef, useState } from "react";
import {
  type PreferenceSuggestion,
  preferenceSuggestionLabels,
  preferenceSuggestionState,
  preferenceSuggestionValueLabel,
} from "./controls/conversation-preference-suggestion";
import type { UiState } from "./protocol/types";
import type { ProtocolClient } from "./state/client";
import {
  type ConversationValues,
  identityFields,
  identityLimits,
  type PreferenceChanges,
  type PreferenceField,
  type PreferenceView,
  personalInstructionsLimit,
  preferenceFields,
} from "./state/conversation-preferences";
import { hasCurrentRuntimeSnapshot } from "./status";

export interface PreferenceDraft {
  scope: string;
  revision: number;
  baseline: ConversationValues;
  values: ConversationValues;
}

const labels = {
  reply_language: "Reply language",
  response_style: "Response style",
  persona: "Personal instructions",
  assistant_name: "Assistant conversational name",
  preferred_address: "How Sam should address you",
};

export function ConversationPreferences({
  client,
  state,
  draft,
  suggestion,
  onDismissSuggestion,
}: {
  client: ProtocolClient;
  state: UiState;
  draft: RefObject<PreferenceDraft | null>;
  suggestion?: PreferenceSuggestion;
  onDismissSuggestion?: () => void;
}) {
  const id = useId();
  const details = useRef<HTMLDetailsElement>(null);
  const instructionsInput = useRef<HTMLTextAreaElement>(null);
  const loadButton = useRef<HTMLButtonElement>(null);
  const returnFromReset = useRef(false);
  const [loaded, setLoaded] = useState<{ scope: string; view: PreferenceView }>();
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const ready = hasCurrentRuntimeSnapshot(state);
  const voiceRefreshBusy = Boolean(state.generationId || state.playbackGenerationId);
  const scope = `${state.conversation?.runtimeId ?? ""}:${state.sessionId ?? ""}`;
  const view = ready && loaded?.scope === scope ? loaded.view : undefined;
  useEffect(() => {
    if (pending || !returnFromReset.current) return;
    returnFromReset.current = false;
    (instructionsInput.current ?? loadButton.current)?.focus();
  }, [pending]);
  useEffect(() => {
    if (suggestion && details.current) details.current.open = true;
  }, [suggestion]);
  useEffect(() => {
    if (!ready) setLoaded(undefined);
  }, [ready]);
  const [edits, setEdits] = useState(() => (draft.current?.scope === scope ? draft.current : null));
  const current = edits?.scope === scope ? edits : null;
  const values = current?.values ?? view?.effective;
  const editable = (field: PreferenceField) =>
    ready &&
    Boolean(view?.persistent) &&
    (view?.sources[field] === "default" || view?.sources[field] === "saved");
  const changes: PreferenceChanges = {};
  if (current) {
    for (const field of preferenceFields) {
      if (editable(field) && current.values[field] !== current.baseline[field])
        changes[field] = current.values[field];
    }
  }
  const staleDraft = Boolean(current && view && current.revision !== view.revision);
  const changedFields = Object.keys(changes).length;
  const proposal = suggestion ? preferenceSuggestionLabels(suggestion.field) : undefined;
  const proposalStatus =
    view && suggestion ? preferenceSuggestionState(view, suggestion) : undefined;

  function edit(field: PreferenceField, value: string) {
    if (!view || !editable(field)) return;
    const next = {
      scope,
      revision: current?.revision ?? view.revision,
      baseline: current?.baseline ?? view.effective,
      values: { ...(current?.values ?? view.effective), [field]: value },
    };
    const unchanged = preferenceFields.every((name) => next.values[name] === next.baseline[name]);
    draft.current = unchanged && !staleDraft ? null : next;
    setEdits(draft.current);
    setMessage("");
  }

  async function request(update?: PreferenceChanges, refreshVoices = false) {
    if (!ready || pending || (update && !view)) return;
    setPending(true);
    setMessage("");
    try {
      const result = await client.conversationPreferences(
        update && view ? { expectedRevision: view.revision, changes: update } : undefined,
        refreshVoices,
      );
      setLoaded({ scope, view: result });
      if (update) {
        if (draft.current === current) draft.current = null;
        setEdits(null);
        setMessage("Saved for the next response. No restart required.");
      }
    } catch (error) {
      // A failed inventory refresh leaves the last confirmed settings in place.
      if (!refreshVoices) setLoaded(undefined);
      setMessage(error instanceof Error ? error.message : "Preferences could not be confirmed.");
    } finally {
      setPending(false);
    }
  }

  const personaLength = [...(values?.persona ?? "")].length;
  const personaTooLong = personaLength > personalInstructionsLimit;
  const identityTooLong = identityFields.some(
    (field) => [...(values?.[field] ?? "")].length > identityLimits[field],
  );
  const languageValid =
    /^(?:auto|[a-z]{2,3}(?:[-_][a-z]{4})?(?:[-_](?:[a-z]{2}|[0-9]{3}))?)$/i.test(
      values?.reply_language ?? "",
    );
  const resets: PreferenceChanges = {};
  for (const field of preferenceFields) if (view?.sources[field] === "saved") resets[field] = null;
  return (
    <details ref={details} className="controls__conversation-preferences">
      <summary>Reply language, speech voice and persona</summary>
      <p>
        Settings supplied at startup are read-only here. Change them at their source and restart
        Sam.
      </p>
      <p>
        Last synthesis language: {state.speechLanguage?.requested ?? "Unknown"} · Detected answer
        language: {state.speechLanguage?.detected ?? "Not reported"}
        <br />
        Last selected voice: {state.ttsSelection ?? "Not reported"}
      </p>
      <button
        ref={loadButton}
        type="button"
        disabled={!ready || pending}
        onClick={() => void request()}
      >
        {view ? "Refresh preferences" : "Load preferences"}
      </button>
      {ready && suggestion && proposal && (
        <div>
          <p>
            Suggested {proposal.display} from your draft:{" "}
            {preferenceSuggestionValueLabel(suggestion.value)}.
          </p>
          {view && (
            <p>
              Current effective value:{" "}
              {preferenceSuggestionValueLabel(view.effective[suggestion.field])} ·{" "}
              {view.sources[suggestion.field]}.
            </p>
          )}
          <button
            type="button"
            disabled={pending || staleDraft || proposalStatus !== "available"}
            onClick={() => edit(suggestion.field, suggestion.value)}
          >
            Prepare {proposal.prepare} change
          </button>
          {onDismissSuggestion && (
            <button type="button" onClick={onDismissSuggestion}>
              Dismiss suggestion
            </button>
          )}
          <small>
            {proposalStatus === "available"
              ? "Preparing only stages an edit. Save preferences to apply it to future responses."
              : proposalStatus === "override"
                ? "This value is controlled by startup configuration. Change it at its source."
                : proposalStatus === "already_effective"
                  ? "This value is already effective."
                  : proposalStatus === "read_only"
                    ? "Preference storage is unavailable."
                    : "Load preferences to review whether this field can be edited."}
          </small>
        </div>
      )}
      {view && values && ready && (
        <fieldset disabled={pending}>
          <legend>Conversation preferences</legend>
          <label htmlFor={`${id}-language`}>Reply language</label>
          <input
            id={`${id}-language`}
            list={`${id}-locales`}
            value={values.reply_language}
            maxLength={32}
            readOnly={!editable("reply_language")}
            aria-describedby={`${id}-language-source`}
            onChange={(event) => edit("reply_language", event.currentTarget.value)}
          />
          <datalist id={`${id}-locales`}>
            <option value="auto">Automatic</option>
            <option value="en">English</option>
            <option value="en-GB">English (UK)</option>
            <option value="en-US">English (US)</option>
            <option value="es">Spanish</option>
            <option value="es-ES">Castilian Spanish (Spain)</option>
            <option value="es-MX">Spanish (Mexico)</option>
          </datalist>
          <small id={`${id}-language-source`}>
            Effective: {view.effective.reply_language} · {view.sources.reply_language}
          </small>
          <label htmlFor={`${id}-speech-voice`}>Preferred speech voice</label>
          <select
            id={`${id}-speech-voice`}
            value={values.speech_voice}
            disabled={!editable("speech_voice") || view.voiceChoices.status !== "available"}
            aria-describedby={`${id}-speech-voice-help`}
            onChange={(event) => edit("speech_voice", event.currentTarget.value)}
          >
            <option value="default">Automatic local voice</option>
            {values.speech_voice !== "default" &&
              !view.voiceChoices.voices.some((voice) => voice.id === values.speech_voice) && (
                <option value={values.speech_voice} disabled>
                  {values.speech_voice} (not in current list)
                </option>
              )}
            {view.voiceChoices.voices.map((voice) => (
              <option key={voice.id} value={voice.id}>
                {voice.id} · {voice.locale}
              </option>
            ))}
          </select>
          {view.voiceChoices.status !== "unavailable" && (
            <button
              type="button"
              disabled={voiceRefreshBusy}
              aria-describedby={`${id}-speech-voice-help`}
              onClick={() => void request(undefined, true)}
            >
              Refresh local voices
            </button>
          )}
          <small id={`${id}-speech-voice-help`}>
            {view.voiceChoices.status === "awaiting_inventory"
              ? "Check the local voice list while Sam is idle."
              : view.voiceChoices.status === "stale"
                ? "These are the last confirmed choices. Refresh the list while idle to change the preferred voice."
                : view.voiceChoices.status === "failed"
                  ? view.voiceChoices.issue === "runtime"
                    ? "The local speech runtime could not be loaded."
                    : view.voiceChoices.issue === "initialization"
                      ? "The local speech synthesizer could not initialize."
                      : "The local voice list could not be read."
                  : view.voiceChoices.status === "unavailable"
                    ? "This speech backend does not report selectable voices. Typed conversation remains available."
                    : "Sam can choose another installed voice to match the reply language. This does not change the recognition language."}{" "}
            Source: {view.sources.speech_voice}.
            {voiceRefreshBusy &&
              view.voiceChoices.status !== "unavailable" &&
              " Voice refresh is available after the current response finishes."}
          </small>
          <label htmlFor={`${id}-style`}>Response style</label>
          <select
            id={`${id}-style`}
            value={values.response_style}
            disabled={!editable("response_style")}
            aria-describedby={`${id}-style-source`}
            onChange={(event) => edit("response_style", event.currentTarget.value)}
          >
            <option value="standard">Standard</option>
            <option value="concise">Concise</option>
            <option value="detailed">Detailed</option>
          </select>
          <small id={`${id}-style-source`}>
            Effective: {view.effective.response_style} · {view.sources.response_style}
          </small>
          <label htmlFor={`${id}-tone`}>Conversational tone</label>
          <select
            id={`${id}-tone`}
            value={values.tone}
            disabled={!editable("tone")}
            aria-describedby={`${id}-tone-source`}
            onChange={(event) => edit("tone", event.currentTarget.value)}
          >
            <option value="neutral">Neutral</option>
            <option value="warm">Warm</option>
            <option value="direct">Direct</option>
            <option value="calm">Calm</option>
          </select>
          <small id={`${id}-tone-source`}>
            Effective: {view.effective.tone} · {view.sources.tone}
          </small>
          {view.identityAvailable &&
            identityFields.map((field) => {
              const fallback = field === "assistant_name" ? "Sam" : "No preferred address";
              const limit = identityLimits[field];
              const tooLong = [...values[field]].length > limit;
              return (
                <Fragment key={field}>
                  <label htmlFor={`${id}-${field}`}>{labels[field]}</label>
                  <input
                    id={`${id}-${field}`}
                    type="text"
                    value={values[field]}
                    readOnly={!editable(field)}
                    aria-describedby={`${id}-${field}-help`}
                    aria-invalid={tooLong || undefined}
                    onChange={(event) => edit(field, event.currentTarget.value)}
                  />
                  <small id={`${id}-${field}-help`}>
                    Effective: {view.effective[field] || fallback} · {view.sources[field]}. Blank
                    uses the default. {limit} characters maximum. Shared only with local models.
                  </small>
                </Fragment>
              );
            })}
          <label htmlFor={`${id}-persona`}>{labels.persona}</label>
          <small id={`${id}-persona-help`}>
            Set your usual style, terminology, interests or level of detail. Saved instructions
            apply to the next response from a local model. They cannot grant permissions, change
            Memory settings or send data elsewhere.
          </small>
          <textarea
            ref={instructionsInput}
            id={`${id}-persona`}
            rows={4}
            maxLength={personalInstructionsLimit * 2}
            value={values.persona}
            readOnly={!editable("persona")}
            aria-describedby={`${id}-persona-help ${id}-persona-source`}
            aria-invalid={personaTooLong || undefined}
            onChange={(event) => edit("persona", event.currentTarget.value)}
          />
          <small id={`${id}-persona-source`}>
            {personaLength}/{personalInstructionsLimit} characters · {view.sources.persona}
            {!editable("persona") && " · Read-only"}
          </small>
          {current && current.values.persona !== view.effective.persona && (
            <details>
              <summary>Instructions currently in effect</summary>
              <p className="personal-instructions__effective">
                {view.effective.persona || "No instructions"}
              </p>
            </details>
          )}
          {view.sources.persona === "saved" && (
            <button
              type="button"
              disabled={Boolean(current) || !editable("persona")}
              onClick={() => {
                returnFromReset.current = true;
                void request({ persona: null });
              }}
            >
              Reset personal instructions only
            </button>
          )}
          {!view.persistent && <p>Storage is unavailable. The current values are read-only.</p>}
          {staleDraft && (
            <p>
              Saved settings changed. Review the effective values and discard your old draft before
              editing again.
            </p>
          )}
          <div className="conversation-preference-actions">
            <button
              type="button"
              disabled={
                staleDraft || !changedFields || personaTooLong || identityTooLong || !languageValid
              }
              onClick={() => void request(changes)}
            >
              Save preferences
            </button>
            <button
              type="button"
              disabled={!current}
              onClick={() => {
                draft.current = null;
                setEdits(null);
                setMessage("Edits discarded. Showing saved preferences.");
              }}
            >
              Discard edits
            </button>
          </div>
          <button
            type="button"
            disabled={Boolean(current) || !Object.keys(resets).length || !view.persistent}
            onClick={() => void request(resets)}
          >
            Clear saved overrides
          </button>
        </fieldset>
      )}
      <output aria-live="polite">
        {pending
          ? "Waiting for confirmation…"
          : message ||
            (view && changedFields && !staleDraft
              ? "Unsaved edits. Save preferences to apply them."
              : "")}
      </output>
    </details>
  );
}
