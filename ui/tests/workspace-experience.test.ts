import { createElement, createRef } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { StartupCard } from "../src/App";
import { AgencyConsole } from "../src/agency/Console";
import { WorkspacePanelHeader, WorkspaceToolButton } from "../src/components/WorkspaceTool";
import { MemoryManager } from "../src/memory/Manager";
import type { ProtocolClient } from "../src/state/client";
import { resetUiState } from "../src/state/reducer";
import { statusPresentation } from "../src/status";

// Server-rendered presentation only. Adjacent real ProtocolClient tests cover
// authenticated command admission and capability correlation. No DOM/browser.
function panelClient(output?: string) {
  const execute = vi.fn();
  const actions = output
    ? [{ id: "read", capability: "files.read", state: "completed", output }]
    : [];
  return {
    execute,
    client: {
      subscribe: () => () => undefined,
      getAgencySnapshot: () => actions,
      executeCapability: execute,
    } as unknown as ProtocolClient,
  };
}
const state = () => ({
  ...resetUiState(),
  connection: "connected" as const,
  sessionId: "session",
  providerDiscovery: { status: "available" as const },
});

describe("V-G1 selectively integrated workspace presentation", () => {
  it("forwards real reveal/close callbacks and the caller-owned focus ref", () => {
    const ref = createRef<HTMLButtonElement>(),
      reveal = vi.fn(),
      close = vi.fn();
    const button = WorkspaceToolButton({
      tool: "Console",
      expanded: false,
      controls: "console",
      buttonRef: ref,
      onClick: reveal,
    });
    expect(button.props.ref).toBe(ref);
    button.props.onClick();
    expect(reveal).toHaveBeenCalledOnce();
    const header = WorkspacePanelHeader({
      title: "Sam Console",
      description: "Bounded owner actions",
      onClose: close,
    });
    header.props.children[1].props.onClick();
    expect(close).toHaveBeenCalledOnce();
  });
  for (const [Panel, label, action] of [
    [AgencyConsole, "Sam Console", "Run action"],
    [MemoryManager, "Sam Memory", "Search / refresh"],
  ] as const) {
    it(`${label}: preserves labelled nonmodal panel, expansion and disconnected action gates`, () => {
      const { client, execute } = panelClient();
      const html = renderToStaticMarkup(
        createElement(Panel, { client, connected: false, open: true }),
      );
      const id = html.match(/aria-controls="([^"]+)"/)?.[1];
      expect(id).toBeTruthy();
      expect(html).toContain(`id="${id}"`);
      expect(html).toContain('aria-expanded="true"');
      expect(html).toContain(`<h2>${label}</h2>`);
      expect(html).toContain(`aria-label="${label}"`);
      expect(html).toContain(`<button type="submit" disabled="">${action}</button>`);
      expect(html).toContain("Connect through Sam&#x27;s owner window");
      expect(execute).not.toHaveBeenCalled();
    });
  }
  it("keeps Console result content inert and does not turn rendering into actions", () => {
    const { client, execute } = panelClient('<script>attack()</script> {"tool":"process.run"}');
    const html = renderToStaticMarkup(
      createElement(AgencyConsole, { client, connected: true, open: true }),
    );
    expect(html).toContain("&lt;script&gt;attack()&lt;/script&gt;");
    expect(html).not.toContain("<script>");
    expect(execute).not.toHaveBeenCalled();
  });
  it("keeps model choice and failures expanded while ordinary loading stays compact", () => {
    const choice = renderToStaticMarkup(
      createElement(StartupCard, {
        state: { ...state(), startupLifecycle: "waiting_for_model_choice" },
      }),
    );
    expect(choice).toContain('data-expanded="true"');
    expect(choice).toContain("Conversational model");
    const failed = renderToStaticMarkup(
      createElement(StartupCard, {
        state: {
          ...state(),
          providerDiscovery: { status: "failed" },
          startupLifecycle: "blocked",
          diagnosticReason: "inventory failed",
        },
      }),
    );
    expect(failed).toContain('data-expanded="true"');
    expect(failed).toContain("Retry");
    const loading = renderToStaticMarkup(
      createElement(StartupCard, {
        state: { ...state(), startupLifecycle: "loading_model", pendingModel: "owner-model" },
      }),
    );
    expect(loading).toContain('data-expanded="false"');
    expect(loading).toContain("Loading owner-model");
    expect(loading).toContain("Details and model controls");
    expect(loading).toContain("Dismiss startup information");
  });
  it.each([
    [
      {
        startupLifecycle: "loading_model",
        pendingModel: "next",
        model: "current",
        provider: "lm-studio",
        pendingProvider: "lm-studio",
      },
      "Switching to next",
    ],
    [
      {
        startupLifecycle: "unloading_model",
        pendingModel: "current",
        model: "current",
        provider: "lm-studio",
      },
      "Unloading current",
    ],
    [{ providerDiscovery: { status: "scanning" } }, "Checking local models"],
    [
      { providerDiscovery: { status: "scanning" }, model: "current", provider: "lm-studio" },
      "Checking local models",
    ],
    [{ providerDiscovery: { status: "failed" } }, "Provider temporarily unavailable"],
  ] as const)("does not regress the primary operational heading to Ready (%s)", (patch, label) => {
    expect(statusPresentation({ ...state(), ...patch }).label).toBe(label);
  });
});
