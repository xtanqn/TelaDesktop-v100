import { create } from "zustand";
import { persist } from "zustand/middleware";
import { applyTheme, cacheTheme, readCachedTheme, type Theme } from "../lib/theme";

interface UiState {
  theme: Theme;
  themeSaving: boolean;
  sidebarCollapsed: boolean;
  reduceMotion: boolean;
  logFontSize: number;
  wizardDismissed: boolean;
  logPaused: boolean;
  setTheme: (value: Theme) => void;
  setThemeSaving: (value: boolean) => void;
  toggleSidebar: () => void;
  setSidebarCollapsed: (value: boolean) => void;
  setReduceMotion: (value: boolean) => void;
  setLogFontSize: (value: number) => void;
  dismissWizard: () => void;
  resetWizard: () => void;
  setLogPaused: (value: boolean) => void;
}

export const useUiStore = create<UiState>()(
  persist(
    (set) => ({
      // Theme lives in its own cache key (read by theme-init.js) and in
      // settings.json; it is deliberately not duplicated inside "tela-ui".
      theme: readCachedTheme(),
      themeSaving: false,
      sidebarCollapsed: false,
      reduceMotion: false,
      logFontSize: 12,
      wizardDismissed: false,
      logPaused: false,
      setTheme: (value) => {
        cacheTheme(value);
        applyTheme(value);
        set({ theme: value });
      },
      setThemeSaving: (value) => set({ themeSaving: value }),
      toggleSidebar: () => set((state) => ({ sidebarCollapsed: !state.sidebarCollapsed })),
      setSidebarCollapsed: (value) => set({ sidebarCollapsed: value }),
      setReduceMotion: (value) => set({ reduceMotion: value }),
      setLogFontSize: (value) => set({ logFontSize: Math.min(14, Math.max(11, value)) }),
      dismissWizard: () => set({ wizardDismissed: true }),
      resetWizard: () => set({ wizardDismissed: false }),
      setLogPaused: (value) => set({ logPaused: value }),
    }),
    {
      name: "tela-ui",
      version: 1,
      partialize: (state) => ({
        sidebarCollapsed: state.sidebarCollapsed,
        reduceMotion: state.reduceMotion,
        logFontSize: state.logFontSize,
        wizardDismissed: state.wizardDismissed,
      }),
    },
  ),
);
