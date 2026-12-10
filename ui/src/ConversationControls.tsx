import { useId, useState } from "react";
import type { ControlAction } from "./controls/model";
import type { UiState } from "./protocol/types";
import { conversationBlockReason } from "./state/conversations";

export function ConversationControls({
  state,
  act,
  hasDraft = false,
  onShowHistory,
  onInspectHistory,
  onHistorySelectionChange,
}: {
  state: UiState;
  act: (action: ControlAction) => void;
  hasDraft?: boolean;
  onShowHistory?: () => void;
  onInspectHistory?: (id: string) => void;
  onHistorySelectionChange?: () => void;
}) {
  const identity = useId();
  const [target, setTarget] = useState("");
  const reason = conversationBlockReason(state);
  const selectionReason =
    reason ?? (hasDraft ? "Send or clear your draft before changing conversations." : undefined);
  const retained = state.conversation?.retained ?? [];
  const policyReason =
    state.connection !== "connected"
      ? "Reconnect before changing interruption policy."
      : !state.interruptionPolicy
        ? "Waiting for the current interruption-policy snapshot."
        : state.pendingCommandIds.length
          ? "Waiting for the current control request to resolve."
          : state.microphoneEnabled
            ? "Mute input before changing interruption policy."
            : state.generationId ||
                state.playbackGenerationId ||
                ["THINKING", "SPEAKING"].includes(state.conversationalState) ||
                state.providerDiscovery.status === "scanning"
              ? "Finish the current response or model operation first."
              : undefined;
  return (
    <fieldset className="controls__sessions" aria-describedby={`${identity}-help`}>
      <legend>Conversation</legend>
      <output aria-live="polite">
        {state.sessionId
          ? state.connection === "connected"
            ? "Current conversation"
            : "Last confirmed conversation"
          : "Waiting for the current conversation…"}
      </output>
      {state.sessionId && (
        <details className="controls__conversation-details">
          <summary>Conversation details</summary>
          <dl>
            <dt>
              {state.connection === "connected"
                ? "Current conversation ID"
                : "Last confirmed conversation ID"}
            </dt>
            <dd>
              <code>{state.sessionId}</code>
            </dd>
            {target !== state.sessionId && retained.some((item) => item.id === target) && (
              <>
                <dt>Selected retained ID (not active)</dt>
                <dd>
                  <code>{target}</code>
                </dd>
              </>
            )}
          </dl>
        </details>
      )}
      <button
        type="button"
        disabled={Boolean(selectionReason)}
        onClick={() => act({ type: "conversation.new" })}
      >
        New conversation
      </button>
      <label htmlFor={`${identity}-retained`}>Retained conversations</label>
      <select
        id={`${identity}-retained`}
        value={
          target !== state.sessionId && retained.some((item) => item.id === target) ? target : ""
        }
        disabled={!state.conversation}
        onChange={(event) => {
          setTarget(event.currentTarget.value);
          onHistorySelectionChange?.();
        }}
      >
        <option value="">
          {!state.conversation
            ? "Waiting for saved conversations…"
            : retained.some((item) => item.id !== state.sessionId)
              ? "Choose a retained conversation…"
              : "No other retained conversations"}
        </option>
        {retained
          .filter((item) => item.id !== state.sessionId)
          .map((item, index) => (
            <option key={item.id} value={item.id}>
              Saved conversation {index + 1} · {item.messageCount} saved messages
              {item.updatedAtMs !== undefined
                ? ` · activity ${new Date(item.updatedAtMs).toISOString()}`
                : ""}
            </option>
          ))}
      </select>
      {onInspectHistory && (
        <button
          type="button"
          disabled={
            state.connection !== "connected" ||
            !state.conversation?.persistent ||
            !state.conversation.historyReadable ||
            !target ||
            target === state.sessionId ||
            !retained.some((v) => v.id === target)
          }
          onClick={() => onInspectHistory(target)}
        >
          Inspect selected saved conversation
        </button>
      )}
      <button
        type="button"
        disabled={
          Boolean(selectionReason) ||
          !target ||
          target === state.sessionId ||
          !retained.some((item) => item.id === target)
        }
        onClick={() => act({ type: "conversation.resume", sessionId: target })}
      >
        Resume selected conversation
      </button>
      <label htmlFor={`${identity}-launch`}>On a new Sam launch</label>
      <select
        id={`${identity}-launch`}
        value={state.conversation?.launchPolicy ?? "resume"}
        disabled={Boolean(reason)}
        onChange={(event) =>
          act({
            type: "conversation.launch_policy.set",
            policy: event.currentTarget.value as "resume" | "new",
          })
        }
      >
        <option value="resume">Resume previous conversation</option>
        <option value="new">Begin a new conversation</option>
      </select>
      <p id={`${identity}-help`}>
        {selectionReason ??
          "New keeps prior saved text. Resume keeps the selected model. Reload and core recovery reattach."}
      </p>
      {onShowHistory && (
        <button type="button" onClick={onShowHistory}>
          Inspect current history
        </button>
      )}
      <small>
        Up to 32 recent conversations and 50 recent messages per snapshot. Saved text follows the
        existing 500-message storage bound; Personal Memory is separate.
      </small>
      {Boolean(state.conversation?.incompleteTurns) && (
        <p>
          {state.conversation?.incompleteTurns} saved request(s) have no completed saved answer.
          They will not run again automatically.
        </p>
      )}
      <fieldset className="controls__interruption">
        <legend>Response interruption</legend>
        <label htmlFor={`${identity}-interruption`}>
          Interruption during responses (this Sam run)
        </label>
        <select
          id={`${identity}-interruption`}
          value={state.interruptionPolicy ?? ""}
          disabled={Boolean(policyReason)}
          aria-describedby={`${identity}-policy-help`}
          onChange={(event) =>
            act({
              type: "interruption_policy.set",
              policy: event.currentTarget.value as "standard" | "explicit_only",
            })
          }
        >
          {!state.interruptionPolicy && <option value="">Waiting for current policy</option>}
          <option value="standard">Existing recognition interruption</option>
          <option value="explicit_only">Explicit controls only during responses</option>
        </select>
        {state.microphoneEnabled && (
          <button
            type="button"
            disabled={state.connection !== "connected" || state.pendingCommandIds.length > 0}
            onClick={() => act({ type: "microphone.set", enabled: false })}
          >
            Mute input to change policy
          </button>
        )}
        <small id={`${identity}-policy-help`} aria-live="polite">
          {policyReason && <span>{policyReason} </span>}
          Mute input and finish current work to change. Explicit-only suspends response-time
          recognition, not idle input. Stop, Emergency Stop and new typed turns still apply. Stop
          requests are not proof of physical silence. No acoustic sensitivity or echo guarantee.
          Resets on core restart.
        </small>
      </fieldset>
    </fieldset>
  );
}
