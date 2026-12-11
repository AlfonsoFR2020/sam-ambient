import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MessageContent } from "../src/MessageContent";
import type { ProtocolEvent } from "../src/protocol/types";
import { SavedHistory } from "../src/SavedHistory";
import { memorySupplied } from "../src/state/history";
import { reduceProtocolEvent, resetUiState } from "../src/state/reducer";

const event = (
  type: string,
  ms: number,
  payload: Record<string, unknown>,
  turnId: string,
  generationId?: string,
): ProtocolEvent => ({
  protocol: 1,
  type,
  monotonic_ms: ms,
  session_id: "history-test",
  turn_id: turnId,
  generation_id: generationId,
  payload,
});

describe("committed conversation history", () => {
  it("projects only bounded Memory identifiers and the supplied count", () => {
    const id = "d7050ad5-4765-4de7-80a0-041f85102356";
    expect(memorySupplied({ supplied: 2, current_ids: [id], content: "private" })).toEqual({
      count: 2,
      currentIds: [id],
    });
    expect(memorySupplied({ supplied: 1, current_ids: [] })).toEqual({ count: 1, currentIds: [] });
    expect(memorySupplied({ supplied: 7, current_ids: [id] })).toBeUndefined();
    expect(memorySupplied({ supplied: 2, current_ids: [id, id] })).toBeUndefined();
    expect(memorySupplied({ supplied: 1, current_ids: ["private memory text"] })).toBeUndefined();
  });
  it("keeps typed and voice content separate from provisional candidates", () => {
    const events = [
      event("transcript.final", 1, { role: "user", text: "typed", source: "text" }, "typed", "g1"),
      event("transcript.final", 2, { role: "user", text: "Sam's echo", candidate: true }, "echo"),
      event("stt.cancelled", 3, { reason: "playback_echo" }, "echo"),
      event("transcript.final", 4, { role: "user", text: "recognized voice" }, "voice"),
      event("turn.committed", 5, { role: "user", text: "recognized voice" }, "voice"),
      event("model.completed", 6, { text: "A complete answer" }, "voice", "g2"),
      event("tts.cancelled", 7, { reason: "user_interruption" }, "voice", "g2"),
      event("model.completed", 8, { text: "late changed answer" }, "typed", "g1"),
    ];
    const state = events.reduce(reduceProtocolEvent, resetUiState());
    expect(
      state.transcript.map(({ role, text, interrupted }) => ({ role, text, interrupted })),
    ).toEqual([
      { role: "user", text: "typed", interrupted: false },
      { role: "user", text: "recognized voice", interrupted: false },
      { role: "assistant", text: "A complete answer", interrupted: true },
    ]);
    expect(state.provisionalTranscript).toBeNull();
  });

  it("renders common assistant formatting as escaped prose", () => {
    const html = renderToStaticMarkup(
      createElement(MessageContent, {
        text: "**Definition:** safe <script>alert(1)</script>\n\n- First *point*\n- Second point",
      }),
    );
    expect(html).toContain("<strong>Definition:</strong>");
    expect(html).toContain("<ul>");
    expect(html).toContain("<em>point</em>");
    expect(html).toContain("&lt;script&gt;");
    expect(html).not.toContain("<script>");
    expect(html).not.toContain("**Definition:**");
  });
});

it("renders fenced assistant code literally and keeps surrounding prose separate", () => {
  const fence = String.fromCharCode(96).repeat(3);
  const html = renderToStaticMarkup(
    createElement(MessageContent, {
      text:
        "## Español\nTexto y " +
        String.fromCharCode(96) +
        "inline" +
        String.fromCharCode(96) +
        "\n" +
        fence +
        "js\n  <script>\n  - literal\n" +
        fence +
        "\nAfter",
    }),
  );
  expect(html).toContain("<h3>Español</h3>");
  expect(html).toContain("<code>inline</code>");
  expect(html).toMatch(
    /class="transcript__code"[^>]*tabindex="0"><pre><code> {2}&lt;script&gt;\n {2}- literal<\/code><\/pre>/,
  );
  expect(html).toContain("<p>After</p>");
});

it("keeps continued list numbering and exposes a keyboard-scrollable aligned table", () => {
  const html = renderToStaticMarkup(
    createElement(MessageContent, {
      text: "4. Fourth\n5. Fifth\n\n| Label | Count |\n| :--- | ---: |\n| Item | 19 |",
    }),
  );
  expect(html).toContain('<ol start="4">');
  expect(html).toMatch(/class="transcript__table"[^>]*tabindex="0"/);
  expect(html).toContain('data-align="right">19</td>');
});

it("gives an empty saved page one status and puts refresh guidance in the details", () => {
  const state = resetUiState();
  const html = renderToStaticMarkup(
    createElement(SavedHistory, {
      state: {
        ...state,
        connection: "connected",
        historyRead: {
          requestId: "read",
          targetSessionId: "retained",
          runtimeId: "runtime",
          revision: 1,
          status: "loaded",
          trail: [null],
          position: 0,
          page: { entries: [], nextCursor: null, hasMore: false },
        },
      },
      read: () => undefined,
      close: () => undefined,
      dismiss: () => undefined,
    }),
  );
  expect(html.match(/No committed messages/g)).toHaveLength(1);
  expect(html).not.toContain("Beginning of retained history reached");
  expect(html).toMatch(/<details>.*Refresh explicitly.*<\/details>/);
  expect(html).toContain('aria-label="Close History"');
  expect(html).toContain("Return to live conversation");
  expect(html).toContain('data-empty="true"');
});
