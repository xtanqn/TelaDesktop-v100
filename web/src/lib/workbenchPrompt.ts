import { api } from "./api";
import { useWorkbench } from "../stores/workbench";

/**
 * Write a generated prompt into the main workbench draft without touching its
 * mode, references or negative prompt. Returns false when no draft can be
 * loaded (the caller should tell the user to open the workbench first).
 */
export async function applyPromptToWorkbench(text: string): Promise<boolean> {
  const state = useWorkbench.getState();
  if (state.spec) {
    state.setSpec({
      ...state.spec,
      prompt: { ...state.spec.prompt, text },
    });
    return true;
  }
  try {
    const { draft } = await api.draft("main");
    const patched = {
      ...draft.spec,
      prompt: { ...draft.spec.prompt, text },
    };
    state.loadDraft({ ...draft, spec: draft.spec });
    useWorkbench.getState().setSpec(patched);
    return true;
  } catch {
    return false;
  }
}
