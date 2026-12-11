import type { UiState } from "./protocol/types";
import { providerPresentation } from "./provider-lifecycle";
import { friendlyStartupReason, hasCurrentRuntimeSnapshot, statusPresentation } from "./status";

export function SpeechStatusFields({ state }: { state: UiState }) {
  const lastKnown = hasCurrentRuntimeSnapshot(state) ? "" : " (last known)";
  const captureUnavailable = state.voiceInput?.state === "unavailable";
  const outputUnavailable = state.ttsBackend === "disabled/unavailable";
  return (
    <>
      <dt>Speech input</dt>
      <dd>
        {state.sttHealth?.status === "degraded"
          ? (state.sttHealth.reason ?? "Speech recognition degraded")
          : (state.sttStatus ??
            (captureUnavailable ? "Speech input unavailable" : "Waiting for readiness"))}
        {lastKnown}
      </dd>
      <dt>Recognition language preference</dt>
      <dd>
        {state.recognitionLanguage === "auto"
          ? "Automatic language detection"
          : state.recognitionLanguage === "es"
            ? "Spanish (configured)"
            : state.recognitionLanguage === "en"
              ? "English (configured)"
              : (state.recognitionLanguage ?? "Waiting for readiness")}
        {lastKnown}
      </dd>
      <dt>Microphone</dt>
      <dd>
        {captureUnavailable
          ? "Capture unavailable"
          : state.voiceInputHealth?.status === "degraded"
            ? (state.voiceInputHealth.reason ?? "Capture degraded")
            : state.microphoneEnabled
              ? "Capture preference enabled"
              : "Muted"}
        {lastKnown}
      </dd>
      <dt>Spoken output</dt>
      <dd>
        {outputUnavailable
          ? "Spoken replies unavailable"
          : state.ttsBackend
            ? `${state.ttsBackend}${state.ttsOutputEnabled ? "" : " · spoken replies off"}`
            : "Waiting for readiness"}
        {lastKnown}
      </dd>
      {state.synthesisHealth?.status === "degraded" && (
        <>
          <dt>Speech synthesis</dt>
          <dd>
            {state.synthesisHealth.reason}
            {lastKnown}
          </dd>
        </>
      )}
      {state.playbackHealth?.status === "degraded" && (
        <>
          <dt>Audio playback</dt>
          <dd>
            {state.playbackHealth.reason}
            {lastKnown}
          </dd>
        </>
      )}
      <dt>Last selected voice</dt>
      <dd>
        {state.ttsSelection ?? (outputUnavailable ? "Unavailable" : "Not selected yet")}
        {lastKnown}
      </dd>
    </>
  );
}

export function RuntimeStatus({ state }: { state: UiState }) {
  const live = hasCurrentRuntimeSnapshot(state);
  const presentation = statusPresentation(state);
  const activity =
    live &&
    (state.providerDiscovery.status === "failed" ||
      state.startupLifecycle === "loading_model" ||
      state.startupLifecycle === "unloading_model")
      ? providerPresentation(state).label
      : live && state.providerDiscovery.status === "scanning"
        ? presentation.label
        : undefined;
  return (
    <details className="runtime-status">
      <summary>
        {activity ??
          (state.model
            ? `${state.provider} · ${state.model}${live ? "" : " (last known)"}`
            : (friendlyStartupReason(state.selectionReason) ?? "Local model not ready"))}
      </summary>
      <dl>
        <dt>Local model</dt>
        <dd>
          {state.model
            ? `${state.provider} · ${state.model}${live ? "" : " (last known)"}`
            : "Not ready"}
        </dd>
        <dt>Provider</dt>
        <dd>{state.provider ?? "Waiting for local provider discovery"}</dd>
        <dt>Discovery</dt>
        <dd>
          {state.providerDiscovery.reason
            ? friendlyStartupReason(state.providerDiscovery.reason)
            : state.providerDiscovery.status}
          {live ? "" : " (last known)"}
        </dd>
        {state.selectionReason && (
          <>
            <dt>Selection detail</dt>
            <dd>{state.selectionReason}</dd>
          </>
        )}
        <SpeechStatusFields state={state} />
        <dt>Privacy</dt>
        <dd>
          {state.cloudAllowed === true
            ? "Cloud use explicitly allowed"
            : state.cloudAllowed === false
              ? "Local only · no cloud fallback"
              : "Cloud policy not reported"}
        </dd>
      </dl>
      {presentation.limitations.length > 0 && (
        <p className="runtime-status__availability">{presentation.limitations.join(" ")}</p>
      )}
    </details>
  );
}
