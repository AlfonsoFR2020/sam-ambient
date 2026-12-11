import type { PreferenceView } from "../state/conversation-preferences";

type ReplyLanguage = "auto" | "en-GB" | "es-ES";
type Tone = "neutral" | "warm" | "direct" | "calm";
type ResponseStyle = "standard" | "concise" | "detailed";

export type PreferenceSuggestion =
  | { field: "reply_language"; value: ReplyLanguage }
  | { field: "tone"; value: Tone }
  | { field: "response_style"; value: ResponseStyle };

const phrases: readonly [PreferenceSuggestion, readonly string[]][] = [
  [
    { field: "reply_language", value: "en-GB" },
    ["reply in english", "respond in english", "responde en inglés"],
  ],
  [
    { field: "reply_language", value: "es-ES" },
    [
      "reply in spanish",
      "reply in castilian spanish",
      "responde en español",
      "responde en castellano",
    ],
  ],
  [
    { field: "reply_language", value: "auto" },
    ["detect my reply language automatically", "detecta automáticamente el idioma de respuesta"],
  ],
  [{ field: "tone", value: "neutral" }, ["use a neutral tone", "usa un tono neutro"]],
  [
    { field: "tone", value: "warm" },
    ["use a warmer tone", "use a warm tone", "usa un tono cálido"],
  ],
  [{ field: "tone", value: "direct" }, ["use a direct tone", "usa un tono directo"]],
  [{ field: "tone", value: "calm" }, ["use a calm tone", "usa un tono tranquilo"]],
  [
    { field: "response_style", value: "standard" },
    ["use standard detail", "usa un nivel de detalle estándar"],
  ],
  [
    { field: "response_style", value: "concise" },
    ["be more concise", "use less detail", "sé más conciso", "usa menos detalles"],
  ],
  [
    { field: "response_style", value: "detailed" },
    ["use more detail", "give more detail", "da más detalles", "usa más detalles"],
  ],
];
const requests = new Map(
  phrases.flatMap(([suggestion, texts]) => texts.map((text) => [text, suggestion] as const)),
);

const fieldLabels = {
  reply_language: {
    display: "reply language",
    review: "reply-language",
    prepare: "reply-language",
  },
  tone: { display: "conversational tone", review: "tone", prepare: "tone" },
  response_style: {
    display: "response detail",
    review: "response-detail",
    prepare: "response-detail",
  },
};

const valueLabels = new Map<string, string>([
  ["auto", "Automatic"],
  ["en-GB", "English (UK)"],
  ["es-ES", "Castilian Spanish"],
  ["neutral", "Neutral"],
  ["warm", "Warm"],
  ["direct", "Direct"],
  ["calm", "Calm"],
  ["standard", "Standard"],
  ["concise", "Concise"],
  ["detailed", "Detailed"],
]);

/** Preview only. Prose, model responses and transcripts never call the settings contract. */
export function conversationPreferenceFromDraft(draft: string): PreferenceSuggestion | undefined {
  if (draft.length > 96 || /[\r\n]/.test(draft)) return;
  return requests.get(
    draft
      .normalize("NFC")
      .trim()
      .toLowerCase()
      .replace(/[.!?]$/, ""),
  );
}

export const preferenceSuggestionLabels = (field: PreferenceSuggestion["field"]) =>
  fieldLabels[field];
export const preferenceSuggestionValueLabel = (value: string): string =>
  valueLabels.get(value) ?? value;

export function preferenceSuggestionState(
  view: PreferenceView,
  { field, value }: PreferenceSuggestion,
) {
  if (view.effective[field] === value) return "already_effective";
  if (!view.persistent) return "read_only";
  if (view.sources[field] !== "default" && view.sources[field] !== "saved") return "override";
  return "available";
}
