import { Languages } from "lucide-react";
import { PROMPT_LANGUAGE_OPTIONS } from "../../lib/promptLanguage";
import type { PromptLanguage } from "../../lib/types";
import { Select } from "../ui";

function LanguageOptions() {
  return (
    <>
      {PROMPT_LANGUAGE_OPTIONS.map((item) => (
        <option key={item.value} value={item.value}>
          {item.label}
        </option>
      ))}
    </>
  );
}

/**
 * Compact output-language dropdown placed beside a generate action.
 *
 * Field names, reference labels and `<d>` tags are format syntax and stay
 * as-is; only the descriptive prose follows this choice.
 */
export function PromptLanguageSelect({
  value,
  onChange,
  disabled = false,
  label = "输出语言",
  title,
}: {
  value: PromptLanguage;
  onChange: (value: PromptLanguage) => void;
  disabled?: boolean;
  label?: string;
  title?: string;
}) {
  return (
    <label className="pa-language-select" title={title ?? label}>
      <Languages size={13} aria-hidden="true" />
      <Select
        className="select-sm"
        value={value}
        disabled={disabled}
        aria-label={label}
        onChange={(event) => onChange(event.target.value as PromptLanguage)}
      >
        <LanguageOptions />
      </Select>
    </label>
  );
}

/** Full-width output language field for the settings page. */
export function PromptLanguageField({
  value,
  onChange,
  disabled = false,
  hint,
}: {
  value: PromptLanguage;
  onChange: (value: PromptLanguage) => void;
  disabled?: boolean;
  hint?: string;
}) {
  return (
    <label className="field">
      <span className="field-label">输出语言</span>
      <Select
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value as PromptLanguage)}
      >
        <LanguageOptions />
      </Select>
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}
