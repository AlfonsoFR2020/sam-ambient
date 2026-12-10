import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { Transcript } from "../src/App";
import appSource from "../src/App.tsx?raw";
import { conversationSnapshot } from "../src/state/conversations";
import { resetUiState } from "../src/state/reducer";
import { savedSession } from "./fixtures/r5-continuity";

it("R5-I history remains inert and snapshot parsing rejects duplicate identities and oversized input", () => {
  const event = savedSession();
  const data = event.payload.conversation as Record<string, unknown>;
  const item = {
    turn_id: "turn",
    role: "assistant",
    text: "<script>synthetic()</script> **safe**",
  };
  data.history = [item];
  const parsed = conversationSnapshot(event);
  const html = renderToStaticMarkup(
    createElement(Transcript, { state: { ...resetUiState(), ...parsed } }),
  );
  expect(html).not.toContain("<script>");
  expect(html).toContain("&lt;script&gt;");
  data.history = [item, item];
  expect(conversationSnapshot(event)).toBeUndefined();
  data.history = Array.from({ length: 51 }, (_, i) => ({ ...item, turn_id: `turn-${i}` }));
  expect(conversationSnapshot(event)).toBeUndefined();
  data.history = [{ ...item, text: "😀".repeat(16384) }];
  expect(conversationSnapshot(event)?.transcript).toHaveLength(1);
  data.history = [{ ...item, text: "😀".repeat(16385) }];
  expect(conversationSnapshot(event)).toBeUndefined();
});

it("R5-J history return and draft review are local keyboard-accessible controls, with IME guards preserved", () => {
  expect(appSource).toContain('type="button"');
  expect(appSource).toContain("setHistoryFocusRequest");
  expect(appSource).toContain("region.current?.focus()");
  expect(appSource).toContain("event.nativeEvent.isComposing");
  const review = appSource.slice(
    appSource.indexOf("{reviewDraft &&"),
    appSource.indexOf("{textRequest.length > 0"),
  );
  expect(review).toContain("setComposerSession(state.sessionId)");
  expect(review).not.toContain("applyAction");
  expect(review).not.toContain("submit");
  expect(appSource).not.toMatch(
    /(?:localStorage|sessionStorage)\.setItem\([^)]*(?:textRequest|submittedDraft)/s,
  );
});

it("R5-J history navigation and delivery labels wrap within the existing scroll region", async () => {
  const fsModule = "node:fs";
  const fs = (await import(fsModule)) as { readFileSync(path: URL, encoding: string): string };
  const css = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
  expect(css).toMatch(/\.transcript__navigation,[\s\S]*?flex-wrap: wrap/);
  expect(css).toMatch(/\.transcript__meta\s*\{[^}]*flex-wrap: wrap/);
  expect(css).toMatch(/\.transcript\s*\{[^}]*max-height: 46vh;[^}]*overflow-y: auto/);
  expect(css).toContain(".controls__draft-review > p");
});
