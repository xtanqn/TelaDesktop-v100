import type { PromptLanguage } from "./types";

export const PROMPT_LANGUAGE_OPTIONS: { value: PromptLanguage; label: string }[] = [
  { value: "zh", label: "中文" },
  { value: "en", label: "English" },
];

export const DEFAULT_PROMPT_LANGUAGE: PromptLanguage = "en";

/** Map the saved setting / UI value to the two supported output languages. */
export function normalizePromptLanguage(value: unknown): PromptLanguage {
  const raw = String(value ?? "")
    .trim()
    .toLowerCase()
    .replace(/_/g, "-");
  if (
    ["zh", "zh-cn", "zh-hans", "cn", "chinese", "中文", "简体中文"].includes(raw)
  ) {
    return "zh";
  }
  return DEFAULT_PROMPT_LANGUAGE;
}

export function promptLanguageLabel(value: PromptLanguage): string {
  return value === "zh" ? "中文" : "English";
}
