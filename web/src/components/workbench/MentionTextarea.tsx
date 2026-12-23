import clsx from "clsx";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type TextareaHTMLAttributes,
} from "react";
import { buildAssetRefItems, type AssetRefItem } from "../../lib/assetRefs";
import {
  filterMentionItems,
  findMentionQuery,
  insertMention,
  measureCaret,
  tagRangeAt,
  type CaretRect,
  type MentionQuery,
} from "../../lib/promptMention";
import { registerPromptTarget, setActivePromptTarget } from "../../lib/promptInsertion";
import type { Spec } from "../../lib/types";
import { MentionMenu } from "./MentionMenu";
import { PromptHighlight } from "./PromptHighlight";

type TextareaProps = Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "value" | "onChange">;

interface MentionTextareaProps extends TextareaProps {
  spec: Spec;
  value: string;
  onChangeText: (next: string, caret: number) => void;
  /** Shown in the mention footer / insertion tooltip, e.g. `detailed_description`. */
  targetLabel: string;
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(value, max));
}

function fallbackAnchor(textarea: HTMLTextAreaElement): CaretRect {
  const rect = textarea.getBoundingClientRect();
  return {
    top: rect.top + textarea.clientTop,
    left: rect.left + textarea.clientLeft,
    height: 20,
  };
}

/**
 * A textarea with three prompt-editing extras:
 *
 * 1. inline colored reference tags (`PromptHighlight`);
 * 2. the `@` mention menu;
 * 3. a registered insertion target so a material row can insert at the caret.
 *
 * The textarea remains a native controlled textarea; there is no contenteditable
 * or rich-text layer.
 */
export function MentionTextarea({
  spec,
  value,
  onChangeText,
  targetLabel,
  className,
  onFocus,
  onBlur,
  onKeyDown,
  onKeyUp,
  onClick,
  onSelect,
  onScroll,
  onCompositionStart,
  onCompositionEnd,
  ...rest
}: MentionTextareaProps) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const built = useMemo(() => buildAssetRefItems(spec), [spec]);
  const [mention, setMention] = useState<MentionQuery | null>(null);
  const mentionRef = useRef<MentionQuery | null>(null);
  const [activeIndex, setActiveIndex] = useState(0);
  const [anchor, setAnchor] = useState<CaretRect | null>(null);
  const [selecting, setSelecting] = useState(false);
  const [composing, setComposing] = useState(false);
  const composingRef = useRef(false);
  const selectionRef = useRef({ start: 0, end: 0 });
  const pendingCaret = useRef<{ value: string; caret: number; text: string } | null>(null);
  const blurTimer = useRef<number | undefined>(undefined);
  const insertRef = useRef<(text: string) => boolean>(() => false);
  const rawId = useId();
  const targetId = `prompt-${rawId.replace(/:/g, "")}`;
  const listId = `mention-${rawId.replace(/:/g, "")}`;
  const filtered = useMemo(
    () => (mention ? filterMentionItems(built.items, mention.query) : []),
    [built.items, mention],
  );

  const editable = !rest.disabled && !rest.readOnly;

  const refreshAnchor = (query: MentionQuery | null) => {
    const textarea = textareaRef.current;
    if (!textarea || !query) {
      setAnchor(null);
      return;
    }
    setAnchor(measureCaret(textarea, query.end) ?? fallbackAnchor(textarea));
  };

  const updateMention = (nextValue: string, caret: number): MentionQuery | null => {
    if (composingRef.current) return mentionRef.current;
    const query = findMentionQuery(nextValue, caret);
    mentionRef.current = query;
    setMention(query);
    if (query) {
      setActiveIndex(0);
      refreshAnchor(query);
    } else {
      setAnchor(null);
    }
    return query;
  };

  const rememberSelection = (): void => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    const start = textarea.selectionStart ?? 0;
    const end = textarea.selectionEnd ?? start;
    selectionRef.current = { start, end };
    setSelecting(start !== end);
  };

  const focusAt = (caret: number): void => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.focus({ preventScroll: true });
    textarea.setSelectionRange(caret, caret);
    selectionRef.current = { start: caret, end: caret };
    textarea.scrollIntoView({ block: "nearest" });
  };

  const applyText = (next: string, caret: number, inserted: string): void => {
    mentionRef.current = null;
    setMention(null);
    setAnchor(null);
    pendingCaret.current = { value: next, caret, text: inserted };
    onChangeText(next, caret);
    window.requestAnimationFrame(() => focusAt(caret));
  };

  const applyItem = (item: AssetRefItem): void => {
    const query = mentionRef.current;
    if (!query) return;
    const current = textareaRef.current?.value ?? value;
    const result = insertMention(current, query, item.label);
    applyText(result.text, result.caret, item.label);
  };

  /**
   * Programmatic insertion used by the material-slot click handlers.
   *
   * - an open (or still-valid, just blurred) @ query is replaced;
   * - a selected range is not deleted: insertion goes after the selection;
   * - a caret inside an existing tag snaps to the tag end.
   */
  insertRef.current = (text: string): boolean => {
    const textarea = textareaRef.current;
    const current = textarea?.value ?? value;
    const query = mentionRef.current;
    if (
      query &&
      query.end <= current.length &&
      current.slice(query.start, query.end) ===
        `${current[query.start] ?? ""}${query.query}`
    ) {
      const result = insertMention(current, query, text);
      applyText(result.text, result.caret, text);
      return true;
    }
    if (query) {
      mentionRef.current = null;
      setMention(null);
    }
    const focused = document.activeElement === textarea;
    const start = focused ? textarea?.selectionStart ?? selectionRef.current.start : selectionRef.current.start;
    const end = focused ? textarea?.selectionEnd ?? selectionRef.current.end : selectionRef.current.end;
    let position = start !== end ? Math.max(start, end) : start;
    position = clamp(position, 0, current.length);
    const insideTag = tagRangeAt(current, position);
    if (insideTag) position = insideTag.end;
    const after = current.slice(position);
    const suffix = after.startsWith(" ") || after.startsWith("\n") ? "" : " ";
    const inserted = text + suffix;
    const next = current.slice(0, position) + inserted + after;
    const caret = position + inserted.length;
    selectionRef.current = { start: caret, end: caret };
    applyText(next, caret, text);
    return true;
  };

  useEffect(() => {
    if (!editable) return;
    return registerPromptTarget({
      id: targetId,
      label: targetLabel,
      insert: (text) => insertRef.current(text),
    });
  }, [editable, targetId, targetLabel]);

  useEffect(
    () => () => {
      if (blurTimer.current !== undefined) window.clearTimeout(blurTimer.current);
    },
    [],
  );

  useEffect(() => {
    setActiveIndex((index) => Math.min(index, Math.max(0, filtered.length - 1)));
  }, [filtered.length]);

  useEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea || document.activeElement === textarea) return;
    // The prompt can be replaced while this editor is blurred (AI optimize,
    // prompt library insertion). Treat the end of the new value as the caret
    // instead of leaving a stale offset from the old text.
    selectionRef.current = { start: value.length, end: value.length };
  }, [value]);

  useLayoutEffect(() => {
    const pending = pendingCaret.current;
    if (!pending) return;
    const textarea = textareaRef.current;
    if (!textarea) return;
    if (value === pending.value) {
      focusAt(pending.caret);
      selectionRef.current = { start: pending.caret, end: pending.caret };
      setSelecting(false);
      pendingCaret.current = null;
      return;
    }
    // A section / beat editor may trim or re-join the text; place the caret
    // after the inserted label when the exact value changed.
    const index = value.lastIndexOf(pending.text);
    if (index >= 0) {
      const caret = index + pending.text.length;
      focusAt(caret);
      selectionRef.current = { start: caret, end: caret };
      setSelecting(false);
    }
    pendingCaret.current = null;
  }, [value]);

  const handleChange = (event: React.ChangeEvent<HTMLTextAreaElement>): void => {
    const next = event.target.value;
    const caret = event.target.selectionStart ?? next.length;
    selectionRef.current = { start: caret, end: event.target.selectionEnd ?? caret };
    setSelecting(caret !== (event.target.selectionEnd ?? caret));
    onChangeText(next, caret);
    updateMention(next, caret);
  };

  const handleSelect = (event: React.SyntheticEvent<HTMLTextAreaElement>): void => {
    rememberSelection();
    if (composingRef.current) {
      onSelect?.(event);
      return;
    }
    if (mentionRef.current) {
      const query = findMentionQuery(event.currentTarget.value, event.currentTarget.selectionStart ?? 0);
      if (query) {
        mentionRef.current = query;
        setMention(query);
        refreshAnchor(query);
      } else {
        mentionRef.current = null;
        setMention(null);
        setAnchor(null);
      }
    }
    onSelect?.(event);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>): void => {
    if (mention) {
      if (event.key === "ArrowDown" && filtered.length > 0) {
        event.preventDefault();
        setActiveIndex((index) => (index + 1) % filtered.length);
      } else if (event.key === "ArrowUp" && filtered.length > 0) {
        event.preventDefault();
        setActiveIndex((index) => (index - 1 + filtered.length) % filtered.length);
      } else if ((event.key === "Enter" || event.key === "Tab") && filtered.length > 0) {
        event.preventDefault();
        applyItem(filtered[activeIndex] ?? filtered[0]);
      } else if (event.key === "Escape") {
        event.preventDefault();
        mentionRef.current = null;
        setMention(null);
        setAnchor(null);
      }
    }
    onKeyDown?.(event);
  };

  const handleScroll = (event: React.UIEvent<HTMLTextAreaElement>): void => {
    if (mentionRef.current) refreshAnchor(mentionRef.current);
    onScroll?.(event);
  };

  const handleCompositionStart = (event: React.CompositionEvent<HTMLTextAreaElement>): void => {
    composingRef.current = true;
    setComposing(true);
    onCompositionStart?.(event);
  };

  const handleCompositionEnd = (event: React.CompositionEvent<HTMLTextAreaElement>): void => {
    composingRef.current = false;
    setComposing(false);
    updateMention(event.currentTarget.value, event.currentTarget.selectionStart ?? 0);
    onCompositionEnd?.(event);
  };

  return (
    <div className={clsx("prompt-color-wrap", selecting && "is-selecting", composing && "is-composing")}>
      <PromptHighlight text={value} textareaRef={textareaRef} />
      <textarea
        {...rest}
        ref={textareaRef}
        id={rest.id}
        className={clsx("prompt-color-input", className)}
        value={value}
        onChange={handleChange}
        onFocus={(event) => {
          if (blurTimer.current !== undefined) {
            window.clearTimeout(blurTimer.current);
            blurTimer.current = undefined;
          }
          rememberSelection();
          if (editable) setActivePromptTarget(targetId);
          onFocus?.(event);
        }}
        onBlur={(event) => {
          if (blurTimer.current !== undefined) window.clearTimeout(blurTimer.current);
          blurTimer.current = window.setTimeout(() => {
            blurTimer.current = undefined;
            setMention(null);
            setAnchor(null);
          }, 100);
          onBlur?.(event);
        }}
        onKeyDown={handleKeyDown}
        onKeyUp={(event) => {
          rememberSelection();
          onKeyUp?.(event);
        }}
        onClick={(event) => {
          rememberSelection();
          onClick?.(event);
        }}
        onSelect={handleSelect}
        onScroll={handleScroll}
        onCompositionStart={handleCompositionStart}
        onCompositionEnd={handleCompositionEnd}
        aria-autocomplete="list"
        aria-expanded={Boolean(mention)}
        aria-controls={mention ? listId : undefined}
        aria-activedescendant={
          mention && filtered[activeIndex] ? `${listId}-opt-${activeIndex}` : undefined
        }
      />
      <MentionMenu
        open={Boolean(mention)}
        anchor={anchor}
        items={filtered}
        activeIndex={activeIndex}
        query={mention?.query ?? ""}
        framesConflict={built.framesConflict}
        listId={listId}
        onSelect={applyItem}
        onHover={setActiveIndex}
      />
    </div>
  );
}
