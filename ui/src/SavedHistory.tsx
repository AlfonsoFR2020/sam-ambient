import { useLayoutEffect, useRef } from "react";
import { CopyText } from "./components/CopyText";
import { WorkspacePanelHeader } from "./components/WorkspaceTool";
import { MessageContent } from "./MessageContent";
import type { UiState } from "./protocol/types";
export function SavedHistory({
  state,
  read,
  close,
  dismiss,
  focusRequest = 0,
  visible = true,
  panelId,
}: {
  state: UiState;
  read: (id: string, direction: "latest" | "older" | "newer") => void;
  close: () => void;
  dismiss?: () => void;
  focusRequest?: number;
  visible?: boolean;
  panelId?: string;
}) {
  const region = useRef<HTMLElement>(null);
  const view = state.historyRead;
  useLayoutEffect(() => {
    if (visible && focusRequest > 0) region.current?.focus({ preventScroll: true });
  }, [focusRequest, visible]);
  useLayoutEffect(() => {
    if (region.current && view?.page) region.current.scrollTop = 0;
  }, [view?.page]);
  if (!view) return null;
  const connected = state.connection === "connected",
    loaded = view.status === "loaded",
    inactive = view.targetSessionId !== state.sessionId;
  const savedCount = view.page?.entries.length ?? 0;
  const title = inactive
    ? "Inspecting a retained conversation"
    : "Inspecting current saved history";
  const page = (direction: "latest" | "older" | "newer") => {
    read(view.targetSessionId, direction);
    region.current?.focus({ preventScroll: true });
  };
  return (
    <section
      ref={region}
      className="transcript"
      id={panelId}
      hidden={!visible}
      data-empty={!savedCount || undefined}
      aria-label="Saved history inspection"
      tabIndex={-1}
    >
      {dismiss ? (
        <WorkspacePanelHeader title={title} closeLabel="Close History" onClose={dismiss} />
      ) : (
        <h2 className="transcript__heading">{title}</h2>
      )}
      <p>
        Read-only saved records.{" "}
        {inactive
          ? "Your active conversation and composer have not changed."
          : "Live work and unsaved responses are not included."}
      </p>
      <details>
        <summary>Inspected conversation details</summary>
        <code className="saved-history__id">{view.targetSessionId}</code>
        <p>Refresh explicitly to see newly committed records.</p>
      </details>
      <nav aria-label="Saved history pages" className="transcript__navigation">
        {view.page && view.page.entries.length > 0 && (view.page.hasMore || view.position > 0) && (
          <>
            <button
              type="button"
              onClick={() => page("older")}
              disabled={!connected || !loaded || !view.page?.hasMore}
            >
              Older saved messages
            </button>
            <button
              type="button"
              onClick={() => page("newer")}
              disabled={!connected || !loaded || view.position === 0}
            >
              Newer saved messages
            </button>
          </>
        )}
        <button
          type="button"
          onClick={() => page("latest")}
          disabled={!connected || view.status === "pending"}
        >
          {view.page?.entries.length ? "Latest saved messages" : "Refresh saved history"}
        </button>
        <button type="button" onClick={close}>
          Return to live conversation
        </button>
      </nav>
      <output aria-live="polite">
        {view.status === "pending"
          ? "Reading committed history…"
          : view.status === "failed"
            ? "History could not be read. Refresh explicitly. History reads never submit or replay a conversation turn."
            : view.status === "stale" || !connected
              ? "Last received saved history. Reconnect and request a fresh page."
              : savedCount === 0
                ? `No committed messages in this saved conversation. ${inactive ? "Return to the live conversation to continue there." : state.model ? "Completed turns will appear here after you refresh." : "Choose a ready local model to start a conversation."}`
                : `Saved page ${view.position + 1}. ${savedCount} ${savedCount === 1 ? "message" : "messages"}. ${view.page?.hasMore ? "Older retained messages are available." : "Beginning of retained history reached."}`}
      </output>
      {view.page?.entries.map((entry) => (
        <article key={entry.id} className={`transcript__line transcript__line--${entry.role}`}>
          <div className="transcript__meta">
            {entry.role === "assistant" ? "Sam" : "You"} · Saved record
            {entry.truncated ? " · Stored excerpt (original retention limit)" : ""}
          </div>
          {entry.workspaceContextExcluded && entry.role === "user" && (
            <small>
              This turn was saved in History. Sam excludes it from automatic context because a
              workspace excerpt was attached. You can deliberately reuse text from History.
            </small>
          )}
          {entry.role === "assistant" ? (
            <MessageContent text={entry.text} />
          ) : (
            <p className="transcript__content transcript__content--user">{entry.text}</p>
          )}
          {entry.text && (
            <CopyText text={entry.text} label={entry.truncated ? "Copy excerpt" : "Copy message"} />
          )}
          {connected && loaded && entry.memorySupplied && (
            <details>
              <summary>Memory supplied to this response ({entry.memorySupplied.count})</summary>
              <p>
                These reviewed records were sent with the request. Their accuracy and influence on
                the answer are unknown.
              </p>
              {entry.memorySupplied.currentIds.length > 0 && (
                <ul aria-label="Available Memory references at last refresh">
                  {entry.memorySupplied.currentIds.map((id) => (
                    <li key={id}>
                      <code>{id}</code>
                    </li>
                  ))}
                </ul>
              )}
              {entry.memorySupplied.currentIds.length < entry.memorySupplied.count && (
                <p>Some supplied revisions are no longer available.</p>
              )}
            </details>
          )}
        </article>
      ))}
    </section>
  );
}
