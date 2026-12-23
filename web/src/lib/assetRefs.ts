import type { Spec } from "./types";

/** Reference labels used by the prompt and by the material slots. */
export type AssetRefKind = "image" | "video" | "audio";
export type PromptTagKind = "picture" | "video" | "audio";

export interface PromptToken {
  /** Source text for this token, verbatim. */
  text: string;
  /** Set only for a complete `<Picture N>` / `<Video N>` / `<Audio N>` tag. */
  kind?: PromptTagKind;
  /** UTF-16 start offset in the source prompt. */
  start: number;
}

export interface AssetRefItem {
  /** Stable across a render: `ref:0` or `frame:firstFrame`. */
  id: string;
  /** Full prompt label, e.g. `<Picture 1>`. */
  label: string;
  /** Compact slot badge, e.g. `P1`. */
  shortLabel: string;
  kind: AssetRefKind;
  path: string;
  name: string;
  group: "refs" | "frames";
  frame?: "firstFrame" | "lastFrame";
  promptOnly?: boolean;
}

export interface AssetRefsBuild {
  items: AssetRefItem[];
  /** Visual refs and keyframes cannot be mixed (validation rule 6). */
  framesConflict: boolean;
}

export interface DanglingRefTag {
  tag: string;
  kind: PromptTagKind;
  index: number;
  max: number;
}

const TAG_RE = /<(Picture|Video|Audio)\s+(\d+)>/gi;

function tagKind(kind: string): PromptTagKind {
  const lowered = kind.toLowerCase();
  if (lowered === "video") return "video";
  if (lowered === "audio") return "audio";
  return "picture";
}

function tagName(kind: PromptTagKind): string {
  if (kind === "video") return "Video";
  if (kind === "audio") return "Audio";
  return "Picture";
}

function fileName(path: string): string {
  return path.split(/[\\/]/).pop() || path;
}

function isVisual(ref: Spec["refs"][number]): boolean {
  return ref.kind === "image" || ref.kind === "video";
}

/** Count preceding refs of the same kind, mirroring AssetSlots' slot badges. */
export function refLabel(refs: Spec["refs"], index: number): string {
  const ref = refs[index];
  if (!ref) return "";
  const seen = refs
    .slice(0, index + 1)
    .filter((item) => item.kind === ref.kind).length;
  if (ref.kind === "image") return `P${seen}`;
  if (ref.kind === "video") return `V${seen}`;
  return `A${seen}`;
}

/** Full prompt label (`<Picture 1>`, `<Video 1>`, `<Audio 1>`) for a ref. */
export function fullLabel(refs: Spec["refs"], index: number): string {
  const ref = refs[index];
  if (!ref) return "";
  const short = refLabel(refs, index);
  const number = short.replace(/^[PVA]/, "");
  const kind: PromptTagKind =
    ref.kind === "image" ? "picture" : ref.kind === "video" ? "video" : "audio";
  return `<${tagName(kind)} ${number}>`;
}

/**
 * Keyframe labels follow `app/validate.py` / `app/prompt_h3.py`: first frame is
 * Picture 1, last frame is Picture 2 only when a first frame exists (otherwise
 * a lone last frame is Picture 1). Returns null when the label cannot be used
 * or when visual refs make keyframes conflict.
 */
export function fullFrameLabel(
  spec: Pick<Spec, "refs" | "firstFrame" | "lastFrame">,
  which: "firstFrame" | "lastFrame",
): string | null {
  const visual = (spec.refs ?? []).filter(isVisual).length;
  if (visual > 0) return null;
  if (which === "firstFrame") {
    return spec.firstFrame ? "<Picture 1>" : null;
  }
  if (!spec.lastFrame) return null;
  return spec.firstFrame ? "<Picture 2>" : "<Picture 1>";
}

/** Build the @ menu / click-to-insert list from the live Spec. */
export function buildAssetRefItems(spec: Spec): AssetRefsBuild {
  const refs = spec.refs ?? [];
  const visual = refs.filter(isVisual).length;
  const items: AssetRefItem[] = refs.map((ref, index) => ({
    id: `ref:${index}`,
    label: fullLabel(refs, index),
    shortLabel: refLabel(refs, index),
    kind: ref.kind,
    path: ref.path,
    name: fileName(ref.path),
    group: "refs",
    promptOnly: ref.promptOnly,
  }));

  const hasKeyframe = Boolean(spec.firstFrame || spec.lastFrame);
  if (visual === 0 && hasKeyframe) {
    if (spec.firstFrame) {
      items.push({
        id: "frame:firstFrame",
        label: "<Picture 1>",
        shortLabel: "P1",
        kind: "image",
        path: spec.firstFrame,
        name: fileName(spec.firstFrame),
        group: "frames",
        frame: "firstFrame",
      });
    }
    if (spec.lastFrame) {
      const label = spec.firstFrame ? "<Picture 2>" : "<Picture 1>";
      items.push({
        id: "frame:lastFrame",
        label,
        shortLabel: spec.firstFrame ? "P2" : "P1",
        kind: "image",
        path: spec.lastFrame,
        name: fileName(spec.lastFrame),
        group: "frames",
        frame: "lastFrame",
      });
    }
  }

  return { items, framesConflict: visual > 0 && hasKeyframe };
}

/** Split a prompt into ordinary text and colored reference tags. */
export function tokenizePromptRefs(text: string): PromptToken[] {
  const source = text ?? "";
  const tokens: PromptToken[] = [];
  let last = 0;
  TAG_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = TAG_RE.exec(source)) !== null) {
    if (match.index > last) {
      tokens.push({ text: source.slice(last, match.index), start: last });
    }
    tokens.push({ text: match[0], kind: tagKind(match[1]), start: match.index });
    last = TAG_RE.lastIndex;
  }
  if (last < source.length) {
    tokens.push({ text: source.slice(last), start: last });
  }
  return tokens;
}

/** Unique per-kind tag counts, used by PromptEditor's meta row. */
export function countPromptTags(text: string): Record<PromptTagKind, number> {
  const seen: Record<PromptTagKind, Set<number>> = {
    picture: new Set<number>(),
    video: new Set<number>(),
    audio: new Set<number>(),
  };
  for (const token of tokenizePromptRefs(text)) {
    if (!token.kind) continue;
    const match = /<[^>]*?\s+(\d+)>/i.exec(token.text);
    const index = match ? Number(match[1]) : NaN;
    if (Number.isInteger(index) && index > 0) seen[token.kind].add(index);
  }
  return {
    picture: seen.picture.size,
    video: seen.video.size,
    audio: seen.audio.size,
  };
}

/** Tag positions that no longer resolve against the current material slots. */
export function findDanglingRefTags(
  text: string,
  spec: Pick<Spec, "refs" | "firstFrame" | "lastFrame">,
): DanglingRefTag[] {
  const refs = spec.refs ?? [];
  const visual = refs.filter(isVisual).length;
  const frames =
    (spec.firstFrame ? 1 : 0) + (spec.lastFrame ? 1 : 0);
  const max = {
    picture: visual > 0 ? visual : frames,
    video: refs.filter((ref) => ref.kind === "video").length,
    audio: refs.filter((ref) => ref.kind === "audio").length,
  };
  const issues: DanglingRefTag[] = [];
  for (const token of tokenizePromptRefs(text)) {
    if (!token.kind) continue;
    const match = /<[^>]*?\s+(\d+)>/i.exec(token.text);
    const index = match ? Number(match[1]) : NaN;
    if (!Number.isInteger(index) || index < 1) continue;
    if (index > max[token.kind]) {
      issues.push({
        tag: token.text,
        kind: token.kind,
        index,
        max: max[token.kind],
      });
    }
  }
  return issues;
}

/** Shared color class for slot badges, menu labels, meta chips and inline tags. */
export function refKindClass(kind: AssetRefKind | PromptTagKind): string {
  if (kind === "video") return "prompt-ref-video";
  if (kind === "audio") return "prompt-ref-audio";
  return "prompt-ref-picture";
}
