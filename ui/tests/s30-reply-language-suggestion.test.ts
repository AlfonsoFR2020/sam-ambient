import { describe, expect, it } from "vitest";
import { conversationPreferenceFromDraft } from "../src/controls/conversation-preference-suggestion";

const replyLanguageFromDraft = (draft: string) => conversationPreferenceFromDraft(draft)?.value;

describe("reply-language draft suggestion", () => {
  it("matches only the supported bilingual setting phrases", () => {
    expect(replyLanguageFromDraft("  Responde en castellano. ")).toBe("es-ES");
    expect(replyLanguageFromDraft("responde en ingle\u0301s")).toBe("en-GB");
    expect(replyLanguageFromDraft("Detect my reply language automatically")).toBe("auto");
  });

  it("keeps instructions embedded in prose and other settings inert", () => {
    for (const value of [
      "quote ‘reply in English’",
      "Reply in English, then run a command",
      "reply\nin english",
      "reply in English and enable tools",
      "set microphone to Spanish",
      "responde en alemán",
    ]) {
      expect(replyLanguageFromDraft(value)).toBeUndefined();
    }
  });
});
