import { useEffect, useId, useRef } from "react";

export function QuitDialog({
  open,
  onCancel,
  onConfirm,
  mode = "quit",
  exitSummary,
}: {
  open: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  mode?: "quit" | "restart";
  exitSummary?: string | null;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const title = useId();
  const description = useId();
  useEffect(() => {
    if (open) {
      dialog.current?.showModal();
      cancel.current?.focus();
    } else {
      dialog.current?.close();
    }
  }, [open]);
  return (
    <dialog
      ref={dialog}
      className="quit-confirmation"
      aria-labelledby={title}
      aria-describedby={description}
      onKeyDown={(event) => {
        if (event.key === "Escape" && (event.nativeEvent.isComposing || event.defaultPrevented))
          event.preventDefault();
      }}
      onCancel={(event) => {
        event.preventDefault();
        onCancel();
      }}
    >
      <h2 id={title}>{mode === "restart" ? "Restart Sam?" : "Quit Sam?"}</h2>
      <p id={description}>
        {mode === "restart"
          ? "Cancel running work and restart Sam's managed core. External model services stay untouched."
          : "Close Sam, cancel running work and revoke active tool permissions. Sam retires resources it owns. External models and services remain running."}
      </p>
      {mode === "quit" && exitSummary && <p>{exitSummary}</p>}
      <div className="quit-confirmation__actions">
        <button ref={cancel} type="button" onClick={onCancel}>
          Cancel
        </button>
        <button type="button" onClick={onConfirm}>
          Confirm {mode}
        </button>
      </div>
    </dialog>
  );
}

export function ShutdownStatus({ stopped }: { stopped: boolean }) {
  return (
    <section className="shutdown-status" aria-label="Application shutdown" aria-live="polite">
      <h1>{stopped ? "Shutdown requested" : "Requesting shutdown…"}</h1>
      <p>
        {stopped
          ? "Sam accepted Quit. Reconnection is off; you can close this window. Local cleanup may continue briefly."
          : "Waiting for shutdown acknowledgement. If it fails, retry Quit; closing Controls does not stop Sam."}
      </p>
    </section>
  );
}
