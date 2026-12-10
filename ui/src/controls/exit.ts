import type { UiState } from "../protocol/types";

export function exitCleanupSummary(
  state: UiState,
  settings: NonNullable<UiState["lifecycleSettings"]>,
): string | null {
  if (settings.modelOnExit === "keep" && settings.providerOnExit === "keep") return null;
  const service = state.providerCatalog.find((item) => item.id === state.provider);
  if (!state.provider || !service)
    return "No active local AI service is known. Exit cleanup applies only to resources Sam created.";
  const parts: string[] = [];
  if (settings.modelOnExit !== "keep") {
    parts.push(
      state.provider === "lm-studio"
        ? "Sam leaves LM Studio models loaded because it cannot verify ownership of the exact load."
        : `${state.provider} does not support Sam's model-unload action.`,
    );
  }
  if (settings.providerOnExit !== "keep") {
    parts.push(
      state.provider === "lm-studio"
        ? "The LM Studio service and desktop application remain running. Manage them in LM Studio."
        : service.startedBySam === true
          ? "Sam will request a stop of the service it started on Quit."
          : service.startedBySam === false
            ? "This service was already running; Sam will leave it running."
            : "Sam can stop only a service whose process it owns.",
    );
  }
  return parts.join(" ");
}
