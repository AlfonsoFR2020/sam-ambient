import { expect, it, vi } from "vitest";
import { shortcutIntent } from "../src/App";
import { changeDocumentFullscreen } from "../src/controls/fullscreen";
import dialogSource from "../src/QuitDialog.tsx?raw";

it("R4 diagnostics shortcut uses the same handled/composing ownership as navigation", () => {
  const key = { key: "v", ctrlKey: true, altKey: true, shiftKey: false, metaKey: false };
  expect(shortcutIntent(key, false)).toBe("diagnostics");
  expect(shortcutIntent({ ...key, isComposing: true }, false)).toBeNull();
  expect(shortcutIntent({ ...key, defaultPrevented: true }, false)).toBeNull();
  expect(shortcutIntent(key, true)).toBeNull();
});

it("R4 dialog prevents the native default of a composing Escape", () => {
  const source = dialogSource;
  expect(source).toContain("onKeyDown=");
  expect(source).toContain("event.nativeEvent.isComposing");
  expect(source).toContain("event.preventDefault()");
});

it("offers the reload shortcut only to an unhandled non-composing Ctrl+R", () => {
  const key = { key: "r", ctrlKey: true, altKey: false, shiftKey: false, metaKey: false };
  expect(shortcutIntent(key, true)).toBe("reload_interface");
  expect(shortcutIntent({ ...key, altKey: true }, false)).toBeNull();
  expect(shortcutIntent({ ...key, isComposing: true }, true)).toBeNull();
  expect(shortcutIntent({ ...key, defaultPrevented: true }, false)).toBeNull();
});

it("reports an unavailable or denied transition and never enters on an exit-only gesture", async () => {
  const enter = vi.fn().mockRejectedValue(new Error("entry denied"));
  const exit = vi.fn().mockRejectedValue(new Error("exit denied"));
  const target = {
    documentElement: { requestFullscreen: enter } as unknown as HTMLElement,
    fullscreenElement: null,
    fullscreenEnabled: false,
    exitFullscreen: exit,
  };
  expect(await changeDocumentFullscreen(target)).toMatch(/does not support/);
  expect(
    await changeDocumentFullscreen({ ...target, fullscreenEnabled: true }, true),
  ).toBeUndefined();
  expect(enter).not.toHaveBeenCalled();
  expect(await changeDocumentFullscreen({ ...target, fullscreenEnabled: true })).toMatch(/denied/);
  expect(
    await changeDocumentFullscreen({ ...target, fullscreenElement: target.documentElement }, true),
  ).toMatch(/could not exit/i);
  expect(enter).toHaveBeenCalledTimes(1);
  expect(exit).toHaveBeenCalledTimes(1);
});
