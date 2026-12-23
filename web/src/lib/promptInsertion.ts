import { useSyncExternalStore } from "react";

export interface PromptInsertionTarget {
  id: string;
  /** Human label used in tooltips, e.g. `纯文本提示词` / `detailed_description` / `窗口 2`. */
  label: string;
  /** Insert text at the target's current caret / selection. Return false if unavailable. */
  insert: (text: string) => boolean;
}

const targets = new Map<string, PromptInsertionTarget>();
const listeners = new Set<() => void>();
let activeId: string | null = null;

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Register a prompt editor. Registration only makes the target *available*;
 * it becomes active when its textarea receives focus. This is deliberate: a
 * click on a material row before the user ever placed a caret must not guess
 * which section / beat to write into.
 */
export function registerPromptTarget(target: PromptInsertionTarget): () => void {
  targets.set(target.id, target);
  emit();
  return () => {
    if (!targets.has(target.id)) return;
    targets.delete(target.id);
    if (activeId === target.id) activeId = null;
    emit();
  };
}

export function setActivePromptTarget(id: string | null): void {
  if (activeId === id) return;
  activeId = id;
  emit();
}

export function insertIntoActivePrompt(text: string): boolean {
  if (!activeId) return false;
  const target = targets.get(activeId);
  if (!target) return false;
  try {
    return target.insert(text);
  } catch {
    return false;
  }
}

export function usePromptTargetsAvailable(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => targets.size > 0,
    () => false,
  );
}

export function useActivePromptLabel(): string {
  return useSyncExternalStore(
    subscribe,
    () => (activeId ? targets.get(activeId)?.label ?? "" : ""),
    () => "",
  );
}
