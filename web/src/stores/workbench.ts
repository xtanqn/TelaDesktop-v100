import { create } from "zustand";
import type { Draft, Spec, SpecIssue } from "../lib/types";
import { specKey } from "../lib/spec";

interface WorkbenchState {
  draftId: string;
  title: string;
  spec: Spec | null;
  baseline: string;
  dirty: boolean;
  savedAt: string | null;
  saving: boolean;
  lastIssues: SpecIssue[];
  setDraftId: (value: string) => void;
  setSpec: (spec: Spec) => void;
  /** Replace the local spec with the server-normalized one without marking dirty. */
  adoptSpec: (spec: Spec) => void;
  loadDraft: (draft: Draft) => void;
  startNew: (spec: Spec, draftId?: string, title?: string) => void;
  markSaved: (draft: Draft) => void;
  setSaving: (value: boolean) => void;
  setTitle: (value: string) => void;
  setIssues: (issues: SpecIssue[]) => void;
}

export const DEFAULT_DRAFT_ID = "main";
export const DEFAULT_DRAFT_TITLE = "主草稿";

export const useWorkbench = create<WorkbenchState>((set) => ({
  draftId: DEFAULT_DRAFT_ID,
  title: DEFAULT_DRAFT_TITLE,
  spec: null,
  baseline: "",
  dirty: false,
  savedAt: null,
  saving: false,
  lastIssues: [],
  setDraftId: (value) => set({ draftId: value }),
  setSpec: (spec) =>
    set((state) => ({ spec, dirty: specKey(spec) !== state.baseline })),
  adoptSpec: (spec) => set({ spec }),
  loadDraft: (draft) =>
    set({
      draftId: draft.id,
      title: draft.title,
      spec: draft.spec,
      baseline: specKey(draft.spec),
      dirty: false,
      savedAt: draft.updatedAt || null,
    }),
  startNew: (spec, draftId = DEFAULT_DRAFT_ID, title = DEFAULT_DRAFT_TITLE) =>
    set({
      draftId,
      title,
      spec,
      baseline: specKey(spec),
      dirty: false,
      savedAt: null,
      lastIssues: [],
    }),
  markSaved: (draft) =>
    set({
      baseline: specKey(draft.spec),
      dirty: false,
      savedAt: draft.updatedAt,
      saving: false,
      title: draft.title,
      draftId: draft.id,
    }),
  setSaving: (value) => set({ saving: value }),
  setTitle: (value) => set({ title: value }),
  setIssues: (issues) => set({ lastIssues: issues }),
}));
