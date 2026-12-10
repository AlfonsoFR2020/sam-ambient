export const localAdapters = ["ollama", "lm-studio", "openai-compatible"] as const;
export type LocalAdapter = (typeof localAdapters)[number];
type InventoryIdentity = "ollama_digest" | "lm_loaded_instance" | "advertised_alias";
export interface ProfileCapabilities {
  identity: InventoryIdentity;
  temperature_key: "temperature" | null;
  output_tokens_key: "num_predict" | "max_tokens" | null;
}

interface ConnectionProfile {
  id: string;
  name: string;
  provider: LocalAdapter;
  model: string;
  endpoint?: string;
  temperature?: number | null;
  response_tokens?: number | null;
}

type ConfiguredFields = {
  provider: LocalAdapter;
  endpoint: string;
  model: string;
  temperature: number | null;
  response_tokens: number | null;
};

export type ProfileOperation =
  | { operation: "read" }
  | { operation: "save"; name: string }
  | { operation: "rename"; id: string; name: string }
  | ({ operation: "create_local"; name: string } & ConfiguredFields)
  | ({ operation: "edit_local"; id: string } & ConfiguredFields)
  | { operation: "activate" | "delete"; id: string };

export interface ProfileView {
  profiles: ConnectionProfile[];
  persistent: boolean;
  can_save: boolean;
  can_activate: boolean;
  active_id: string | null;
  configured_adapters?: Partial<Record<LocalAdapter, ProfileCapabilities>>;
  effective_local?: {
    provider: string;
    model: string;
    origin: string;
    options?: { temperature?: number; num_predict?: number; max_tokens?: number };
    saved_changes_pending?: boolean;
    inventory_identity?: InventoryIdentity;
    loaded_context?: number | null;
    max_context?: number | null;
    trained_for_tools?: boolean | null;
  } | null;
  attempt: {
    id: string;
    request_id: string;
    status: "switching" | "active" | "unavailable" | "failed";
    message?: string;
  } | null;
}

const isId = (value: unknown): value is string =>
  typeof value === "string" && /^[0-9a-f]{32}$/.test(value);
const identities: readonly InventoryIdentity[] = [
  "ollama_digest",
  "lm_loaded_instance",
  "advertised_alias",
];
const isContextSize = (value: unknown): boolean =>
  value == null || (typeof value === "number" && Number.isSafeInteger(value) && value > 0);
const temperature = (value: unknown): boolean =>
  value == null || (typeof value === "number" && value >= 0 && value <= 2);
const outputTokens = (value: unknown): boolean =>
  value == null ||
  (typeof value === "number" && Number.isInteger(value) && value >= 16 && value <= 4096);

export function parseProfileView(value: unknown): ProfileView | undefined {
  if (!value || typeof value !== "object") return;
  const view = value as ProfileView;
  if (
    typeof view.persistent !== "boolean" ||
    typeof view.can_save !== "boolean" ||
    typeof view.can_activate !== "boolean" ||
    (view.active_id !== null && !isId(view.active_id)) ||
    !Array.isArray(view.profiles) ||
    view.profiles.length > 20 ||
    !view.profiles.every(
      (profile) =>
        profile &&
        isId(profile.id) &&
        typeof profile.name === "string" &&
        [...profile.name].length <= 60 &&
        localAdapters.includes(profile.provider) &&
        typeof profile.model === "string" &&
        [...profile.model].length <= 256 &&
        (profile.endpoint === undefined ||
          (typeof profile.endpoint === "string" &&
            /^http:\/\/(?:127\.0\.0\.1|\[::1\]):[1-9]\d{0,4}(?:\/v1)?$/.test(profile.endpoint))) &&
        temperature(profile.temperature) &&
        outputTokens(profile.response_tokens),
    )
  )
    return;
  const attempt = view.attempt;
  const adapters = view.configured_adapters;
  if (
    adapters !== undefined &&
    (adapters === null ||
      typeof adapters !== "object" ||
      !Object.entries(adapters).every(
        ([key, entry]) =>
          localAdapters.some((adapter) => adapter === key) &&
          entry &&
          identities.includes(entry.identity) &&
          (entry.temperature_key === null || entry.temperature_key === "temperature") &&
          [null, "max_tokens", "num_predict"].includes(entry.output_tokens_key),
      ))
  )
    return;
  const effective = view.effective_local;
  if (
    effective != null &&
    (typeof effective.provider !== "string" ||
      !["ollama", "lm-studio", "openai-compatible"].includes(effective.provider) ||
      typeof effective.model !== "string" ||
      !effective.model ||
      effective.model.length > 256 ||
      typeof effective.origin !== "string" ||
      effective.origin.length > 96 ||
      !/^https?:\/\/(?:localhost|127(?:\.\d{1,3}){3}|\[[a-f\d:.]+\])(?::\d{1,5})?$/i.test(
        effective.origin,
      ) ||
      (effective.inventory_identity !== undefined &&
        !identities.includes(effective.inventory_identity)) ||
      !isContextSize(effective.loaded_context) ||
      !isContextSize(effective.max_context) ||
      (effective.trained_for_tools != null && typeof effective.trained_for_tools !== "boolean") ||
      (effective.options !== undefined &&
        (!effective.options ||
          typeof effective.options !== "object" ||
          !temperature(effective.options.temperature) ||
          !outputTokens(effective.options.num_predict) ||
          !outputTokens(effective.options.max_tokens))))
  )
    return;
  if (
    attempt !== null &&
    (!attempt ||
      !isId(attempt.id) ||
      typeof attempt.request_id !== "string" ||
      attempt.request_id.length > 120 ||
      !["switching", "active", "unavailable", "failed"].includes(attempt.status) ||
      (attempt.message !== undefined &&
        (typeof attempt.message !== "string" || attempt.message.length > 500)))
  )
    return;
  return view;
}
