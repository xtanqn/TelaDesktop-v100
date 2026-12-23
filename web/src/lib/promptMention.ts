import type { AssetRefItem } from "./assetRefs";

export interface MentionQuery {
  /** Offset of the `@` / `＠` trigger. */
  start: number;
  /** Caret offset (end of the query). */
  end: number;
  query: string;
}

export interface MentionInsert {
  text: string;
  caret: number;
}

export interface CaretRect {
  top: number;
  left: number;
  height: number;
}

const TRIGGER_RE = /(?:^|[\s(（\[【、,，:：])([@＠])([^\s@＠]{0,32})$/u;
const TAG_RE = /<(Picture|Video|Audio)\s+\d+>/gi;

/**
 * Find the `@` query immediately before the caret.
 *
 * Requires a word boundary before the trigger so `a@b.com` does not open the
 * menu. Both ASCII and full-width `@` are accepted; the query itself may not
 * contain whitespace or another `@`.
 */
export function findMentionQuery(text: string, caret: number): MentionQuery | null {
  const source = text ?? "";
  const end = Math.max(0, Math.min(caret, source.length));
  const before = source.slice(0, end);
  const match = TRIGGER_RE.exec(before);
  if (!match) return null;
  const query = match[2] ?? "";
  const start = end - query.length - 1;
  if (start < 0) return null;
  return { start, end, query };
}

function tagNumber(label: string): string {
  const match = /<[^>]*?\s+(\d+)>/i.exec(label);
  return match ? match[1] : "";
}

function kindAliases(item: AssetRefItem): string[] {
  if (item.kind === "image") return ["image", "picture", "img", "图", "图片", "图像"];
  if (item.kind === "video") return ["video", "vid", "视频", "影片"];
  return ["audio", "aud", "音频", "声音"];
}

function searchKeys(item: AssetRefItem): string[] {
  const number = tagNumber(item.label);
  const label = item.label.toLowerCase();
  const bare = label.replace(/[<>]/g, "");
  const keys = [
    label,
    bare,
    item.shortLabel.toLowerCase(),
    item.name.toLowerCase(),
    ...kindAliases(item),
  ];
  if (number) {
    keys.push(`${item.shortLabel[0].toLowerCase()}${number}`);
    for (const alias of kindAliases(item)) keys.push(`${alias}${number}`, `${alias} ${number}`);
  }
  if (item.frame) {
    keys.push(
      item.frame === "firstFrame" ? "首帧" : "尾帧",
      item.frame === "firstFrame" ? "first" : "last",
      item.frame === "firstFrame" ? "firstframe" : "lastframe",
      item.frame === "firstFrame" ? "开头" : "结尾",
    );
  }
  return keys.map((key) => key.toLowerCase());
}

function scoreItem(item: AssetRefItem, query: string): number {
  if (!query) return 0;
  const keys = searchKeys(item);
  if (keys.some((key) => key === query)) return 0;
  if (keys.some((key) => key.startsWith(query))) return 1;
  if (keys.some((key) => key.includes(query))) return 2;
  return -1;
}

/** Filter + rank the mention list; stable within the same score bucket. */
export function filterMentionItems(items: AssetRefItem[], query: string): AssetRefItem[] {
  const normalized = query.trim().toLowerCase();
  return items
    .map((item, index) => ({ item, index, score: scoreItem(item, normalized) }))
    .filter((entry) => entry.score >= 0)
    .sort((a, b) => a.score - b.score || a.index - b.index)
    .map((entry) => entry.item);
}

/** Replace the `@query` range with a full label and one trailing space. */
export function insertMention(text: string, query: MentionQuery, label: string): MentionInsert {
  const source = text ?? "";
  const start = Math.max(0, Math.min(query.start, source.length));
  const end = Math.max(start, Math.min(query.end, source.length));
  const after = source.slice(end);
  const suffix = after.startsWith(" ") || after.startsWith("\n") ? "" : " ";
  const inserted = label + suffix;
  return {
    text: source.slice(0, start) + inserted + after,
    caret: start + inserted.length,
  };
}

/** True when the caret is strictly inside an existing reference tag. */
export function tagRangeAt(text: string, position: number): { start: number; end: number } | null {
  TAG_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = TAG_RE.exec(text)) !== null) {
    const start = match.index;
    const end = start + match[0].length;
    if (position > start && position < end) return { start, end };
  }
  return null;
}

function copyStyle(style: CSSStyleDeclaration, property: string): string {
  return style.getPropertyValue(property) || "";
}

/**
 * Measure the viewport rect of a textarea caret with a hidden mirror element.
 *
 * The mirror copies the textarea's text metrics and padding, not its border;
 * the textarea's border offset is added back after measuring. Returns null when
 * the textarea is not laid out (hidden / display:none), so callers can fall
 * back to anchoring the menu to the textarea itself.
 */
export function measureCaret(textarea: HTMLTextAreaElement, position: number): CaretRect | null {
  if (!textarea || textarea.clientWidth <= 0 || textarea.clientHeight <= 0) return null;
  const style = window.getComputedStyle(textarea);
  const mirror = document.createElement("div");
  const properties = [
    "font-family",
    "font-size",
    "font-weight",
    "font-style",
    "font-variant-ligatures",
    "letter-spacing",
    "line-height",
    "word-spacing",
    "text-transform",
    "tab-size",
    "padding-top",
    "padding-right",
    "padding-bottom",
    "padding-left",
    "white-space",
    "overflow-wrap",
    "word-break",
  ];
  const declarations = properties
    .map((property) => `${property}: ${copyStyle(style, property)}`)
    .join("; ");
  mirror.style.cssText =
    `position: fixed; top: 0; left: 0; visibility: hidden; pointer-events: none; ` +
    `box-sizing: border-box; width: ${textarea.clientWidth}px; height: auto; ` +
    `border: 0; overflow: hidden; ${declarations}`;
  mirror.style.whiteSpace = copyStyle(style, "white-space") || "pre-wrap";
  mirror.style.overflowWrap = copyStyle(style, "overflow-wrap") || "normal";
  mirror.style.wordBreak = copyStyle(style, "word-break") || "normal";
  mirror.textContent = (textarea.value ?? "").slice(0, Math.max(0, position));
  const marker = document.createElement("span");
  marker.textContent = "\u200b";
  mirror.appendChild(marker);
  document.body.appendChild(mirror);
  try {
    const rect = textarea.getBoundingClientRect();
    const lineHeight = Number.parseFloat(style.lineHeight);
    return {
      top: rect.top + textarea.clientTop + marker.offsetTop - textarea.scrollTop,
      left: rect.left + textarea.clientLeft + marker.offsetLeft - textarea.scrollLeft,
      height: Number.isFinite(lineHeight) && lineHeight > 0 ? lineHeight : marker.offsetHeight,
    };
  } finally {
    mirror.remove();
  }
}
