import { create } from "zustand";

/**
 * Global visibility for the client-update dialog. Keeping it in a store lets
 * the top-bar pill, the About card and the startup reminder open the same
 * dialog without prop drilling (the top bar is rendered by `AppShell` for every
 * route, so a page-local state would unmount on navigation).
 */
interface UpdateUiState {
  open: boolean;
  openDialog: () => void;
  closeDialog: () => void;
}

export const useUpdateStore = create<UpdateUiState>((set) => ({
  open: false,
  openDialog: () => set({ open: true }),
  closeDialog: () => set({ open: false }),
}));
