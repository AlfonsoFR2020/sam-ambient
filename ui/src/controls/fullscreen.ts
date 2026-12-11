type FullscreenDocument = Pick<
  Document,
  "documentElement" | "fullscreenElement" | "fullscreenEnabled" | "exitFullscreen"
>;

/** Call from the owner's document gesture. Browser fullscreen events own the observed state. */
export async function changeDocumentFullscreen(
  target: FullscreenDocument,
  exitOnly = false,
): Promise<string | undefined> {
  const exiting = Boolean(target.fullscreenElement);
  if (exitOnly && !exiting) return;
  if (!exiting && (!target.fullscreenEnabled || !target.documentElement.requestFullscreen))
    return "This window does not support document fullscreen.";
  try {
    if (exiting) await target.exitFullscreen();
    else await target.documentElement.requestFullscreen();
  } catch {
    return exiting
      ? "Could not exit fullscreen. Use the window's fullscreen controls."
      : "Fullscreen was denied by this window. You can continue in windowed mode.";
  }
}
