import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import appSource from "../src/App.tsx?raw";
import { ConversationControls } from "../src/ConversationControls";
import { resetUiState } from "../src/state/reducer";

const app = () => appSource;
// Vitest intentionally stubs CSS even with ?raw; inspect the real source bytes.
const fileModule = "node:fs";
const files = (await import(fileModule)) as { readFileSync(path: URL, encoding: string): string };
const styles = files.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");

it("R4-J audio groups keep full-row and narrow single-column source contracts", () => {
  const group = styles.split(".controls__audio-group {")[1]?.split("}")[0];
  expect(group).toContain("grid-column: 1 / -1");
  expect(group).toContain("minmax(0, 1fr)");
  expect(group).toContain("min-width: 0");
  expect(styles).toMatch(
    /@media \(max-width: 600px\)\s*\{\s*\.controls__audio-group\s*\{\s*grid-template-columns: minmax\(0, 1fr\)/,
  );
});

it("R4-H does not display a default policy as confirmed before the current snapshot", () => {
  const html = renderToStaticMarkup(
    createElement(ConversationControls, {
      state: { ...resetUiState(), connection: "connected" },
      act: () => {},
    }),
  );
  expect(html).toContain('value="" selected=""');
  expect(html).toContain("Waiting for the current interruption-policy snapshot");
});

it("R4-B puts everyday sessions before the response-policy prerequisites", () => {
  const html = renderToStaticMarkup(
    createElement(ConversationControls, {
      state: { ...resetUiState(), sessionId: "synthetic" },
      act: () => {
        throw Error("inert render");
      },
    }),
  );
  expect(html.indexOf("New conversation")).toBeLessThan(
    html.indexOf("Interruption during responses"),
  );
  expect(html).toContain("<legend>Response interruption</legend>");
});

it("R4-B puts the typed request before secondary conversation preferences", () => {
  const source = app();
  expect(source.indexOf('className="controls__request"')).toBeLessThan(
    source.indexOf("<ConversationControls"),
  );
});

it("R4-B groups input gain with listening and output volume with spoken replies", () => {
  const source = app();
  const listening = source.split("<legend>Listening</legend>")[1]?.split("</fieldset>")[0];
  // PTT has its own nested fieldset; inspect the explicitly closed audio group.
  const input = source
    .split('aria-label="Listening controls"')[1]
    ?.split('aria-label="Spoken reply controls"')[0];
  const output = source
    .split('aria-label="Spoken reply controls"')[1]
    ?.split('<dl className="controls__speech-status"')[0];
  expect(listening).toBeDefined();
  expect(input).toContain('aria-label="Microphone gain"');
  expect(input).not.toContain('aria-label="Output volume"');
  expect(output).toContain('aria-label="Output volume"');
  expect(output).not.toContain("Stop speaking");
});

it("keeps essential conversation controls outside the settings drawer", () => {
  const source = app();
  const strip = source.indexOf('className="conversation-strip"');
  const drawer = source.indexOf("{controlsOpen && (");
  expect(strip).toBeGreaterThan(-1);
  expect(strip).toBeLessThan(drawer);
  const controls = source.slice(strip, drawer);
  for (const label of ["Text request", "Send", "Microphone", "Stop speaking"]) {
    expect(controls).toContain(label);
  }
});
