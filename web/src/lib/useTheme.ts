import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { api, ApiError } from "./api";
import { normalizeTheme, nextTheme, type Theme } from "./theme";
import { useUiStore } from "../stores/ui";
import { toast } from "../stores/toasts";

interface ThemeChange {
  next: Theme;
  prev: Theme;
}

/**
 * One mutation path for every theme control. The DOM and local cache change
 * immediately (so the click feels instant); `ui.theme` is written to
 * settings.json in the background and reverted if that write fails.
 */
export function useTheme() {
  const theme = useUiStore((state) => state.theme);
  const saving = useUiStore((state) => state.themeSaving);
  const setStoredTheme = useUiStore((state) => state.setTheme);
  const setThemeSaving = useUiStore((state) => state.setThemeSaving);
  const queryClient = useQueryClient();

  const save = useMutation({
    mutationFn: (change: ThemeChange) => api.saveSettings({ ui: { theme: change.next } }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
      void queryClient.invalidateQueries({ queryKey: ["bootstrap"] });
    },
    onError: (error, change) => {
      // All theme controls share themeSaving, so a late failure can never
      // undo a newer successful choice; the guard documents that invariant.
      if (useUiStore.getState().theme === change.next) {
        setStoredTheme(change.prev);
      }
      toast.error("主题保存失败", error instanceof ApiError ? error.message : String(error));
    },
    onSettled: () => {
      setThemeSaving(false);
    },
  });

  const setTheme = useCallback(
    (next: Theme) => {
      const normalized = normalizeTheme(next);
      const state = useUiStore.getState();
      if (state.themeSaving || state.theme === normalized) return;
      const prev = state.theme;
      setStoredTheme(normalized);
      setThemeSaving(true);
      save.mutate({ next: normalized, prev });
    },
    [save, setStoredTheme, setThemeSaving],
  );

  const cycleTheme = useCallback(() => {
    setTheme(nextTheme(useUiStore.getState().theme));
  }, [setTheme]);

  return {
    theme,
    setTheme,
    cycleTheme,
    saving,
  };
}
