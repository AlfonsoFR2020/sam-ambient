import { useRef, useState } from "react";

export function CopyText({ text, label }: { text: string; label: string }) {
  const inFlight = useRef(false);
  const [pending, setPending] = useState(false);
  const [receipt, setReceipt] = useState<{ text: string; message: string }>();
  async function copy() {
    if (inFlight.current) return;
    inFlight.current = true;
    setPending(true);
    setReceipt(undefined);
    try {
      await navigator.clipboard.writeText(text);
      setReceipt({ text, message: "Copied." });
    } catch {
      setReceipt({ text, message: "Copy failed. Select the text to copy it manually." });
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }
  return (
    <div className="copy-text">
      <button type="button" aria-disabled={pending} onClick={() => void copy()}>
        {label}
      </button>
      <output>{pending ? "Copying…" : receipt?.text === text ? receipt.message : ""}</output>
    </div>
  );
}
