/** Owner-visible effective preferences returned only on the authenticated request socket. */
export const preferenceFields = [
  "reply_language",
  "response_style",
  "persona",
  "speech_voice",
  "tone",
  "assistant_name",
  "preferred_address",
] as const;
export type PreferenceField = (typeof preferenceFields)[number];
export const identityFields = ["assistant_name", "preferred_address"] as const;
export const identityLimits = { assistant_name: 48, preferred_address: 64 } as const;
export const personalInstructionsLimit = 1000;
const preferenceLimits: Record<PreferenceField, number> = {
  reply_language: 32,
  response_style: 32,
  persona: personalInstructionsLimit,
  speech_voice: 160,
  tone: 32,
  ...identityLimits,
};
const backwardCompatibleFields = new Set<PreferenceField>([
  "speech_voice",
  "tone",
  ...identityFields,
]);
export type ConversationValues = Record<PreferenceField, string>;
export type PreferenceChanges = Partial<Record<PreferenceField, string | null>>;
export type PreferenceSource =
  | "default"
  | "saved"
  | "user TOML"
  | "explicit TOML"
  | "startup configuration";
export interface VoiceChoices {
  status: "available" | "awaiting_inventory" | "failed" | "stale" | "unavailable";
  voices: { id: string; locale: string }[];
  issue?: "runtime" | "initialization" | "enumeration";
}
export interface PreferenceView {
  effective: ConversationValues;
  sources: Record<PreferenceField, PreferenceSource>;
  revision: number;
  persistent: boolean;
  voiceChoices: VoiceChoices;
  identityAvailable?: boolean;
}

function parseVoiceChoices(value: unknown): VoiceChoices {
  if (!value || typeof value !== "object" || !("status" in value))
    return { status: "unavailable", voices: [] };
  const issue =
    "issue" in value &&
    (value.issue === "runtime" || value.issue === "initialization" || value.issue === "enumeration")
      ? ({ issue: value.issue } as Pick<VoiceChoices, "issue">)
      : {};
  if (value.status === "awaiting_inventory" || value.status === "failed")
    return { status: value.status, voices: [], ...issue };
  if (
    (value.status !== "available" && value.status !== "stale") ||
    !("voices" in value) ||
    !Array.isArray(value.voices)
  )
    return { status: "unavailable", voices: [] };
  const voices = value.voices
    .slice(0, 32)
    .flatMap((voice) =>
      typeof voice?.id === "string" &&
      voice.id.length > 0 &&
      voice.id.length <= 160 &&
      voice.id !== "default" &&
      typeof voice.locale === "string" &&
      voice.locale.length <= 32
        ? [{ id: voice.id, locale: voice.locale }]
        : [],
    );
  return { status: value.status, voices, ...issue };
}

export function parsePreferenceView(value: unknown): PreferenceView | undefined {
  if (!value || typeof value !== "object") return;
  const wire = value as Partial<PreferenceView> & { speech_voices?: unknown };
  const { effective, sources, revision, persistent } = wire;
  if (
    !effective ||
    !sources ||
    typeof revision !== "number" ||
    !Number.isSafeInteger(revision) ||
    revision < 0 ||
    typeof persistent !== "boolean" ||
    !preferenceFields
      .filter((field) => !backwardCompatibleFields.has(field) || effective[field] !== undefined)
      .every(
        (field) =>
          typeof effective[field] === "string" &&
          [...effective[field]].length <= preferenceLimits[field] &&
          ["default", "saved", "user TOML", "explicit TOML", "startup configuration"].includes(
            sources[field],
          ),
      ) ||
    !["standard", "concise", "detailed"].includes(effective.response_style) ||
    (effective.tone !== undefined &&
      !["neutral", "warm", "direct", "calm"].includes(effective.tone))
  )
    return;
  return {
    effective: {
      ...effective,
      speech_voice: effective.speech_voice ?? "default",
      tone: effective.tone ?? "neutral",
      assistant_name: effective.assistant_name ?? "",
      preferred_address: effective.preferred_address ?? "",
    },
    sources: {
      ...sources,
      speech_voice: sources.speech_voice ?? "default",
      tone: sources.tone ?? "default",
      assistant_name: sources.assistant_name ?? "default",
      preferred_address: sources.preferred_address ?? "default",
    },
    revision,
    persistent,
    voiceChoices: parseVoiceChoices(wire.speech_voices),
    identityAvailable: identityFields.every((field) => effective[field] !== undefined),
  };
}
